"""Return point snapshot persistence for the reverse time-machine workflow."""
from __future__ import annotations

from typing import Any, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_p = tables.workflow_return_points.c
_s = tables.workflow_return_point_docs.c
_d = tables.documents.c


def get_by_group(group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.workflow_return_points).where(_p.group_id == group_id)
    )


def create(group_id: str, front_seq: int, root_prev_status: Optional[str] = None) -> dict:
    now = now_iso()
    store = get_store()
    store._execute(sa.insert(tables.workflow_return_points).values(
        group_id=group_id, front_seq=front_seq, root_prev_status=root_prev_status, created_at=now, updated_at=now))
    row = get_by_group(group_id)
    if row is None:
        raise RuntimeError(f"Failed to create return point for group: {group_id}")
    return row


def ensure(group_id: str, front_seq: int, root_prev_status: Optional[str] = None) -> dict:
    existing = get_by_group(group_id)
    if existing is None:
        return create(group_id, front_seq, root_prev_status)
    # A pre-existing return point is only extended (a nested rewind to an earlier step): bump
    # front_seq upward if needed, but never touch root_prev_status. The "home" root status is the
    # one captured when the workflow first left its original state; a nested rewind must preserve
    # it, not overwrite it with the mid-rewind (wf_in_progress) status. Callers that want a fresh
    # capture delete the stale return point first (0158 gate relaxation).
    store = get_store()
    # SQLAlchemy refuses ``<`` with None: without a front_seq the stored one stays.
    earlier = sa.null() if front_seq is None else _p.front_seq < front_seq
    store._execute(
        sa.update(tables.workflow_return_points).where(_p.group_id == group_id)
        .values(front_seq=sa.case((earlier, front_seq), else_=_p.front_seq), updated_at=now_iso())
    )
    refreshed = get_by_group(group_id)
    if refreshed is None:
        raise RuntimeError(f"Return point disappeared for group: {group_id}")
    return refreshed


def add_doc_if_absent(
    *,
    return_point_id: int,
    doc_id: str,
    seq: int,
    prev_status: str,
    fingerprint: str,
) -> None:
    store = get_store()
    existing = store._fetch_one(
        sa.select(_s.doc_id).where(_s.return_point_id == return_point_id, _s.doc_id == doc_id)
    )
    if existing is not None:
        return
    store._execute(sa.insert(tables.workflow_return_point_docs).values(
        return_point_id=return_point_id, doc_id=doc_id, seq=seq, prev_status=prev_status, fingerprint=fingerprint))


def count_docs(return_point_id: int) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("count")).select_from(tables.workflow_return_point_docs)
        .where(_s.return_point_id == return_point_id)
    )
    return int(row.get("count") or 0) if row else 0


def current_pending_min_seq(return_point_id: int) -> Optional[int]:
    """Lowest seq still pending among THIS return point's snapshot docs (= the current
    workflow head within the rewound range). Scoped to the return point's own docs so
    unrelated pending documents in the group (phantoms / other work) can't skew it —
    """
    row = get_store()._fetch_one(
        sa.select(sa.func.min(_d.seq).label("min_seq"))
        .select_from(tables.workflow_return_point_docs).join(tables.documents, _d.doc_id == _s.doc_id)
        .where(_s.return_point_id == return_point_id, _d.doc_review_status == "pending_review")
    )
    if row is None or row.get("min_seq") is None:
        return None
    return int(row["min_seq"])


def list_candidates(return_point_id: int, destination_seq: int) -> list[dict[str, Any]]:
    # SQLAlchemy refuses ``<=`` with None: a missing destination matches no row.
    reached = sa.null() if destination_seq is None else _s.seq <= destination_seq
    return get_store()._fetch_all(
        sa.select(_d.doc_id, _d.seq, _d.type_code, _d.title, _d.file_path, _d.project_id,
                  _d.branch, _d.group_id, _s.prev_status, _s.fingerprint)
        .select_from(tables.workflow_return_point_docs).join(tables.documents, _d.doc_id == _s.doc_id)
        .where(_s.return_point_id == return_point_id, reached)
        .order_by(_s.seq.asc())
    )


