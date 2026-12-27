"""Apply my run time / count defaults to the values copied from them: ``POST /api/v1/me/card-run-defaults/apply``."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

import sqlalchemy as sa

from flowgate.flow.card.settings import fields, repository, run_defaults
from flowgate.flow.card.settings.runtime import flow_access, run_reads
from flowgate.flow.graph.run import editing
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_log = logging.getLogger(__name__)

REQUEST_TABLE = "card_run_default_apply_requests"
FLOW_TABLE = "card_run_default_apply_flows"
REQUEST_ID_MAX = 64
_BODY_KEYS = {"dry_run", "fields", "flow_id", "expected", "request_id"}
_KINDS = {fields.RUN: "run", fields.TEST: "test"}
_LEGACY = {new: old for old, new in fields.LEGACY_SECONDS.items()}
SKIP_REASONS = ("card_explicit", "running", "time_machine", "no_permission", "changed_since_preview")


def parse(body: Any) -> dict:
    """The request, else ``run_defaults.InvalidDefault`` (422) naming every fault."""
    if not isinstance(body, dict):
        raise run_defaults.InvalidDefault([{"field": "body", "reason": "not_an_object"}])
    errors = [{"field": key, "reason": "unknown_field"} for key in sorted(set(body) - _BODY_KEYS)]
    dry_run = body.get("dry_run", True)
    if not isinstance(dry_run, bool):
        errors.append({"field": "dry_run", "reason": "not_a_boolean"})
    names = body.get("fields")
    if names is None:
        names = list(run_defaults.NAMES)
    elif (not isinstance(names, list) or not names
          or any(not isinstance(n, str) or n not in run_defaults.NAMES for n in names)):
        errors.append({"field": "fields", "reason": "not_default_names", "names": list(run_defaults.NAMES)})
    flow_id = body.get("flow_id")
    if flow_id is not None and (not isinstance(flow_id, str) or not flow_id.strip()):
        errors.append({"field": "flow_id", "reason": "not_a_flow_id"})
    expected, request_id = body.get("expected"), body.get("request_id")
    if dry_run is False:
        if not isinstance(expected, list) or not all(_expected_item(e) for e in expected):
            errors.append({"field": "expected", "reason": "not_preview_versions"})
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > REQUEST_ID_MAX:
            errors.append({"field": "request_id", "reason": "required"})
    if errors:
        raise run_defaults.InvalidDefault(errors)
    return {"dry_run": dry_run, "names": [n for n in run_defaults.NAMES if n in names],
            "flow_id": flow_id.strip() if isinstance(flow_id, str) else None,
            "expected": {(e["flow_id"], e["node_key"]): e["settings_version"] for e in expected or []}
            if dry_run is False else {},
            "request_id": request_id.strip() if dry_run is False else None}


def _expected_item(item: Any) -> bool:
    return (isinstance(item, dict) and isinstance(item.get("flow_id"), str) and isinstance(item.get("node_key"), str)
            and isinstance(item.get("settings_version"), int) and not isinstance(item.get("settings_version"), bool)
            and item["settings_version"] >= 0)


def _card_fields(names: list) -> list:
    """The card fields whose default is one of ``names``."""
    return [name for name in fields.SOURCE_FIELDS if fields.default_name(name) in names]


def _flows(user_id: str, names: list, flow_id: Optional[str]) -> list[str]:
    """The Flows holding a value copied from the caller's default."""
    if not repository.source_available():
        return []
    card_fields = _card_fields(names)
    s = tables.graph_node_settings.c
    mine = sa.null() if user_id is None else s.updated_by == user_id    # ``== None`` would be IS NULL
    query = sa.select(s.group_id).distinct().where(s.value_source == repository.DEFAULT, mine, s.field.in_(card_fields))
    if flow_id:
        query = query.where(s.group_id == flow_id)
    found = get_store()._fetch_all(query.order_by(s.group_id))
    return [row["group_id"] for row in found or []]


def _definition_cards(flow_id: str) -> list[dict]:
    """The cards with run times / counts of the Flow's current definition (the draft, else its latest revision)."""
    from flowgate.flow.graph.store import definition_store  # noqa: PLC0415

    definition = definition_store.draft(flow_id)
    if definition is None:
        latest = definition_store.latest_revision_no(flow_id)
        definition = definition_store.revision(flow_id, latest) if latest is not None else None
    out = []
    for node in (definition or {}).get("nodes") or []:
        kind = fields.card_kind(node.get("node_type"), node.get("doc_type"))
        if node.get("node_key") and kind in _KINDS:
            out.append({**node, "card_kind": kind})
    return out


