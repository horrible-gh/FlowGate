"""Storage of the chat card AI role API (migration 190).

- ``chat_placed_cards``: one row per work card a chat placed (``service.place``, after its draft save committed): the
  chat conversation document (the CH ``doc_ref`` of the chat token) that placed it, the token and AI run of that call,
  the user, when. A card's row names the one chat that may read / change its AI roles through the chat API. Rows are
  only inserted (a node key is never reused in a Flow); a group delete removes them (FK cascade, SQLite trigger).
- ``chat_card_role_audit``: one row per requested role of every successful role change through the chat API (the
  role's state before and after as JSON, whether it changed, the card's settings version after the change, the token,
  AI run, CH and acting user). Written inside the change's Flow guard transaction, so a refused or rolled-back change
  leaves no row. Rows are only inserted.
- ``chat_card_setting_audit`` (migration 191): the same for the run settings a chat may change
  (``run_settings``: review count, restarts, time limit) — one row per requested setting (the shown value and whether it
  was stored, before and after). Optional: without migration 191 a settings change is refused, roles still work.

Nothing here reads or writes the card settings, the card role slots or any account default.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

PLACED_TABLE = "chat_placed_cards"
AUDIT_TABLE = "chat_card_role_audit"
SETTING_AUDIT_TABLE = "chat_card_setting_audit"

_p = tables.chat_placed_cards.c
_a = tables.chat_card_role_audit.c
_s = tables.chat_card_setting_audit.c

_PLACED_COLUMNS = (_p.group_id, _p.node_key, _p.chat_doc_id, _p.token_id, _p.ai_run_id, _p.placed_by, _p.placed_at)
_AUDIT_COLUMNS = (_a.audit_id, _a.group_id, _a.node_key, _a.role, _a.before_json, _a.after_json, _a.changed,
                  _a.settings_version, _a.token_id, _a.ai_run_id, _a.chat_doc_id, _a.actor_user_id, _a.created_at)
_SETTING_AUDIT_COLUMNS = (_s.audit_id, _s.group_id, _s.node_key, _s.field, _s.before_json, _s.after_json, _s.changed,
                          _s.settings_version, _s.token_id, _s.ai_run_id, _s.chat_doc_id, _s.actor_user_id,
                          _s.created_at)


def _now() -> str:
    """ISO 8601 UTC with milliseconds, like the other Graph rows."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def available() -> bool:
    """False until migration 190 is applied (both tables)."""
    store = get_store()
    return all(store.table_exists(name) for name in (PLACED_TABLE, AUDIT_TABLE))


# ── placement records ────────────────────────────────────────────────────────

def record_placed(flow_id: str, node_keys: Iterable[str], chat_doc_id: str, token_id: Optional[str],
                  ai_run_id: Optional[str], user_id: Optional[str], at: Optional[str] = None) -> int:
    """Insert one record per placed card in one transaction; returns the number of rows written."""
    keys = [k for k in node_keys if k]
    if not keys or not chat_doc_id:
        return 0
    at = at or _now()
    store = get_store()
    with store.transaction():
        for key in keys:
            store._execute(sa.insert(tables.chat_placed_cards).values(
                group_id=flow_id, node_key=key, chat_doc_id=str(chat_doc_id), token_id=token_id,
                ai_run_id=ai_run_id, placed_by=user_id, placed_at=at))
    return len(keys)


def placed(flow_id: str, node_key: str) -> Optional[dict]:
    """The card's placement record, or None (a card no chat placed through the chat API)."""
    return get_store()._fetch_one(
        sa.select(*_PLACED_COLUMNS).where(_p.group_id == flow_id, _p.node_key == node_key))


def placed_keys(flow_id: str, chat_doc_id: Optional[str]) -> list[str]:
    """Node keys of the cards ``chat_doc_id`` placed on the Flow (oldest first)."""
    if not chat_doc_id:
        return []
    rows = get_store()._fetch_all(
        sa.select(_p.node_key).where(_p.group_id == flow_id, _p.chat_doc_id == str(chat_doc_id))
        .order_by(_p.placed_at, _p.node_key)) or []
    return [r["node_key"] for r in rows]


