"""Card settings store.

Migration 146_graph_node_settings.sql. One row per (Flow, node, field) holding the JSON value; no row
= the field's default. Rows are keyed by node key, so a card keeps its settings whether it is only in
the draft or in confirmed revisions (a removed node's key is retired and never reused, and the Flow's
rows go with the Flow). A value is replaced on its own, inside the caller's Flow guard.
Hold is the field ``hold`` (true) of the same table, kept by node key across revisions like any setting.
(migration 158): a card's settings version (``graph_node_settings_version``) counts the writes that
changed a stored value; a gate settings PATCH is checked against it (``settings.write``). A card that never changed has
version 0, also before the migration. ``put`` / ``remove`` tell whether the stored value changed; the version itself is
moved by the caller (``bump_version``, inside the same Flow guard).
(migration 236): a row may carry its source (``value_source``: ``default`` copied from ``updated_by``'s own default,
``card`` chosen on the card; NULL reads as ``card``), written only by a ``put`` given one.

Reads ``graph_draft_nodes`` / ``graph_revision_nodes`` (which card a node key is) and never writes them.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

SETTINGS_TABLE = "graph_node_settings"
VERSION_TABLE = "graph_node_settings_version"
SOURCE_COLUMN = "value_source"
DEFAULT, CARD = "default", "card"
SOURCES = (DEFAULT, CARD)
_s = tables.graph_node_settings.c
_v = tables.graph_node_settings_version.c
_draft = tables.graph_draft_nodes.c
_revision = tables.graph_revision_nodes.c


def _now() -> str:
    """ISO 8601 UTC with milliseconds, like the other Graph rows."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def available() -> bool:
    """False until migration 146 is applied: every card then shows its defaults and runs as before."""
    return get_store().table_exists(SETTINGS_TABLE)


def values(flow_id: str, node_key: str) -> dict[str, Any]:
    """``field -> value`` stored for one card (a row that does not parse is left out)."""
    if not available():
        return {}
    found = get_store()._fetch_all(
        sa.select(_s.field, _s.value_json).where(_s.group_id == flow_id, _s.node_key == node_key))
    out: dict[str, Any] = {}
    for row in found or []:
        try:
            out[row["field"]] = json.loads(row["value_json"])
        except (TypeError, ValueError):
            continue
    return out


ABSENT = object()                           # no stored row (``stored``)
UNREADABLE = object()                       # a stored row whose value does not parse (``stored``)


def stored(flow_id: str, node_key: str, field: str) -> Any:
    """(B-3): ``field``'s row of one card as stored — ``ABSENT`` when there is no row, ``UNREADABLE``
    when its value does not parse (``values`` leaves such a row out), else the parsed value."""
    if not available():
        return ABSENT
    row = get_store()._fetch_one(
        sa.select(_s.value_json).where(_s.group_id == flow_id, _s.node_key == node_key, _s.field == field))
    if row is None:
        return ABSENT
    try:
        return json.loads(row["value_json"])
    except (TypeError, ValueError):
        return UNREADABLE


def keys_with(flow_id: str, field: str, value: Any) -> frozenset:
    """the node keys of the Flow whose ``field`` is stored as ``value`` (Hold: ``hold`` = true)."""
    if not available():
        return frozenset()
    found = get_store()._fetch_all(
        sa.select(_s.node_key, _s.value_json).where(_s.group_id == flow_id, _s.field == field))
    out = set()
    for row in found or []:
        try:
            stored = json.loads(row["value_json"])
        except (TypeError, ValueError):
            continue
        if type(stored) is type(value) and stored == value:          # true, never 1
            out.add(row["node_key"])
    return frozenset(out)


def source_available() -> bool:
    """False until migration 236 is applied: no source is stored and every stored value reads as the card's."""
    store = get_store()
    return store.table_exists(SETTINGS_TABLE) and store.column_exists(SETTINGS_TABLE, SOURCE_COLUMN)


def sources(flow_id: str, node_key: str) -> dict[str, dict]:
    """``field -> {source, updated_by}`` of one card's stored rows (a NULL source is ``card``)."""
    if not available():
        return {}
    with_source = source_available()
    columns = (_s.field, _s.updated_by, _s.value_source) if with_source else (_s.field, _s.updated_by)
    found = get_store()._fetch_all(sa.select(*columns).where(_s.group_id == flow_id, _s.node_key == node_key))
    return {row["field"]: {"source": (row["value_source"] if with_source else None) or CARD,
                           "updated_by": row["updated_by"]} for row in found or []}