def _card_name(flow_id: str, numbers: dict, node: dict) -> Optional[str]:
    from flowgate.ai.prompt.display_names import card_name  # noqa: PLC0415
    from flowgate.flow.card.identity import card_ids  # noqa: PLC0415

    return card_name(card_ids.card_ref(flow_id, numbers.get(node["node_key"])), node.get("label"))


def _done_keys(flow_id: str) -> set:
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415

    run = run_store.current_run(flow_id)          # the Flow holder, else its pre-151 completed run
    return {r["node_key"] for r in run_reads.node_runs(run["run_id"]) if r.get("status") == "done"} if run else set()


def _own_case_timeouts(flow_id: str, node_key: str) -> int:
    """Code cases of the test card's scenario with a ``timeout_sec`` of their own (they keep it)."""
    from flowgate.delivery.verify.runs.spec_results import load_spec_ts  # noqa: PLC0415
    from flowgate.flow.card.documents import repository as card_documents  # noqa: PLC0415

    count = 0
    for row in card_documents.rows(flow_id, [node_key]):
        if row.get("slot") != "scenario" or not row.get("doc_id"):
            continue
        try:
            _, parsed = load_spec_ts(row["doc_id"])
        except Exception:  # noqa: BLE001 - not a spec scenario (or unreadable): nothing to count
            continue
        count += sum(1 for case in parsed.get("cases") or [] if case.get("timeout_sec") is not None)
    return count


def _judge(flow_id: str, user_id: str, names: list, mine: dict, node: dict, *, writable: bool, locked: bool,
           stale: bool = False) -> list[dict]:
    """The field rows of one card: ``[]`` when none of its values is the caller's copy (and not ``stale``)."""
    key, kind = node["node_key"], node["card_kind"]
    raw = repository.values(flow_id, key)
    stored = fields.seconds_settings(raw)
    sources = repository.sources(flow_id, key)
    shown = {}                                    # the row each shown value is read from (``fields.view``)
    for name in fields.source_fields(kind):
        if fields.default_name(name) in names and name in stored:
            shown[name] = (sources.get(name) if name in raw else sources.get(_LEGACY.get(name))) or {
                "source": repository.CARD, "updated_by": None}
    mine_rows = [n for n, row in shown.items() if row["source"] == repository.DEFAULT and row["updated_by"] == user_id]
    if not mine_rows and not stale:
        return []
    running = False
    if writable and not locked and not stale:
        running = run_reads.node_running(flow_id, key) or (
            kind == fields.TEST and run_reads.test_run_active(flow_id, key))
    out = []
    for name, row in shown.items():
        if row["source"] == repository.DEFAULT and row["updated_by"] != user_id and not stale:
            continue                              # another person's copy
        new = mine[fields.default_name(name)]
        reason = ("no_permission" if not writable else "time_machine" if locked else
                  "changed_since_preview" if stale else "card_explicit" if row["source"] != repository.DEFAULT else
                  "running" if running else None)
        status = "skipped" if reason else ("same_value" if stored.get(name) == new else "change")
        out.append({"field": name, "default_field": fields.default_name(name), "current": stored.get(name),
                    "source": row["source"], "new": new, "status": status, "skip_reason": reason})
    return out


