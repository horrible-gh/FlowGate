"""Shared pieces of the TR Self-check runs repository: its errors, the host capacity lock and
the processor reservations, the value checks, the row normalization, the run lookup, the queue
claim fence, the verify quota count and the progress time stamp.

Split out of ``tr_self_check_runs.py``, which imports every name here back but ``_equals``,
``_below`` and ``_driver_sqlstate``, so ``flowgate.delivery.report.repository.tr_self_check_runs``
still exports them. This module must not import ``tr_self_check_runs``.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

import sqlalchemy as sa

from flowgate.infra.db import dialect as _dialect
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_r = tables.tr_self_check_runs.c

_MAX_TAIL_BYTES = 64 * 1024  # 64 KiB UTF-8 encoded byte limit
_MAX_DIAGNOSTIC_CHARS = 2000


class SelfCheckAlreadyRunningError(Exception):
    """Raised when a pending/running self-check already exists for (project_id, group_id)."""

    def __init__(self, message: str, existing_run_id: str | None = None):
        super().__init__(message)
        self.existing_run_id = existing_run_id


class DraftOwnerClosedError(Exception):
    """A draft run's owner token is consumed, revoked or gone, so it can no longer own a run."""


class SelfCheckHostCapacityError(Exception):
    """The host has no processor left to reserve. Raised inside the
    insert's transaction before the row exists, so nothing is written."""

    def __init__(self, limit: int, reserved_total: int, reserved_protected: int, requested: int,
                 desired: int):
        super().__init__(f"host capacity exhausted: {reserved_total}/{limit} reserved")
        self.limit = limit
        self.reserved_total = reserved_total
        self.reserved_protected = reserved_protected
        self.requested = requested
        self.desired = desired


def _equals(column, value):
    """``column = value`` as SQL compares it: None matches no row, where ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


def _below(column, value):
    """``column < value`` as SQL compares it: None matches no row, where SQLAlchemy would raise."""
    return sa.null() if value is None else column < value


#: The one row every reserving admission locks first (migration 164).
CAPACITY_LOCK_ID = "host_capacity"


def _lock_host_capacity(store) -> None:
    """Serialize reserving admissions across every instance sharing the store: the first
    statement of the insert's transaction. SQLite: a no-op UPDATE takes the database write
    lock. PostgreSQL / MySQL: a locking read of the row waits for a holder, then reads the
    committed state. A missing row locks nothing, so the admission fails closed."""
    if store.dialect == _dialect.SQLITE:
        locked = store._execute_affected(
            "UPDATE tr_self_check_capacity_lock SET updated_at = updated_at WHERE lock_id = ?",
            [CAPACITY_LOCK_ID])
    else:
        locked = store._fetch_one(
            "SELECT lock_id FROM tr_self_check_capacity_lock WHERE lock_id = ? FOR UPDATE",
            [CAPACITY_LOCK_ID]) is not None
    if not locked:
        raise RuntimeError("tr_self_check_capacity_lock row is missing")


def host_reservations(host_node_key: str | None, limit: int) -> tuple[int, int]:
    """``(total, protected)`` of the host's active (pending/running) runs' reservations.

    D 3.5 (5): a run of any project, group or instance counts; a run whose host is unknown
    counts for the requesting host (and, when the requesting host is unknown itself, every
    active run counts); a run without a stored reservation counts as the whole ``limit``.
    ``protected`` is the part held by runs in recovery (recovering / incomplete)."""
    store = get_store()
    active = sa.select(_r.cpu_reservation, _r.recovery_state).where(_r.status.in_(["pending", "running"]))
    if host_node_key is not None:
        active = active.where(sa.or_(_r.host_node_key == host_node_key, _r.host_node_key.is_(None)))
    total = protected = 0
    for row in store._fetch_all(active) or []:
        value = row.get("cpu_reservation")
        reserved = value if isinstance(value, int) and value >= 1 else limit
        total += reserved
        if row.get("recovery_state") not in (None, "none"):
            protected += reserved
    return total, protected


def decide_reservation(limit: int, serial_reserve: int, reserved_total: int, desired: int) -> int | None:
    """R for a request wishing ``desired`` processors, or None when nothing is free (D 3.5 (4)).

    The first processor is granted whenever one is free; the part above 1 only from what is
    left after the serial reserve, so serial runs are not easily refused because of parallel
    ones. The reserve is a rule inside the cap, never a way over it."""
    free = limit - reserved_total
    if free < 1:
        return None
    extra = max(0, min(desired - 1, free - 1 - serial_reserve))
    return 1 + extra


def _require_open_owner(store, owner_token_id: str) -> None:
    """Fail the draft insert unless its TR(new) owner token is still unconsumed and unrevoked.

    runs inside the insert's transaction. On MySQL/PostgreSQL the row lock
    (FOR UPDATE) is taken BEFORE the insert, the same order token consumption takes it
    before link_owner_runs, so a registration either waits for this insert to commit (and
    its link then sees the row) or has already consumed the token (and this insert rolls
    back). SQLite has no FOR UPDATE; there the insert runs first and its write lock
    serializes the two the same way.
    """
    sql = "SELECT consumed_at, revoked_at FROM tokens WHERE token_id = ?"
    if store.dialect != _dialect.SQLITE:
        sql += " FOR UPDATE"
    row = store._fetch_one(sql, [owner_token_id])
    if row is None or row.get("consumed_at") or row.get("revoked_at"):
        raise DraftOwnerClosedError(f"draft owner token {owner_token_id} is no longer open")


def compute_active_key(project_id: str, group_id: str) -> str:
    """Canonical active key: SHA-256(UTF-8(project_id) + NUL + UTF-8(group_id)) in lowercase hex."""
    payload = f"{project_id}\0{group_id}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest().lower()


def _validate_hash64(value: str | None, field: str) -> None:
    """Validate DB0007 SHA-256 lowercase hexadecimal contract before writes."""
    if value is not None and (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise ValueError(f"{field} must be a lowercase SHA-256 hex digest")


def _driver_sqlstate(exc: Exception) -> str | None:
    """The error's SQLSTATE under the name its driver uses: ``pgcode``, else ``sqlstate``."""
    try:
        code = exc.pgcode
    except AttributeError:
        code = None
    if code:
        return code
    try:
        return exc.sqlstate
    except AttributeError:
        return None