def put(flow_id: str, node_key: str, field: str, value: Any, by: Optional[str], source: Optional[str] = None) -> bool:
    """Replace one value (delete + insert: the same statements on every dialect). True when the stored value changed;
    with ``source`` also when the source changed, or the copier (``by``) when either source is ``default``."""
    if source is not None and source not in SOURCES:
        raise ValueError(f"unknown settings source {source!r}")
    store = get_store()
    with_source = source is not None and source_available()
    new_json = json.dumps(value, ensure_ascii=False)
    columns = (_s.value_json, _s.value_source, _s.updated_by) if with_source else (_s.value_json,)
    before = store._fetch_one(
        sa.select(*columns).where(_s.group_id == flow_id, _s.node_key == node_key, _s.field == field))
    store._execute(sa.delete(tables.graph_node_settings)
                   .where(_s.group_id == flow_id, _s.node_key == node_key, _s.field == field))
    if with_source:
        store._execute(sa.insert(tables.graph_node_settings).values(
            group_id=flow_id, node_key=node_key, field=field, value_json=new_json, updated_at=_now(), updated_by=by,
            value_source=source))
    else:
        store._execute(sa.insert(tables.graph_node_settings).values(
            group_id=flow_id, node_key=node_key, field=field, value_json=new_json, updated_at=_now(), updated_by=by))
    if before is None or before["value_json"] != new_json:
        return True
    if not with_source:
        return False
    old = before["value_source"] or CARD
    return old != source or (source == DEFAULT and before["updated_by"] != by)


def remove(flow_id: str, node_key: str, field: str) -> bool:
    """Back to the default. True when there was a stored value."""
    return get_store()._execute_affected(
        sa.delete(tables.graph_node_settings)
        .where(_s.group_id == flow_id, _s.node_key == node_key, _s.field == field)) > 0


def version_available() -> bool:
    """False until migration 158 is applied: every card then has version 0 and nothing moves it."""
    return get_store().table_exists(VERSION_TABLE)


def settings_version(flow_id: str, node_key: str) -> int:
    """The card's settings version: the number of writes that changed it (0 = never, or no version table yet)."""
    if not version_available():
        return 0
    row = get_store()._fetch_one(
        sa.select(_v.version).where(_v.group_id == flow_id, _v.node_key == node_key))
    return int(row["version"]) if row else 0


def bump_version(flow_id: str, node_key: str) -> int:
    """Move the card's settings version up by one and return it, inside the caller's Flow guard (the one writer of a
    Flow's cards, so read + write is safe). No version table yet: nothing moves, 0."""
    if not version_available():
        return 0
    store = get_store()
    row = store._fetch_one(
        sa.select(_v.version).where(_v.group_id == flow_id, _v.node_key == node_key))
    if row is None:
        store._execute(sa.insert(tables.graph_node_settings_version).values(
            group_id=flow_id, node_key=node_key, version=1, updated_at=_now()))
        return 1
    version = int(row["version"]) + 1
    store._execute(sa.update(tables.graph_node_settings_version)
                   .where(_v.group_id == flow_id, _v.node_key == node_key)
                   .values(version=version, updated_at=_now()))
    return version


def card_node(flow_id: str, node_key: str) -> Optional[dict]:
    """The card a node key is: its draft node, else its node in the latest revision that has it.

    ``in_draft`` tells which; None when the Flow's Graph definition has no such node.
    """
    store = get_store()
    if not store.table_exists("graph_draft_nodes"):
        return None
    row = store._fetch_one(
        sa.select(_draft.node_key, _draft.node_type, _draft.doc_type, _draft.label, _draft.assignee_kind,
                  _draft.assignee_provider_id)
        .where(_draft.group_id == flow_id, _draft.node_key == node_key))
    if row:
        return {**dict(row), "in_draft": True}
    row = store._fetch_one(
        sa.select(_revision.node_key, _revision.node_type, _revision.doc_type, _revision.label,
                  _revision.assignee_kind, _revision.assignee_provider_id)
        .where(_revision.group_id == flow_id, _revision.node_key == node_key)
        .order_by(_revision.revision_no.desc()).limit(1))
    return {**dict(row), "in_draft": False} if row else None