def _flow_entry(flow_id: str, user_id: str, names: list, mine: dict, *, group: dict,
                apply_cards: Optional[dict] = None, write: bool = False) -> tuple[dict, list, int]:
    """``(entry, node keys written, own case timeouts)`` of one Flow; ``GraphApiError`` when the caller may not read it."""
    flow_access.authorize(user_id, group, "read")
    try:
        flow_access.authorize(user_id, group, "write")
        writable = True
    except flow_access.GraphApiError:
        writable = False
    from flowgate.ai.prompt.display_names import flow_name  # noqa: PLC0415
    from flowgate.flow.card.identity import card_numbers  # noqa: PLC0415

    locked = editing.settings_locked(flow_id, "")
    numbers, done = card_numbers.numbers(flow_id), _done_keys(flow_id)
    nodes = [n for n in _definition_cards(flow_id) if apply_cards is None or n["node_key"] in apply_cards]
    if apply_cards is not None:
        seen = {n["node_key"] for n in nodes}
        for key in sorted(set(apply_cards) - seen):       # gone from the definition: changed since the preview
            node = repository.card_node(flow_id, key)
            kind = fields.card_kind(node.get("node_type"), node.get("doc_type")) if node else None
            if kind in _KINDS:
                nodes.append({**node, "card_kind": kind, "_gone": True})
    cards, written = [], []
    for node in nodes:
        key = node["node_key"]
        version = repository.settings_version(flow_id, key)
        stale = apply_cards is not None and (node.get("_gone") or version != apply_cards[key])
        rows = _judge(flow_id, user_id, names, mine, node, writable=writable, locked=locked, stale=stale)
        if apply_cards is not None and not rows:          # no longer my copy: changed since the preview
            stale = True
            rows = _judge(flow_id, user_id, names, mine, node, writable=writable, locked=locked, stale=True)
        if not rows:
            continue
        if write and not stale:
            changed = False
            for row in rows:
                if row["status"] == "change":
                    changed = repository.put(flow_id, key, row["field"], row["new"], user_id,
                                             source=repository.DEFAULT) or changed
            if changed:
                version = repository.bump_version(flow_id, key)
                written.append(key)
        cards.append({"node_key": key, "card_name": _card_name(flow_id, numbers, node),
                      "card_kind": _KINDS[node["card_kind"]], "done": key in done, "settings_version": version,
                      "fields": rows})
    own = sum(_own_case_timeouts(flow_id, card["node_key"]) for card in cards if card["card_kind"] == "test")
    entry = {"flow_id": flow_id, "flow_name": flow_name(flow_id, group.get("title")), "applied": False, "error": None,
             "cards": cards}
    return entry, written, own


def _failed(flow_id: str, code: str) -> dict:
    return {"flow_id": flow_id, "flow_name": None, "applied": False, "error": {"code": code}, "cards": []}


def _summary(flows: list, dry_run: bool) -> dict:
    skipped = dict.fromkeys(SKIP_REASONS, 0)
    cards_changed = values_changed = done_cards = 0
    for flow in flows:
        counted = dry_run or flow["applied"]
        for card in flow["cards"]:
            changes = sum(1 for row in card["fields"] if row["status"] == "change")
            if counted and changes:
                cards_changed += 1
                values_changed += changes
            done_cards += 1 if card["done"] else 0
            for row in card["fields"]:
                if row["skip_reason"]:
                    skipped[row["skip_reason"]] += 1
    return {"cards_changed": cards_changed, "values_changed": values_changed, "done_cards": done_cards,
            "skipped": skipped}


def _answer(results: list, dry_run: bool) -> dict:
    flows = [entry for entry, _ in results]
    return {"dry_run": dry_run, "flows": flows, "summary": _summary(flows, dry_run),
            "own_case_timeouts": sum(own for _, own in results)}


def _load(flow_id: str) -> dict:
    group = flow_access.load_flow(flow_id)
    flow_access.require_writable(flow_id)
    return group


def preview(user_id: str, request: dict) -> dict:
    """``dry_run``: nothing is written; a Flow the caller cannot read or change (gone, archived) is left out."""
    mine = run_defaults.effective(user_id)
    results = []
    for flow_id in _flows(user_id, request["names"], request["flow_id"]):
        try:
            entry, _, own = _flow_entry(flow_id, user_id, request["names"], mine, group=_load(flow_id))
        except flow_access.GraphApiError:
            continue
        except Exception:  # noqa: BLE001 - this Flow is not read; the other Flows go on
            _log.warning("card run defaults preview failed flow=%s user=%s", flow_id, user_id, exc_info=True)
            results.append((_failed(flow_id, "preview_failed"), 0))
            continue
        if entry["cards"]:
            results.append((entry, own))
    return _answer(results, True)


def _recorded(table: str, user_id: str, request_id: str, flow_id: Optional[str] = None) -> Optional[Any]:
    store = get_store()
    if not store.table_exists(table):
        return None
    row = store._fetch_one(f"SELECT result_json FROM {table} WHERE user_id = ? AND request_id = ?"
                           + (" AND flow_id = ?" if flow_id else ""),
                           [user_id, request_id, *([flow_id] if flow_id else [])])
    return json.loads(row["result_json"]) if row else None