def _is_active_key_unique_violation(exc: Exception) -> bool:
    """Identify only the active_key UNIQUE constraint across supported drivers."""
    try:
        constraint = exc.diag.constraint_name
    except AttributeError:
        constraint = None
    if constraint:
        return "active_key" in constraint.lower() and _driver_sqlstate(exc) == "23505"
    args = exc.args
    message = str(exc).lower()
    if args and args[0] == 1062:
        return "active_key" in message
    return (
        "unique constraint failed: tr_self_check_runs.active_key" in message
        and exc.__class__.__name__ == "IntegrityError"
    )


def _truncate_tail(text: str | None) -> str | None:
    """Limit stored output tail to 64 KiB of UTF-8 bytes without breaking UTF-8 characters."""
    if text is None:
        return None
    raw = text.encode("utf-8")
    if len(raw) <= _MAX_TAIL_BYTES:
        return text
    tail = raw[-_MAX_TAIL_BYTES:]
    return tail.decode("utf-8", errors="ignore")


def _truncate_diagnostic(text: str | None) -> str | None:
    if text is None:
        return None
    if len(text) > _MAX_DIAGNOSTIC_CHARS:
        return text[:_MAX_DIAGNOSTIC_CHARS]
    return text


def _normalize_row(row: dict | None) -> dict | None:
    if row is None:
        return None
    res = dict(row)
    for b_col in ("timed_out", "cancel_requested", "source_changed_during_run",
                  "worktree_state_changed", "cleanup_pending"):
        if b_col in res and res[b_col] is not None:
            res[b_col] = bool(res[b_col])
    for l_col in ("index_lock_before", "index_lock_after"):
        if l_col in res and res[l_col] is not None:
            res[l_col] = bool(res[l_col])
    if "args_json" in res and isinstance(res["args_json"], str):
        try:
            res["args"] = json.loads(res["args_json"])
        except Exception:
            res["args"] = []
    if "env_keys_json" in res and isinstance(res["env_keys_json"], str):
        try:
            res["env_keys"] = json.loads(res["env_keys_json"])
        except Exception:
            res["env_keys"] = []
    return res


def get_run(run_id: str) -> dict | None:
    """Lookup run by primary key."""
    row = get_store()._fetch_one(
        sa.select(tables.tr_self_check_runs).where(_equals(_r.self_check_run_id, run_id)))
    return _normalize_row(row)


def _claim_fence(claim: str | None) -> tuple[str, list[Any]]:
    """: the WHERE fragment that fences a queue worker's write to its own claim.

    ``claim`` is the token ``claim_next_queued`` stored in ``queue_lease_owner`` for one claim of
    one worker. A lease that lapsed before any spawn hands the run back to the queue
    (``release_expired_claims`` clears the token) and a later claim stores a new one, so a
    worker that resumes after losing its claim matches nothing and writes nothing. None = no
    fence (a pre-queue run, recovery, cancel, the reaper)."""
    if claim is None:
        return "", []
    return " AND queue_lease_owner = ?", [claim]


class SelfCheckQuotaExhausted(Exception):
    code = "selfcheck_quota_exhausted"


def verify_used(stage_key: str, store=None) -> int:
    row = (store or get_store())._fetch_one(
        sa.select(sa.func.coalesce(sa.func.sum(_r.verify_started_count), 0).label("used"))
        .where(_equals(_r.verify_stage_key, stage_key)))
    return int(row["used"])


def _progress_stamp() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
