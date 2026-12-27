"""Durable chat AI evidence delete requests (migration 234), their claims and bulk runs (migration 235).

One row per evidence file a chat AI asked a person to delete. Every status change is a compare-and-set
(``WHERE status IN (...)``), so two people deciding at once and the expiry sweep can never both win.
Timestamps use ``now_iso()`` (JST, seconds), so comparing ``expires_at`` with ``now_iso()`` as text is a time comparison.

A pending request holds the file's ``pending_slot`` (a hash of the scenario, the evidence key and the file's
bytes) under a unique index; every move out of ``pending`` frees it. Two server processes asking for the same file
at once therefore store one pending row: the second insert hits the index and reads the row that won.
"""
from __future__ import annotations

import hashlib
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, is_unique_violation, now_iso

_r = tables.evidence_delete_requests.c
_h = tables.evidence_delete_claims.c
_b = tables.evidence_delete_bulk_runs.c

STATUS_PENDING = "pending"
STATUS_DELETING = "deleting"
STATUS_DELETED = "deleted"
STATUS_SKIPPED = "skipped"
STATUS_REJECTED = "rejected"
STATUS_EXPIRED = "expired"
STATUS_FAILED = "failed"

STATUSES = (STATUS_PENDING, STATUS_DELETING, STATUS_DELETED, STATUS_SKIPPED, STATUS_REJECTED, STATUS_EXPIRED,
            STATUS_FAILED)
OPEN_STATUSES = (STATUS_PENDING, STATUS_DELETING)

_COLUMNS = (
    "request_id", "project_id", "group_id", "source_doc_id", "ai_run_id", "token_id", "requested_by",
    "provider_name", "run_start_seq", "note", "ts_doc_id", "card_name", "case_id", "attempt", "kind",
    "evidence_key", "filename", "size", "content_type", "content_sha256", "status", "pending_slot", "expires_at",
    "created_at", "updated_at",
)


def _equals(column, value: Optional[str]):
    """``column = value`` of a nullable column (SQLite: a one-column TEXT PRIMARY KEY too). A missing value matches no
    row (``== None`` would be IS NULL)."""
    return sa.null() if value is None else column == value


def _until(column, end: Optional[str]):
    """``column <= end``. A missing time matches no row, as in SQL (SQLAlchemy refuses to order against None)."""
    return sa.null() if end is None else column <= end


def _after(column, start: Optional[str]):
    """``column > start``, with a missing value as in :func:`_until`."""
    return sa.null() if start is None else column > start


def pending_slot(ts_doc_id: str, evidence_key: str, content_sha256: Optional[str]) -> str:
    """The unique value a pending request of one evidence file holds (64 hex characters: fits every index). The bytes
    are part of it: a later file uploaded under the same name is another file and gets its own request."""
    raw = f"{ts_doc_id}\n{evidence_key}\n{content_sha256 or ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_pending(**values) -> tuple[dict, bool]:
    """Store a pending request unless the file already has one. ``(row, True)`` when this call stored it,
    ``(the pending row that holds the file, False)`` otherwise -- also when another process inserted it first."""
    now = now_iso()
    row = {key: values.get(key) for key in _COLUMNS}
    row["status"] = STATUS_PENDING
    row["pending_slot"] = pending_slot(row["ts_doc_id"], row["evidence_key"], row["content_sha256"])
    row["created_at"] = row["updated_at"] = now
    row["size"] = int(row["size"] or 0)
    for key in ("run_start_seq", "attempt"):
        if row.get(key) is not None:
            row[key] = int(row[key])
    store = get_store()
    for _ in range(3):  # the pending row that won may be decided before it is read: then insert again
        try:
            with store.transaction():
                inserted = store.insert_isolated(
                    sa.insert(tables.evidence_delete_requests).values(row), None, "fg_edr_ins")
        except Exception as exc:  # a unique clash the savepoint could not isolate is still "already there"
            if not is_unique_violation(exc):
                raise
            inserted = False
        if inserted:
            return get(row["request_id"]), True
        existing = find_pending(row["ts_doc_id"], row["evidence_key"], row["content_sha256"])
        if existing is not None:
            return existing, False
    raise RuntimeError("evidence delete request conflict without a pending row")


def get(request_id: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.evidence_delete_requests).where(_equals(_r.request_id, request_id)))


def transition(request_id: str, from_statuses: Iterable[str], to_status: str, *, alive_at: Optional[str] = None,
               due_at: Optional[str] = None, **fields) -> Optional[dict]:
    """CAS one row from any of ``from_statuses`` to ``to_status``; None when it lost. ``alive_at``: only while
    ``expires_at`` is after that time (a decision); ``due_at``: only once ``expires_at`` is at or before it (expiry).
    Leaving ``pending`` frees the file's pending slot."""
    allowed = list(from_statuses)
    if not allowed:
        return None
    sets: dict = {"status": to_status, "updated_at": now_iso()}
    if to_status != STATUS_PENDING:
        sets["pending_slot"] = None
    sets.update(fields)
    where = [_equals(_r.request_id, request_id), _r.status.in_(allowed)]
    if alive_at is not None:
        where.append(_r.expires_at > alive_at)
    if due_at is not None:
        where.append(_r.expires_at <= due_at)
    affected = get_store()._execute_affected(
        sa.update(tables.evidence_delete_requests).where(*where).values(sets))
    return get(request_id) if affected else None


def find_pending(ts_doc_id: str, evidence_key: str, content_sha256: Optional[str]) -> Optional[dict]:
    """The pending request for one evidence file, if any (its pending slot is unique)."""
    return get_store()._fetch_one(
        sa.select(tables.evidence_delete_requests)
        .where(_r.pending_slot == pending_slot(ts_doc_id, evidence_key, content_sha256), _r.status == "pending")
    )


