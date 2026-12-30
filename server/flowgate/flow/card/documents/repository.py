"""Card line store: which document fills each line of a card.

Migration 145_graph_node_documents.sql. One row per (Flow, node, line, document type). ``owned`` = 1
when the card created the document (it may delete it again while it is a draft); 0 when the line
shows a document the card did not create (the Flow's root, a run result, a line sharing another
line's document). Rows are keyed by node key, so a draft node and the same node of a revision share
them; the document type keeps the lines of each card kind apart, so a node retyped in the draft
(D -> P, TS -> T) adds its new lines without replacing those a confirmed revision of it shows.
The R↔B root conversion rewrites the line holding the root (``retarget``): new doc_id and kind.
Reads ``graph_revision_nodes`` (the Graph's confirmed revisions) and ``graph_root_bindings`` (the start card's root
document) and never writes them.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

NODE_DOCUMENT_TABLE = "graph_node_documents"
_n = tables.graph_node_documents.c
_COLUMNS = (_n.node_key, _n.slot, _n.doc_type, _n.doc_id, _n.owned, _n.ordinal, _n.created_at, _n.created_by)


def _now() -> str:
    """ISO 8601 UTC with milliseconds, like the other Graph rows."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def available() -> bool:
    """False until migration 145 is applied: every card then has no document lines."""
    return get_store().table_exists(NODE_DOCUMENT_TABLE)


def rows(flow_id: str, node_keys: Optional[Iterable[str]] = None) -> list[dict]:
    """The Flow's lines (optionally of some nodes only), node then line order."""
    if not available():
        return []
    found = get_store()._fetch_all(
        sa.select(*_COLUMNS).where(_n.group_id == flow_id).order_by(_n.node_key, _n.ordinal))
    out = [dict(r) for r in found or []]
    if node_keys is not None:
        keys = set(node_keys)
        out = [r for r in out if r["node_key"] in keys]
    return out


def insert(flow_id: str, node_key: str, slot: str, doc_type: str, doc_id: str, owned: bool, ordinal: int,
           by: Optional[str]) -> None:
    get_store()._execute(sa.insert(tables.graph_node_documents).values(
        group_id=flow_id, node_key=node_key, slot=slot, doc_type=doc_type, doc_id=doc_id, owned=1 if owned else 0,
        ordinal=ordinal, created_at=_now(), created_by=by))


def rebind(flow_id: str, node_key: str, slot: str, doc_type: str, doc_id: str) -> int:
    """A line now shows another document (a run result): never owned by the card."""
    return get_store()._execute_affected(
        sa.update(tables.graph_node_documents)
        .where(_n.group_id == flow_id, _n.node_key == node_key, _n.slot == slot, _n.doc_type == doc_type)
        .values(doc_id=doc_id, owned=0))


def retarget(flow_id: str, node_key: str, slot: str, doc_type: str, new_doc_type: str, doc_id: str) -> int:
    """A line's document took a new identity (R↔B root conversion): the line follows, ownership stays."""
    return get_store()._execute_affected(
        sa.update(tables.graph_node_documents)
        .where(_n.group_id == flow_id, _n.node_key == node_key, _n.slot == slot, _n.doc_type == doc_type)
        .values(doc_type=new_doc_type, doc_id=doc_id))


def delete(flow_id: str, node_key: str, slot: str, doc_type: str) -> None:
    get_store()._execute(
        sa.delete(tables.graph_node_documents)
        .where(_n.group_id == flow_id, _n.node_key == node_key, _n.slot == slot, _n.doc_type == doc_type))


def revision_kinds(flow_id: str, node_key: str) -> set[tuple]:
    """``(node_type, doc_type)`` of the node in every confirmed revision: the lines of those kinds
    stay — the revision views and their runs show them."""
    nodes = tables.graph_revision_nodes.c
    found = get_store()._fetch_all(
        sa.select(nodes.node_type, nodes.doc_type).distinct()
        .where(nodes.group_id == flow_id, nodes.node_key == node_key))
    return {(r["node_type"], r["doc_type"]) for r in found or []}


def bound_root(flow_id: str) -> Optional[tuple]:
    """``(node_key, doc_id)`` of the start card a confirmed Flow is bound to and the root document it holds, or None."""
    if not get_store().table_exists("graph_root_bindings"):
        return None
    bindings = tables.graph_root_bindings.c
    row = get_store()._fetch_one(sa.select(bindings.node_key, bindings.doc_id).where(bindings.group_id == flow_id))
    return (row["node_key"], row["doc_id"]) if row else None


def flow_ids() -> list[str]:
    """The Flows that have card lines."""
    found = get_store()._fetch_all(sa.select(_n.group_id).distinct().order_by(_n.group_id))
    return [r["group_id"] for r in found or []]


def doc_ids(flow_id: str, *, owned_only: bool = False) -> set[str]:
    return {r["doc_id"] for r in rows(flow_id) if r["owned"] or not owned_only}


def project_branch(project_id: str) -> str:
    """The project's document branch (same fallback as the v0.1 document routes)."""
    settings = tables.project_settings.c
    of_project = sa.null() if project_id is None else settings.project_id == project_id    # not IS NULL
    try:
        row = get_store()._fetch_one(sa.select(settings.branch).where(of_project))
    except Exception:  # noqa: BLE001
        return "main"
    return (((row or {}).get("branch")) or "main").strip() or "main"
