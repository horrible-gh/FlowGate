"""Engine assignment store: the Graph assignment record and the root binding.

DB0010 T13 / T14 (migration 143_graph_engine_assignment.sql), queries §4.3 Q-R6c and Q-W8 ④⑤.
At most one assignment and one binding per Flow; neither is ever removed here ("do not roll back
assignments") and an assignment is never updated. Of a binding only ``doc_id`` changes, when an R↔B
conversion gives the root a new document (``move_root_binding``); ``node_key`` and ``doc_type`` stay the
start card and the kind it was confirmed with. v0.1 assignment is never recorded — the v0.1 sequence
itself is its evidence.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

from flowgate.flow.graph.store.layout_store import utc_now_ms

ASSIGNMENT_TABLE = "graph_assignments"

_a = tables.graph_assignments.c
_b = tables.graph_root_bindings.c


def _equals(column, value):
    """SQLite lets the ``group_id`` keys here hold NULL and ``== None`` would match it: a missing value matches no
    row."""
    return sa.null() if value is None else column == value


def available() -> bool:
    """False until migration 143 is applied: every Flow then has "no assignment record"."""
    return get_store().table_exists(ASSIGNMENT_TABLE)


def assignment(flow_id: str) -> Optional[dict]:
    """Q-R6c."""
    if not available():
        return None
    row = get_store()._fetch_one(
        sa.select(_a.group_id, _a.assigned_revision_no, _a.assigned_at, _a.assigned_by)
        .where(_equals(_a.group_id, flow_id)))
    return dict(row) if row else None


def root_binding(flow_id: str) -> Optional[dict]:
    """Q-R6c."""
    if not available():
        return None
    row = get_store()._fetch_one(
        sa.select(_b.group_id, _b.node_key, _b.doc_id, _b.doc_type, _b.bound_at_revision_no, _b.bound_at, _b.bound_by)
        .where(_equals(_b.group_id, flow_id)))
    return dict(row) if row else None


def insert_assignment(flow_id: str, revision_no: int, assigned_at: str, by: Optional[str]) -> None:
    """Q-W8 ④ — after the revision it points at (FK)."""
    get_store()._execute(sa.insert(tables.graph_assignments).values(
        group_id=flow_id, assigned_revision_no=revision_no, assigned_at=assigned_at, assigned_by=by))


def insert_root_binding(flow_id: str, node_key: str, doc_id: str, doc_type: str, revision_no: int,
                        by: Optional[str]) -> None:
    """Q-W8 ⑤ — after the assignment and the revision node it points at (FK)."""
    get_store()._execute(sa.insert(tables.graph_root_bindings).values(
        group_id=flow_id, node_key=node_key, doc_id=doc_id, doc_type=doc_type, bound_at_revision_no=revision_no,
        bound_at=utc_now_ms(), bound_by=by))


def move_root_binding(flow_id: str, old_doc_id: str, new_doc_id: str) -> int:
    """The binding of ``old_doc_id`` names ``new_doc_id`` from now on; 0: the Flow is bound to another document or none."""
    return get_store()._execute_affected(
        sa.update(tables.graph_root_bindings).where(_equals(_b.group_id, flow_id), _equals(_b.doc_id, old_doc_id))
        .values(doc_id=new_doc_id))