# ── audit ────────────────────────────────────────────────────────────────────

def write_audit(flow_id: str, node_key: str, role: str, before: Optional[dict], after: Optional[dict], changed: bool,
                settings_version: Optional[int], token_id: Optional[str], ai_run_id: Optional[str], chat_doc_id: str,
                actor_user_id: str, at: Optional[str] = None) -> str:
    """One audit row (inside the caller's transaction when there is one); returns its id."""
    audit_id = "ccra_" + uuid.uuid4().hex
    get_store()._execute(sa.insert(tables.chat_card_role_audit).values(
        audit_id=audit_id, group_id=flow_id, node_key=node_key, role=role,
        before_json=None if before is None else json.dumps(before, ensure_ascii=False, sort_keys=True),
        after_json=None if after is None else json.dumps(after, ensure_ascii=False, sort_keys=True),
        changed=1 if changed else 0, settings_version=settings_version, token_id=token_id, ai_run_id=ai_run_id,
        chat_doc_id=str(chat_doc_id), actor_user_id=actor_user_id, created_at=at or _now()))
    return audit_id


def audit_rows(flow_id: str, node_key: Optional[str] = None) -> list[dict]:
    """Audit rows of a Flow (one card's when ``node_key``), oldest first, JSON columns decoded."""
    query = sa.select(*_AUDIT_COLUMNS).where(_a.group_id == flow_id)
    if node_key is not None:
        query = query.where(_a.node_key == node_key)
    rows = get_store()._fetch_all(query.order_by(_a.created_at, _a.audit_id)) or []
    return [_decoded(row) for row in rows]


def _decoded(row) -> dict:
    row = dict(row)
    for column, name in (("before_json", "before"), ("after_json", "after")):
        raw = row.pop(column, None)
        row[name] = json.loads(raw) if raw else None
    row["changed"] = bool(row.get("changed"))
    return row


# ── run settings audit (migration 191) ─────────────────

def setting_audit_available() -> bool:
    """False until migration 191 is applied."""
    return get_store().table_exists(SETTING_AUDIT_TABLE)


def write_setting_audit(flow_id: str, node_key: str, field: str, before: Optional[dict], after: Optional[dict],
                        changed: bool, settings_version: Optional[int], token_id: Optional[str],
                        ai_run_id: Optional[str], chat_doc_id: str, actor_user_id: str, at: Optional[str] = None) -> str:
    """One run settings audit row (inside the caller's transaction when there is one); returns its id."""
    audit_id = "ccsa_" + uuid.uuid4().hex
    get_store()._execute(sa.insert(tables.chat_card_setting_audit).values(
        audit_id=audit_id, group_id=flow_id, node_key=node_key, field=field,
        before_json=None if before is None else json.dumps(before, ensure_ascii=False, sort_keys=True),
        after_json=None if after is None else json.dumps(after, ensure_ascii=False, sort_keys=True),
        changed=1 if changed else 0, settings_version=settings_version, token_id=token_id, ai_run_id=ai_run_id,
        chat_doc_id=str(chat_doc_id), actor_user_id=actor_user_id, created_at=at or _now()))
    return audit_id


def setting_audit_rows(flow_id: str, node_key: Optional[str] = None) -> list[dict]:
    """Run settings audit rows of a Flow (one card's when ``node_key``), oldest first, JSON columns decoded."""
    query = sa.select(*_SETTING_AUDIT_COLUMNS).where(_s.group_id == flow_id)
    if node_key is not None:
        query = query.where(_s.node_key == node_key)
    rows = get_store()._fetch_all(query.order_by(_s.created_at, _s.audit_id)) or []
    return [_decoded(row) for row in rows]
