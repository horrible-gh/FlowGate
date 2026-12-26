"""Card memo store.

Migration 149_graph_node_memos.sql. One row per memo, keyed by the card like its settings (``graph_node_settings``):
the Flow and the node key, so a card keeps its memos whether it is only in the draft or in confirmed revisions (a
removed node's key is retired and never reused, and the Flow's rows go with the Flow). ``ai_ref`` is 0 / 1.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

MEMO_TABLE = "graph_node_memos"

_m = tables.graph_node_memos.c
_COLUMNS = (_m.memo_id, _m.group_id, _m.node_key, _m.title, _m.body, _m.ai_ref, _m.created_by, _m.created_at,
            _m.updated_at, _m.updated_by)


def _now() -> str:
    """ISO 8601 UTC with milliseconds, like the other Graph rows."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _is_memo(memo_id: Optional[str]):
    """The row of ``memo_id``. SQLite lets this key be NULL: None matches no row, where ``== None`` would be IS NULL."""
    return sa.null() if memo_id is None else _m.memo_id == memo_id


def _shape(row: dict) -> dict:
    out = dict(row)
    out["ai_ref"] = bool(out.get("ai_ref"))
    out["body"] = out.get("body") or ""
    return out


def available() -> bool:
    """False until migration 149 is applied: no card has memos (and no AI reads any)."""
    return get_store().table_exists(MEMO_TABLE)


def memos(flow_id: str, node_keys: Optional[Iterable[str]] = None, *, ai_ref_only: bool = False) -> list[dict]:
    """The memos of the Flow's cards (optionally of some nodes, or only those the AI reads), oldest first."""
    if not available():
        return []
    query = sa.select(*_COLUMNS).where(_m.group_id == flow_id)
    if ai_ref_only:
        query = query.where(_m.ai_ref == 1)
    found = get_store()._fetch_all(query.order_by(_m.created_at, _m.memo_id))
    out = [_shape(r) for r in found or []]
    if node_keys is not None:
        keys = set(node_keys)
        out = [m for m in out if m["node_key"] in keys]
    return out


def memo(flow_id: str, node_key: str, memo_id: str) -> Optional[dict]:
    row = get_store()._fetch_one(
        sa.select(*_COLUMNS).where(_is_memo(memo_id), _m.group_id == flow_id, _m.node_key == node_key))
    return _shape(row) if row else None


def insert(flow_id: str, node_key: str, title: str, body: str, ai_ref: bool, by: Optional[str]) -> str:
    memo_id = f"mem_{uuid.uuid4().hex}"
    now = _now()
    get_store()._execute(sa.insert(tables.graph_node_memos).values(
        memo_id=memo_id, group_id=flow_id, node_key=node_key, title=title, body=body, ai_ref=1 if ai_ref else 0,
        created_by=by, created_at=now, updated_at=now, updated_by=by))
    return memo_id


def update(flow_id: str, node_key: str, memo_id: str, fields: dict, by: Optional[str]) -> int:
    """Change some of ``title`` / ``body`` / ``ai_ref``; returns the rows changed."""
    changes = {}
    for name in ("title", "body", "ai_ref"):
        if name in fields:
            changes[name] = (1 if fields[name] else 0) if name == "ai_ref" else fields[name]
    return get_store()._execute_affected(
        sa.update(tables.graph_node_memos)
        .where(_is_memo(memo_id), _m.group_id == flow_id, _m.node_key == node_key)
        .values(**changes, updated_at=_now(), updated_by=by))


def delete(flow_id: str, node_key: str, memo_id: str) -> int:
    return get_store()._execute_affected(
        sa.delete(tables.graph_node_memos)
        .where(_is_memo(memo_id), _m.group_id == flow_id, _m.node_key == node_key))