def list_for_source_doc(doc_id: str, limit: int = 500) -> list[dict]:
    """Requests a chat (its CH document) made, oldest first."""
    rows = get_store()._fetch_all(
        sa.select(tables.evidence_delete_requests).where(_equals(_r.source_doc_id, doc_id))
        .order_by(_r.created_at.desc(), _r.request_id.desc()).limit(int(limit))
    )
    return list(reversed(rows))


def list_expired_pending(now: str, limit: int = 200) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.evidence_delete_requests).where(_r.status == "pending", _until(_r.expires_at, now))
        .order_by(_r.expires_at).limit(int(limit))
    )


def list_deleting(updated_before: str, limit: int = 200, after: Optional[tuple[str, str]] = None) -> list[dict]:
    """Approved deletes not finished since ``updated_before`` (a process stopped, or the report was not rebuilt), in
    ``(updated_at, request_id)`` order; ``after``: only the rows past that position (the next page)."""
    where = [_r.status == "deleting", _until(_r.updated_at, updated_before)]
    if after is not None:
        where.append(sa.or_(_after(_r.updated_at, after[0]),
                            sa.and_(_r.updated_at == after[0], _after(_r.request_id, after[1]))))
    return get_store()._fetch_all(
        sa.select(tables.evidence_delete_requests).where(*where)
        .order_by(_r.updated_at, _r.request_id).limit(int(limit))
    )


# ── who carries a request out now, and each chat block's latest bulk run (migration 235) ─────────────────────────
# Both live in the database so every server process sees them. A holder keeps its rows alive with ``heartbeat_at``;
# a row whose heartbeat is at or before the caller's ``stale_before`` belongs to a process that stopped.

def claim(request_id: str, owner: str, now: str, stale_before: str) -> bool:
    """Take the request for ``owner``; False while another holder's heartbeat is after ``stale_before``."""
    store = get_store()
    with store.transaction():
        store._execute_affected(sa.delete(tables.evidence_delete_claims)
                                .where(_equals(_h.request_id, request_id), _until(_h.heartbeat_at, stale_before)))
        return store.insert_isolated(
            sa.insert(tables.evidence_delete_claims).values(request_id=request_id, owner=owner, heartbeat_at=now),
            None, "fg_edc_ins")


def release(request_id: str, owner: str) -> None:
    get_store()._execute_affected(
        sa.delete(tables.evidence_delete_claims).where(_equals(_h.request_id, request_id), _h.owner == owner))


def touch_claims(owner: str, now: str) -> None:
    get_store()._execute_affected(
        sa.update(tables.evidence_delete_claims).where(_h.owner == owner).values(heartbeat_at=now))


_BULK_COLUMNS = ("bulk_id", "source_doc_id", "block_id", "project_id", "group_id", "decision", "state", "total",
                 "processed", "done", "skipped", "failed", "started_at", "finished_at", "heartbeat_at")
BULK_OUTCOMES = ("done", "skipped", "failed")


def start_bulk(stale_before: str, **values) -> bool:
    """Make ``values`` the block's (``source_doc_id``, ``block_id``) latest bulk run, ``running`` with zero counts.
    False while the block's current run is ``running`` with a heartbeat after ``stale_before``."""
    row = {key: values.get(key) for key in _BULK_COLUMNS}
    row.update(state="running", processed=0, done=0, skipped=0, failed=0, finished_at=None,
               heartbeat_at=row["started_at"], total=int(row["total"] or 0))
    changed = [key for key in _BULK_COLUMNS if key not in ("source_doc_id", "block_id")]
    store = get_store()
    with store.transaction():
        if store._execute_affected(
                sa.update(tables.evidence_delete_bulk_runs)
                .where(_b.source_doc_id == row["source_doc_id"], _b.block_id == row["block_id"],
                       sa.or_(_b.state != "running", _until(_b.heartbeat_at, stale_before)))
                .values({key: row[key] for key in changed})):
            return True
        return store.insert_isolated(sa.insert(tables.evidence_delete_bulk_runs).values(row), None, "fg_edb_ins")


def drop_bulk(bulk_id: str) -> None:
    get_store()._execute_affected(sa.delete(tables.evidence_delete_bulk_runs).where(_equals(_b.bulk_id, bulk_id)))


def count_bulk(bulk_id: str, outcome: str, now: str) -> None:
    """One more request of the run ended ``outcome`` (done | skipped | failed)."""
    if outcome not in BULK_OUTCOMES:
        raise ValueError(f"not a bulk outcome: {outcome!r}")
    get_store()._execute_affected(
        sa.update(tables.evidence_delete_bulk_runs).where(_equals(_b.bulk_id, bulk_id))
        .values({outcome: _b[outcome] + 1, "processed": _b.processed + 1, "heartbeat_at": now}))


def touch_bulk(bulk_id: str, now: str) -> None:
    get_store()._execute_affected(
        sa.update(tables.evidence_delete_bulk_runs).where(_equals(_b.bulk_id, bulk_id), _b.state == "running")
        .values(heartbeat_at=now))


def finish_bulk(bulk_id: str, now: str) -> None:
    get_store()._execute_affected(
        sa.update(tables.evidence_delete_bulk_runs).where(_equals(_b.bulk_id, bulk_id), _b.state == "running")
        .values(state="finished", finished_at=now, heartbeat_at=now))


def get_bulk(bulk_id: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.evidence_delete_bulk_runs).where(_equals(_b.bulk_id, bulk_id)))


def bulks_for_source_doc(doc_id: str) -> list[dict]:
    """The latest bulk run of each block of one chat."""
    return get_store()._fetch_all(sa.select(tables.evidence_delete_bulk_runs).where(_b.source_doc_id == doc_id))