def get_front_doc(group_id: str, front_seq: int) -> Optional[dict]:
    # The column is nullable and ``== None`` would match a stored NULL: a missing group matches no row.
    in_group = sa.null() if group_id is None else _d.group_id == group_id
    return get_store()._fetch_one(
        sa.select(_d.doc_id, _d.seq, _d.type_code, _d.title).where(in_group, _d.seq == front_seq)
    )


def summary(group_id: str) -> Optional[dict]:
    """A group's whole return-point payload in one statement.

    Building one document response used to run all four of these::

        SELECT * FROM workflow_return_points WHERE group_id = ?        -- get_by_group
        SELECT ... FROM documents WHERE group_id = ? AND seq = ?       -- get_front_doc
        SELECT MIN(d.seq) ... WHERE s.return_point_id = ?              -- current_pending_min_seq
        SELECT COUNT(*) ... WHERE return_point_id = ?                  -- count_docs

    The the discussion dump repeats this set of four four times (4 responses x 4). The last three are
    all derived lookups needing only the ``id`` / ``front_seq`` the first query fetched, so
    referencing them via correlated subqueries in one statement collapses it to a single round trip: 4 → 1 per document response.

    The individual functions remain: they are still called on their own (the resume check looks
    only at ``current_pending_min_seq``), and there one narrow query is cheaper than this merge.

    Returns None when there is no such return point; otherwise these keys:
    ``id`` / ``front_seq`` / ``front_title`` / ``front_type_code`` /
    ``restorable_count`` / ``current_min_seq``.
    """
    row = get_store()._fetch_one(
        "SELECT rp.id AS id, rp.front_seq AS front_seq, "
        "       fd.title AS front_title, fd.type_code AS front_type_code, "
        "       (SELECT COUNT(*) FROM workflow_return_point_docs s "
        "         WHERE s.return_point_id = rp.id) AS restorable_count, "
        "       (SELECT MIN(d.seq) FROM workflow_return_point_docs s2 "
        "          JOIN documents d ON d.doc_id = s2.doc_id "
        "         WHERE s2.return_point_id = rp.id "
        "           AND d.doc_review_status = 'pending_review') AS current_min_seq "
        "FROM workflow_return_points rp "
        # Same matching as get_front_doc. It is a LEFT JOIN because the return point still
        # exists even if the document front_seq names was deleted; only front_label should be empty then.
        "LEFT JOIN documents fd ON fd.group_id = rp.group_id AND fd.seq = rp.front_seq "
        "WHERE rp.group_id = ?",
        [group_id],
    )
    if row is None:
        return None
    return {
        "id": row["id"],
        "front_seq": row["front_seq"],
        "front_title": row.get("front_title"),
        "front_type_code": row.get("front_type_code"),
        "restorable_count": int(row.get("restorable_count") or 0),
        "current_min_seq": None if row.get("current_min_seq") is None else int(row["current_min_seq"]),
    }


def delete(return_point_id: int) -> None:
    """Delete a return point AND its snapshot rows.

    The snapshot table declares ``ON DELETE CASCADE``, but SQLite only honours it while
    ``PRAGMA foreign_keys`` is on — which connection.transaction() sets and a bare
    ``_execute`` does not. the earlier implementation deletes return points from the approval path,
    which is not always inside that transaction, so the child rows are removed explicitly.
    Doing it in both places is harmless (the cascade then finds nothing left to do) and it
    keeps an orphaned snapshot from outliving its ledger on either dialect.
    """
    store = get_store()
    store._execute(sa.delete(tables.workflow_return_point_docs).where(_s.return_point_id == return_point_id))
    store._execute(sa.delete(tables.workflow_return_points).where(_p.id == return_point_id))
