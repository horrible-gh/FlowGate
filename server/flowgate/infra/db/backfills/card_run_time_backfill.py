"""Fill once the run time values of the cards that have none (F192 D1; ``dry_run`` only counts); from migration 237
also their missing run counts, with the system's values (F192-7 D1)."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Optional

from flowgate.infra.db.dialect import SQLITE, translate

logger = logging.getLogger(__name__)

REWORK_BUDGET_EMPTY = 7200          # the rework budget ``review_loop`` gives a card with no time limit (14400 -> 7200)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def run_card_run_time_backfill(db_instance, dry_run: bool = False) -> dict:
    """Fill once (see the module header). ``{"cards", "values", "review_budget_reduced"}``; nothing when migration 236
    is not applied yet, no count before 237 (its D2 marks the counts stored before it ``card``)."""
    from flowgate.flow.card.settings import fields, run_defaults  # noqa: PLC0415

    dialect = getattr(db_instance, "db_type", None) or SQLITE

    def rows(sql: str, params: list) -> list[dict]:
        return [r if isinstance(r, dict) else dict(r) for r in (db_instance.fetch_all(translate(sql, dialect), params) or [])]

    def optional(sql: str, params: list) -> Optional[list[dict]]:
        try:
            return rows(sql, params)
        except Exception:  # noqa: BLE001 - a table a later migration adds is not there yet
            return None

    out = {"cards": 0, "values": 0, "review_budget_reduced": 0}
    if optional("SELECT value_source FROM graph_node_settings WHERE 1 = 0", []) is None:
        return out
    has_version = optional("SELECT version FROM graph_node_settings_version WHERE 1 = 0", []) is not None
    has_counts = optional("SELECT restart FROM user_card_run_defaults WHERE 1 = 0", []) is not None
    legacy = {new: old for old, new in fields.LEGACY_SECONDS.items()}
    own_cache: dict = {}

    def own(user_id: Optional[str]) -> dict:
        if not user_id:
            return {}
        if user_id not in own_cache:
            found = optional("SELECT time_limit_sec, verify_run_sec, ai_judge_run_sec, code_case_timeout_sec "
                             "FROM user_card_run_defaults WHERE user_id = ?", [user_id]) or []
            saved = found[0] if found else {}
            own_cache[user_id] = {name: saved.get(name) for name in run_defaults.RANGES
                                  if type(saved.get(name)) is int
                                  and run_defaults.RANGES[name][0] <= saved[name] <= run_defaults.RANGES[name][1]}
        return own_cache[user_id]

    def runner(flow_id: str) -> Optional[str]:
        active = optional("SELECT started_by FROM graph_runs WHERE active_group_id = ?", [flow_id]) or []
        if active:
            return active[0].get("started_by") or None
        latest = optional("SELECT status, active_group_id, started_by FROM graph_runs WHERE group_id = ? "
                          "ORDER BY started_at DESC, run_id DESC LIMIT 1", [flow_id]) or []
        if latest and latest[0].get("status") == "completed" and latest[0].get("active_group_id") is None:
            return latest[0].get("started_by") or None
        return None

    def cards(flow_id: str) -> list[dict]:
        found = optional("SELECT node_key, node_type, doc_type FROM graph_draft_nodes WHERE group_id = ?", [flow_id])
        if not found:
            latest = optional("SELECT MAX(revision_no) AS revision_no FROM graph_revision_nodes WHERE group_id = ?",
                              [flow_id]) or []
            revision = latest[0].get("revision_no") if latest else None
            found = optional("SELECT node_key, node_type, doc_type FROM graph_revision_nodes "
                             "WHERE group_id = ? AND revision_no = ?", [flow_id, revision]) if revision is not None else []
        return found or []

    plan = []
    for flow in rows("SELECT group_id FROM groups WHERE deleted_at IS NULL ORDER BY group_id", []):
        flow_id = flow["group_id"]
        stored: dict = {}
        for row in rows("SELECT node_key, field FROM graph_node_settings WHERE group_id = ?", [flow_id]):
            stored.setdefault(row["node_key"], set()).add(row["field"])
        writes, flow_runner, creators = [], None, None
        for node in cards(flow_id):
            kind = fields.card_kind(node.get("node_type"), node.get("doc_type"))
            have = stored.get(node["node_key"], set())
            missing = [name for name in fields.time_fields(kind) if name not in have and legacy.get(name) not in have]
            counts = [(name, run_defaults.SYSTEM[name], None) for name in fields.source_fields(kind)
                      if has_counts and name in fields.COUNT_FIELDS and name not in have]
            if not missing:
                if counts:
                    writes.append((node["node_key"], counts))
                continue
            if creators is None:
                flow_runner = runner(flow_id)
                creators = {r["node_key"]: r.get("creator_id") for r in optional(
                    "SELECT node_key, creator_id FROM graph_node_role_init WHERE group_id = ?", [flow_id]) or []}
            owner = flow_runner or creators.get(node["node_key"])
            mine = own(owner)
            values = []
            for name in missing:
                key = fields.default_name(name)
                values.append((name, mine.get(key, run_defaults.SYSTEM[key]), owner if key in mine else None))
            if kind in (fields.RUN, fields.PLAN) and any(
                    name == "time_limit_sec" and value < REWORK_BUDGET_EMPTY for name, value, _ in values):
                out["review_budget_reduced"] += 1
            writes.append((node["node_key"], values + counts))
        if writes:
            plan.append((flow_id, writes))
            out["cards"] += len(writes)
            out["values"] += sum(len(values) for _, values in writes)
    if out["review_budget_reduced"]:
        logger.warning("CARD_RUN_TIME_BACKFILL review loop rework budget below %s s on %s card(s)%s",
                       REWORK_BUDGET_EMPTY, out["review_budget_reduced"], " (dry run)" if dry_run else "")
    for flow_id, writes in ([] if dry_run else plan):
        try:
            _write(db_instance, dialect, flow_id, writes, has_version)
        except Exception:  # noqa: BLE001 - this Flow is tried again at the next boot; the others go on
            logger.warning("CARD_RUN_TIME_BACKFILL flow %s not filled", flow_id, exc_info=True)
    return out


def _write(db_instance, dialect, flow_id: str, writes: list, has_version: bool) -> None:
    """One Flow's fill in one transaction; each filled card's current version moves by one."""
    now = _now()
    with db_instance.begin_transaction() as txn:
        for node_key, values in writes:
            for name, value, by in values:
                txn.execute(translate(
                    "INSERT INTO graph_node_settings (group_id, node_key, field, value_json, updated_at, updated_by, "
                    "value_source) VALUES (?, ?, ?, ?, ?, ?, ?)", dialect),
                    [flow_id, node_key, name, json.dumps(value), now, by, "default"])
            if not has_version:
                continue
            txn.execute(translate("SELECT version FROM graph_node_settings_version WHERE group_id = ? AND node_key = ?",
                                  dialect), [flow_id, node_key])
            found = txn.fetchone() if hasattr(txn, "fetchone") else txn.fetch_one()
            if found is not None:
                txn.execute(translate("UPDATE graph_node_settings_version SET version = version + 1, updated_at = ? "
                                      "WHERE group_id = ? AND node_key = ?", dialect), [now, flow_id, node_key])
            else:
                txn.execute(translate("INSERT INTO graph_node_settings_version (group_id, node_key, version, "
                                      "updated_at) VALUES (?, ?, ?, ?)", dialect), [flow_id, node_key, 1, now])