def _record_flow(user_id: str, request_id: str, flow_id: str, result: dict) -> None:
    """Inside the Flow's guard: committed with its writes, or not at all (a second writer fails on the key)."""
    get_store()._execute(sa.insert(tables.card_run_default_apply_flows).values(
        user_id=user_id, request_id=request_id, flow_id=flow_id, result_json=json.dumps(result, ensure_ascii=False),
        created_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds")))


def _apply_flow(flow_id: str, user_id: str, request: dict, mine: dict, cards: dict) -> tuple[dict, int]:
    """One Flow of an apply: ``(entry, own case timeouts)``, the first recorded one for this ``request_id``."""
    request_id = request["request_id"]
    try:
        first = _recorded(FLOW_TABLE, user_id, request_id, flow_id)
        if first is not None:
            return first["entry"], first["own_case_timeouts"]
        group = _load(flow_id)
        kinds = set()
        for key in cards:
            node = repository.card_node(flow_id, key)
            kinds.add(fields.card_kind(node.get("node_type"), node.get("doc_type")) if node else None)
        result: dict = {}

        def body() -> None:
            again = _recorded(FLOW_TABLE, user_id, request_id, flow_id)
            if again is not None:
                result.update(again)
                return
            flow_access.require_writable(flow_id)
            entry, keys, own = _flow_entry(flow_id, user_id, request["names"], mine, group=group, apply_cards=cards,
                                           write=True)
            entry["applied"] = True
            result.update({"entry": entry, "own_case_timeouts": own})
            _record_flow(user_id, request_id, flow_id, result)
            if keys:
                from flowgate.flow.graph.canvas import canvas_events  # noqa: PLC0415
                canvas_events.publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id,
                                                     reason="settings", actor_user_id=user_id, origin_client_id=None,
                                                     node_keys=list(keys))

        if fields.TEST in kinds:
            run_reads.with_test_admission(flow_id, body)
        else:
            flow_access.with_flow_guard(flow_id, body)
        return result["entry"], result["own_case_timeouts"]
    except flow_access.GraphApiError as exc:
        return _failed(flow_id, exc.code), 0
    except run_reads.AdmissionBusy:
        return _failed(flow_id, "test_run_starting"), 0
    except Exception:  # noqa: BLE001 - this Flow failed (lock wait, store); the other Flows go on
        _log.warning("card run defaults apply failed flow=%s user=%s", flow_id, user_id, exc_info=True)
        try:
            first = _recorded(FLOW_TABLE, user_id, request_id, flow_id)    # another server applied it meanwhile
        except Exception:  # noqa: BLE001 - unreadable: reported as failed
            first = None
        if first is not None:
            return first["entry"], first["own_case_timeouts"]
        return _failed(flow_id, "apply_failed"), 0


def apply(user_id: str, body: Any) -> dict:
    """The request; 422 ``run_defaults.InvalidDefault``. The same ``request_id`` answers the first answer."""
    request = parse(body)
    if request["dry_run"]:
        return preview(user_id, request)
    first = _recorded(REQUEST_TABLE, user_id, request["request_id"])
    if first is not None:
        return first
    mine = run_defaults.effective(user_id)
    by_flow: dict = {}
    for (flow_id, node_key), version in request["expected"].items():
        if request["flow_id"] is None or flow_id == request["flow_id"]:
            by_flow.setdefault(flow_id, {})[node_key] = version
    answer = _answer([_apply_flow(flow_id, user_id, request, mine, cards)
                      for flow_id, cards in sorted(by_flow.items())], False)
    store = get_store()
    try:
        with store.transaction():
            store._execute(sa.insert(tables.card_run_default_apply_requests).values(
                user_id=user_id, request_id=request["request_id"], result_json=json.dumps(answer, ensure_ascii=False),
                created_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds")))
    except Exception:  # noqa: BLE001 - a concurrent same request recorded first; else its Flows are recorded already
        _log.warning("card run defaults apply not recorded user=%s", user_id, exc_info=True)
        first = _recorded(REQUEST_TABLE, user_id, request["request_id"])
        if first is not None:
            return first
    return answer
