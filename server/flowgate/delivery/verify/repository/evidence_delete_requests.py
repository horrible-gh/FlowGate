"""Durable chat AI evidence delete requests (migration 234).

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

from flowgate.infra.db.connection import get_store, is_unique_violation, now_iso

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
    columns = ", ".join(_COLUMNS)
    placeholders = ", ".join("?" for _ in _COLUMNS)
    store = get_store()
    for _ in range(3):  # the pending row that won may be decided before it is read: then insert again
        try:
            with store.transaction():
                inserted = store.insert_isolated(
                    f"INSERT INTO evidence_delete_requests ({columns}) VALUES ({placeholders})",
                    [row[key] for key in _COLUMNS], "fg_edr_ins")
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
    return get_store()._fetch_one("SELECT * FROM evidence_delete_requests WHERE request_id = ?", [request_id])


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
    columns = ", ".join(f"{key} = ?" for key in sets)
    placeholders = ", ".join("?" for _ in allowed)
    where, params = f"request_id = ? AND status IN ({placeholders})", [request_id, *allowed]
    if alive_at is not None:
        where, params = where + " AND expires_at > ?", [*params, alive_at]
    if due_at is not None:
        where, params = where + " AND expires_at <= ?", [*params, due_at]
    affected = get_store()._execute_affected(
        f"UPDATE evidence_delete_requests SET {columns} WHERE {where}", [*sets.values(), *params])
    return get(request_id) if affected else None


def find_pending(ts_doc_id: str, evidence_key: str, content_sha256: Optional[str]) -> Optional[dict]:
    """The pending request for one evidence file, if any (its pending slot is unique)."""
    return get_store()._fetch_one(
        "SELECT * FROM evidence_delete_requests WHERE pending_slot = ? AND status = 'pending'",
        [pending_slot(ts_doc_id, evidence_key, content_sha256)],
    )


def list_for_source_doc(doc_id: str, limit: int = 500) -> list[dict]:
    """Requests a chat (its CH document) made, oldest first."""
    rows = get_store()._fetch_all(
        "SELECT * FROM evidence_delete_requests WHERE source_doc_id = ? "
        "ORDER BY created_at DESC, request_id DESC LIMIT ?",
        [doc_id, int(limit)],
    )
    return list(reversed(rows))


def list_expired_pending(now: str, limit: int = 200) -> list[dict]:
    return get_store()._fetch_all(
        "SELECT * FROM evidence_delete_requests WHERE status = 'pending' AND expires_at <= ? "
        "ORDER BY expires_at ASC LIMIT ?",
        [now, int(limit)],
    )


def list_deleting(updated_before: str, limit: int = 200) -> list[dict]:
    """Approved deletes not finished since ``updated_before`` (a process stopped, or the report was not rebuilt)."""
    return get_store()._fetch_all(
        "SELECT * FROM evidence_delete_requests WHERE status = 'deleting' AND updated_at <= ? "
        "ORDER BY updated_at ASC LIMIT ?",
        [updated_before, int(limit)],
    )
