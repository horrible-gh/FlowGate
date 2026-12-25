"""Subflow store: which subflow card a card is inside of, and the viewport of the canvas inside one.

A draft and every confirmed revision keep their own rows; a card of the main canvas has none. A stored node carries
its subflow as ``subflow_key`` only when it has one, so the definition of a Flow without a subflow reads as before.
``definition_store`` calls these next to its own statements, in the same transaction; a revision's rows are inserted
once and never changed.
"""
from __future__ import annotations

from typing import Iterable, Optional

from flowgate.infra.db.connection import get_store

from flowgate.flow.graph.store.layout_store import utc_now_ms

MEMBER_TABLE = "graph_draft_subflow_members"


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
        "SELECT node_key, subflow_key FROM graph_draft_subflow_members WHERE group_id = ?", [flow_id]))


def clear_draft(flow_id: str) -> None:
    """Before the draft's nodes go (the rows point at them)."""
    if available():
        get_store()._execute("DELETE FROM graph_draft_subflow_members WHERE group_id = ?", [flow_id])


def write_draft(flow_id: str, nodes: Iterable[dict]) -> None:
    """After the draft's nodes are written: the rows of the cards inside a subflow."""
    store = get_store()
    for n in nodes:
        if n.get("subflow_key") is not None:
            store._execute(
                "INSERT INTO graph_draft_subflow_members (group_id, node_key, subflow_key) VALUES (?, ?, ?)",
                [flow_id, n["node_key"], n["subflow_key"]])


# ── Revisions ────────────────────────────────────────────────────────────────

def revision_members(flow_id: str, revision_no: int) -> dict[str, str]:
    if not available():
        return {}
    return _members(get_store()._fetch_all(
        "SELECT node_key, subflow_key FROM graph_revision_subflow_members WHERE group_id = ? AND revision_no = ?",
        [flow_id, revision_no]))


def copy_draft_to_revision(flow_id: str, revision_no: int) -> None:
    """The draft's rows as they are, after the revision's nodes were copied from the draft."""
    if available():
        get_store()._execute(
            "INSERT INTO graph_revision_subflow_members (group_id, revision_no, node_key, subflow_key) "
            "SELECT group_id, ?, node_key, subflow_key FROM graph_draft_subflow_members WHERE group_id = ?",
            [revision_no, flow_id])


def subflow_of(flow_id: str, revision_no: int, node_key: str) -> Optional[str]:
    """The subflow card ``node_key`` is inside of in a revision, or None."""
    if not available():
        return None
    row = get_store()._fetch_one(
        "SELECT subflow_key FROM graph_revision_subflow_members "
        "WHERE group_id = ? AND revision_no = ? AND node_key = ?", [flow_id, revision_no, node_key])
    return row["subflow_key"] if row else None


# ── A project's Flows ────────────────────────────────────────────────────────

def flows_with_subflows(project_id: str) -> list[str]:
    """The Flows of the project with a card inside a subflow, in their draft or in any revision."""
    if not available():
        return []
    rows = get_store()._fetch_all(
        "SELECT m.group_id FROM graph_draft_subflow_members m JOIN groups g ON g.group_id = m.group_id "
        "WHERE g.project_id = ? UNION "
        "SELECT m.group_id FROM graph_revision_subflow_members m JOIN groups g ON g.group_id = m.group_id "
        "WHERE g.project_id = ?", [project_id, project_id])
    return sorted(r["group_id"] for r in rows or [])


# ── Viewports ────────────────────────────────────────────────────────────────

def viewport(flow_id: str, user_id: str, subflow_key: str) -> Optional[dict]:
    """Where the person last looked inside the subflow card."""
    row = get_store()._fetch_one(
        "SELECT x, y, zoom FROM graph_subflow_viewports WHERE group_id = ? AND user_id = ? AND subflow_key = ?",
        [flow_id, user_id, subflow_key]) if available() else None
    return {axis: float(row[axis]) for axis in ("x", "y", "zoom")} if row else None


def save_viewport(flow_id: str, user_id: str, subflow_key: str, x: float, y: float, zoom: float) -> None:
    get_store()._execute(
        "INSERT INTO graph_subflow_viewports (group_id, user_id, subflow_key, x, y, zoom, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (group_id, user_id, subflow_key) DO UPDATE SET "
        "x = excluded.x, y = excluded.y, zoom = excluded.zoom, updated_at = excluded.updated_at",
        [flow_id, user_id, subflow_key, float(x), float(y), float(zoom), utc_now_ms()])
