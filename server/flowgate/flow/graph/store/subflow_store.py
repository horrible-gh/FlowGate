"""Subflow store: which subflow card a card is inside of, and the viewport of the canvas inside one.

A draft and every confirmed revision keep their own rows; a card of the main canvas has none. A stored node carries
its subflow as ``subflow_key`` only when it has one, so the definition of a Flow without a subflow reads as before.
``definition_store`` calls these next to its own statements, in the same transaction; a revision's rows are inserted
once and never changed.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

from flowgate.flow.graph.store.layout_store import utc_now_ms

MEMBER_TABLE = "graph_draft_subflow_members"

_dm = tables.graph_draft_subflow_members.c
_rm = tables.graph_revision_subflow_members.c
_v = tables.graph_subflow_viewports.c
_g = tables.groups.c


def available() -> bool:
    """False until the revision that adds the subflow cards is applied (no card is then inside a subflow)."""
    return get_store().table_exists(MEMBER_TABLE)


def _members(rows) -> dict[str, str]:
    return {r["node_key"]: r["subflow_key"] for r in rows or []}


def attach(nodes: list[dict], members: dict[str, str]) -> list[dict]:
    """``nodes`` with ``subflow_key`` on the cards that ``members`` names."""
    return [{**n, "subflow_key": members[n["node_key"]]} if n["node_key"] in members else n for n in nodes]


# ── Draft ────────────────────────────────────────────────────────────────────

def draft_members(flow_id: str) -> dict[str, str]:
    if not available():
        return {}
    return _members(get_store()._fetch_all(
        sa.select(_dm.node_key, _dm.subflow_key).where(_dm.group_id == flow_id)))


def clear_draft(flow_id: str) -> None:
    """Before the draft's nodes go (the rows point at them)."""
    if available():
        get_store()._execute(sa.delete(tables.graph_draft_subflow_members).where(_dm.group_id == flow_id))


def write_draft(flow_id: str, nodes: Iterable[dict]) -> None:
    """After the draft's nodes are written: the rows of the cards inside a subflow."""
    store = get_store()
    for n in nodes:
        if n.get("subflow_key") is not None:
            store._execute(sa.insert(tables.graph_draft_subflow_members).values(
                group_id=flow_id, node_key=n["node_key"], subflow_key=n["subflow_key"]))


# ── Revisions ────────────────────────────────────────────────────────────────

def revision_members(flow_id: str, revision_no: int) -> dict[str, str]:
    if not available():
        return {}
    return _members(get_store()._fetch_all(
        sa.select(_rm.node_key, _rm.subflow_key).where(_rm.group_id == flow_id, _rm.revision_no == revision_no)))


def copy_draft_to_revision(flow_id: str, revision_no: int) -> None:
    """The draft's rows as they are, after the revision's nodes were copied from the draft."""
    if available():
        get_store()._execute(
            "INSERT INTO graph_revision_subflow_members (group_id, revision_no, node_key, subflow_key) "
            "SELECT group_id, ?, node_key, subflow_key FROM graph_draft_subflow_members WHERE group_id = ?",
            [revision_no, flow_id])


def write_revision(flow_id: str, revision_no: int, nodes: Iterable[dict]) -> None:
    """After a revision's nodes are written from ``nodes`` themselves (not copied from the draft)."""
    store = get_store()
    for n in nodes:
        if n.get("subflow_key") is not None:
            store._execute(sa.insert(tables.graph_revision_subflow_members).values(
                group_id=flow_id, revision_no=revision_no, node_key=n["node_key"], subflow_key=n["subflow_key"]))


def subflow_of(flow_id: str, revision_no: int, node_key: str) -> Optional[str]:
    """The subflow card ``node_key`` is inside of in a revision, or None."""
    if not available():
        return None
    row = get_store()._fetch_one(
        sa.select(_rm.subflow_key)
        .where(_rm.group_id == flow_id, _rm.revision_no == revision_no, _rm.node_key == node_key))
    return row["subflow_key"] if row else None


# ── A project's Flows ────────────────────────────────────────────────────────

def flows_with_subflows(project_id: str) -> list[str]:
    """The Flows of the project with a card inside a subflow, in their draft or in any revision."""
    if not available():
        return []
    rows = get_store()._fetch_all(sa.union(
        sa.select(_dm.group_id).select_from(tables.graph_draft_subflow_members)
        .join(tables.groups, _g.group_id == _dm.group_id).where(_g.project_id == project_id),
        sa.select(_rm.group_id).select_from(tables.graph_revision_subflow_members)
        .join(tables.groups, _g.group_id == _rm.group_id).where(_g.project_id == project_id)))
    return sorted(r["group_id"] for r in rows or [])


# ── Viewports ────────────────────────────────────────────────────────────────

def viewport(flow_id: str, user_id: str, subflow_key: str) -> Optional[dict]:
    """Where the person last looked inside the subflow card."""
    row = get_store()._fetch_one(
        sa.select(_v.x, _v.y, _v.zoom)
        .where(_v.group_id == flow_id, _v.user_id == user_id, _v.subflow_key == subflow_key)) if available() else None
    return {axis: float(row[axis]) for axis in ("x", "y", "zoom")} if row else None


def save_viewport(flow_id: str, user_id: str, subflow_key: str, x: float, y: float, zoom: float) -> None:
    get_store()._execute(
        "INSERT INTO graph_subflow_viewports (group_id, user_id, subflow_key, x, y, zoom, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (group_id, user_id, subflow_key) DO UPDATE SET "
        "x = excluded.x, y = excluded.y, zoom = excluded.zoom, updated_at = excluded.updated_at",
        [flow_id, user_id, subflow_key, float(x), float(y), float(zoom), utc_now_ms()])
