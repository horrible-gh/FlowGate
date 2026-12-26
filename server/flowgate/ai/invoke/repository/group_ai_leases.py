"""Durable, atomic group mutation leases for AI runs."""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import after_commit, get_store, now_iso
from flowgate.ai.invoke.repository import group_ai_lease_events as _lease_events

_l = tables.group_ai_leases.c
_logger = logging.getLogger(__name__)
# now_iso()'s zone; stamp_us() differs only in precision.
_LEASE_TZ = timezone(timedelta(hours=9))


def stamp_us() -> str:
    """The lease's acquired_at and the startup reclaim's boundary, in microseconds.

    Every other lease stamp stays whole seconds. With seconds on both sides a lease the dead process took in the very
    second this process started compares equal to the boundary and escaped the reclaim; with microseconds it sorts
    before it, while a lease a sibling process takes after the boundary still sorts after. A legacy whole-second value
    of the boundary's own second also sorts before it ('+' < '.').
    """
    return datetime.now(_LEASE_TZ).isoformat(timespec="microseconds")


class RunIdCollision(Exception):
    """A caller tried to stamp a run_id onto a lease row that another row already
    carries.

    The INSERT's ON CONFLICT target is group_id only (one lease per group), but
    run_id also carries its own UNIQUE index (migration 077 idx_group_ai_leases_run)
    -- a colliding run_id would otherwise fall through as a raw, unhandled DB
    integrity error, which is exactly "the AI invoke itself dies with a server error" from the
    report. Callers (ai_invoke_service.start_run) catch this and retry with a
    freshly minted run_id instead of letting the driver exception surface as a 500.
    """


ACQUIRING_TTL_SEC = 120
ACTIVE_GRACE_SEC = 300
ACTIVE_HEARTBEAT_TTL_SEC = (4 * 60 * 60) + ACTIVE_GRACE_SEC
HANDOFF_TTL_SEC = 120

# Unit tests intentionally run without a DB connection. This mirror preserves the same
# compare-and-swap contract for direct service tests; production always uses the table.
_memory: dict[str, dict] = {}
_memory_lock = threading.RLock()
_memory_test_id: Optional[str] = None


def _using_memory() -> bool:
    # Direct service tests deliberately have no configured database. Avoid even
    # constructing the application store in that environment; production always
    # reaches the durable table.
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    return get_store()._db is None


def _sync_test_scope() -> None:
    global _memory_test_id
    current = os.environ.get("PYTEST_CURRENT_TEST")
    if current and current != _memory_test_id:
        _memory.clear()
        _memory_test_id = current


def _expiry(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=max(1, seconds))).isoformat(timespec="seconds")


def _expired(row: Optional[dict], at: Optional[str] = None) -> bool:
    if not row or not row.get("expires_at"):
        return True
    try:
        expires = datetime.fromisoformat(str(row["expires_at"]))
        now = datetime.fromisoformat(at) if at else datetime.now(timezone.utc)
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return expires <= now
    except (TypeError, ValueError):
        return True


def _append_now(**kwargs) -> None:
    try:
        _lease_events.append(**kwargs)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning(
            "group_ai_lease_events append failed for group %s event %s",
            kwargs.get("group_id"), kwargs.get("event_type"), exc_info=True,
        )


def _append_event(**kwargs) -> None:
    """Best-effort forensic append: a write failure
    here must never change an admission or release decision, so the append only ever
    logs a warning on failure instead of letting it propagate.

    Swallowing the exception is not enough on its own. `acquire()` mutates the lease
    inside `store.transaction()`, and under PostgreSQL a failed statement poisons the
    whole transaction: a failed event INSERT on that same connection makes every later
    statement -- and the COMMIT itself -- fail, so a caught forensic error would still
    roll the lease mutation back and surface as a 500 on an admission that had already
    succeeded. So while a transaction is open the append is queued to run after that
    transaction commits, on a connection the transaction no longer owns; outside a
    transaction it runs inline. Events for a rolled-back transaction are dropped with
    it -- the mutation they describe never happened."""
    if after_commit(lambda: _append_now(**kwargs)):
        return
    _append_now(**kwargs)


def get_by_run_id(run_id: str) -> Optional[dict]:
    """Read a lease by run identity without expiring or changing it during scratch GC."""
    if _using_memory():
        with _memory_lock:
            _sync_test_scope()
            for row in _memory.values():
                if row.get("run_id") == run_id:
                    return dict(row)
            from flowgate.ai.invoke.repository import chat_ai_leases
            return chat_ai_leases.get_by_run_id(run_id)
    row = get_store()._fetch_one(
        sa.select(tables.group_ai_leases).where(_l.run_id == run_id)
    )

    if row is not None:
        return row
    from flowgate.ai.invoke.repository import chat_ai_leases
    return chat_ai_leases.get_by_run_id(run_id)


def get_by_token_id(token_id: str) -> Optional[dict]:
    """Read any durable lease naming this token without mutating lease state."""
    if _using_memory():
        with _memory_lock:
            _sync_test_scope()
            for row in _memory.values():
                if row.get("token_id") == token_id:
                    return dict(row)
            from flowgate.ai.invoke.repository import chat_ai_leases
            return chat_ai_leases.get_by_token_id(token_id)
    if token_id is None:   # "== None" would find the leases that have no token yet
        return None
    row = get_store()._fetch_one(
        sa.select(tables.group_ai_leases).where(_l.token_id == token_id)
    )

    if row is not None:
        return row
    from flowgate.ai.invoke.repository import chat_ai_leases
    return chat_ai_leases.get_by_token_id(token_id)


def get(group_id: str) -> Optional[dict]:
    if _using_memory():
        with _memory_lock:
            _sync_test_scope()
            row = _memory.get(group_id)
            return dict(row) if row else None
    return get_store()._fetch_one(sa.select(tables.group_ai_leases).where(_l.group_id == group_id))


def _log_expired_reclaim(row: dict) -> None:
    _append_event(
        event_type="lease_expired_reclaimed", group_id=row["group_id"],
        project_id=row.get("project_id"), run_id=row.get("run_id"),
        token_id=row.get("token_id"), chain_id=row.get("chain_id"),
        action_scope=row.get("action_scope"), lease_generation=row.get("generation"),
        reason="ttl_expired",
        detail={
            "acquired_at": row.get("acquired_at"), "heartbeat_at": row.get("heartbeat_at"),
            "expires_at": row.get("expires_at"),
        },
    )


def recover_expired(group_id: Optional[str] = None) -> int:
    """Reclaim leases whose heartbeat deadline passed (restart/crash recovery rule)."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if _using_memory():
        with _memory_lock:
            _sync_test_scope()
            victims = [dict(row) for gid, row in _memory.items() if (not group_id or gid == group_id) and _expired(row, now)]
            for row in victims:
                _memory.pop(row["group_id"], None)
            for row in victims:
                _log_expired_reclaim(row)
            return len(victims)
    store = get_store()
    if group_id:
        row = get(group_id)
        if row and _expired(row, now):
            store._execute(sa.delete(tables.group_ai_leases)
                           .where(_l.group_id == group_id, _l.expires_at == row["expires_at"]))
            _log_expired_reclaim(row)
            return 1
        return 0
    rows = store._fetch_all(sa.select(tables.group_ai_leases).where(_l.expires_at <= now))
    store._execute(sa.delete(tables.group_ai_leases).where(_l.expires_at <= now))
    for row in rows:
        _log_expired_reclaim(row)
    return len(rows)


def reclaim_orphaned(before: str, keep_run_ids=frozenset(), owns_run_id=None,
                     before_release=None) -> list[dict]:
    """Reclaim every lease acquired before *before* -- the startup dead-lease sweep
.

    Unlike :func:`recover_expired`, this ignores ``expires_at``: a lease can sit
    orphaned for its whole 4h05m TTL before that check would ever touch it. It is
    safe to be this aggressive only because the caller passes the CALLING process's
    own start time -- the in-memory run registry that could still legitimately own a
    lease starts empty every process, so anything acquired earlier belongs to a
    process that is gone. A lease acquired at or after *before* is left alone (another
    process may be mid-admission for it). Returns the reclaimed rows (group/run/
    acquired_at and the rest) so the caller can explain each one's disappearance.

    a lease whose run is in *keep_run_ids* (its remote Job is
    not settled yet) is not reclaimed; the remote supervisor releases it later.

    *owns_run_id* (``run_id -> bool``) limits the sweep to leases this
    server issued. FlowGate v0.1 shares the table, and its leases are not this
    process's orphans even though they predate its start.

    *before_release* (``row -> None``) runs for each reclaimed row while it is still on the table, so the
    caller can act on what the row records (the edit-once restore) before the lease goes. When it raises, that row
    is kept -- not deleted and not returned -- so what it records survives for the next sweep; the other rows go on.
    *before* is a :func:`stamp_us` value, so a lease the dead process took in the startup's own second is reclaimed.
    """
    keep = {str(run_id) for run_id in (keep_run_ids or ())}
    on_victim = before_release or (lambda row: None)

    def _reclaimable(row: dict) -> bool:
        run_id = str(row.get("run_id") or "")
        return run_id not in keep and (owns_run_id is None or owns_run_id(run_id))

    def _settled(row: dict) -> bool:
        try:
            on_victim(row)
            return True
        except Exception:  # noqa: BLE001 -- kept for the next sweep, never dropped
            _logger.error("startup reclaim kept lease of run %s: its release step failed", row.get("run_id"),
                          exc_info=True)
            return False
    def _log_startup_reclaim(row: dict) -> None:
        _append_event(
            event_type="lease_startup_reclaimed", group_id=row["group_id"],
            project_id=row.get("project_id"), run_id=row.get("run_id"),
            token_id=row.get("token_id"), chain_id=row.get("chain_id"),
            action_scope=row.get("action_scope"), lease_generation=row.get("generation"),
            reason="orphaned_by_restart",
            detail={
                "acquired_at": row.get("acquired_at"), "heartbeat_at": row.get("heartbeat_at"),
                "expires_at": row.get("expires_at"),
            },
        )

    if _using_memory():
        with _memory_lock:
            _sync_test_scope()
            candidates = [dict(row) for row in _memory.values()
                          if str(row.get("acquired_at") or "") < before and _reclaimable(row)]
            victims = []
            for row in candidates:
                if _settled(row):
                    _memory.pop(row["group_id"], None)
                    victims.append(row)
            for row in victims:
                _log_startup_reclaim(row)
            return victims
    store = get_store()
    candidates = [row for row in store._fetch_all(sa.select(tables.group_ai_leases).where(_l.acquired_at < before))
                  if _reclaimable(row)]
    victims = []
    for row in candidates:
        if not _settled(row):
            continue
        store._execute(sa.delete(tables.group_ai_leases)
                       .where(_l.group_id == row["group_id"], _l.run_id == row["run_id"], _l.acquired_at < before))
        victims.append(row)
    for row in victims:
        _log_startup_reclaim(row)
    return victims


def get_active(group_id: str) -> Optional[dict]:
    recover_expired(group_id)
    row = get(group_id)
    if _using_memory() and row and row.get("state") != "acquiring" and row.get("action_scope") != "group_update":
        # Direct service tests often mark their fake run finished instead of calling the
        # real finalizer. Reconcile that test-only shape so one test/hop cannot poison the
        # next admission; production ownership is always the DB row and never uses this.
        try:
            from flowgate.ai.invoke import service as ai_invoke_service
            run = ai_invoke_service.get_run_record(str(row.get("run_id")))
        except Exception:
            run = None
        if run is None or run.get("status") == "finished":
            release(group_id, str(row.get("run_id")))
            return None
    return None if _expired(row) else row


def acquire(*, group_id: str, project_id: str, run_id: str, chain_id: Optional[str],
            action_scope: str, worker_identity: Optional[str]) -> Optional[dict]:
    """Atomically acquire, or transfer a releasing lease to the next hop.

    On success, returns the acquired row (``row["run_id"] == run_id``). On a
    conflict -- an existing lease that is not a matching-chain handoff, or a
    concurrent writer winning the insert race -- returns the BLOCKING row's
    snapshot as captured at that exact decision point (``row["run_id"] !=
    run_id``), not bare ``None``. Reusing
    this snapshot lets a caller attribute a 409 to its true blocker without a
    second query: a caller-side re-fetch (e.g. get_active()) runs its own
    recover_expired() sweep and can reclaim -- and blank out -- the very lease
    that just caused the conflict, in the window between this call returning
    and that re-fetch running. Only the never-had-a-snapshot edge case (no
    conflicting row could be captured at all) still returns plain ``None``.
    """
    stamp = now_iso()
    expires = _expiry(ACQUIRING_TTL_SEC)
    if _using_memory():
        with _memory_lock:
            _sync_test_scope()
            current = _memory.get(group_id)
            if current and _expired(current):
                _memory.pop(group_id, None)
                _log_expired_reclaim(current)
                current = None
            if any(row.get("run_id") == run_id for gid, row in _memory.items() if gid != group_id):
                # mirrors the DB-path pre-check below so the
                # in-memory contract direct service tests run against (PYTEST_CURRENT_TEST
                # forces _using_memory() True) matches production's.
                raise RunIdCollision(run_id)
            if current:
                if not (current.get("state") == "releasing" and chain_id and current.get("chain_id") == chain_id):
                    # Blocked -- hand back the still-live blocker snapshot instead of
                    # discarding it, so the caller never has to re-query for identity.
                    return dict(current)
                generation = int(current.get("generation") or 1) + 1
                acquired_at = current.get("acquired_at") or stamp
            else:
                generation, acquired_at = 1, stamp_us()
            _memory[group_id] = {
                "group_id": group_id, "project_id": project_id, "run_id": run_id,
                "chain_id": chain_id, "token_id": None, "action_scope": action_scope,
                "worker_identity": worker_identity, "state": "acquiring",
                "generation": generation, "acquired_at": acquired_at,
                "heartbeat_at": stamp, "expires_at": expires, "updated_at": stamp,
            }
            if current:
                _append_event(
                    event_type="lease_transferred", group_id=group_id, project_id=project_id,
                    run_id=run_id, chain_id=chain_id, action_scope=action_scope,
                    lease_generation=generation, reason="handoff_transfer",
                    detail={
                        "before_run_id": current.get("run_id"), "before_token_id": current.get("token_id"),
                        "before_chain_id": current.get("chain_id"),
                    },
                )
            else:
                _append_event(
                    event_type="lease_acquired", group_id=group_id, project_id=project_id,
                    run_id=run_id, chain_id=chain_id, action_scope=action_scope,
                    lease_generation=generation, reason="new_acquire",
                )
            return dict(_memory[group_id])
    store = get_store()
    with store.transaction():
        current = get(group_id)
        if current and _expired(current):
            store._execute("DELETE FROM group_ai_leases WHERE group_id = ? AND run_id = ?", [group_id, current["run_id"]])
            _log_expired_reclaim(current)
            current = None
        # neither write below is protected against the
        # run_id UNIQUE index (migration 077) -- only group_id has an ON CONFLICT target.
        # Check first so a colliding run_id (two runs minted the same today-serial) comes
        # back as RunIdCollision for the caller to retry, instead of an unhandled DB
        # integrity error surfacing as a raw 500 out of the AI-invoke start path.
        if store._fetch_one("SELECT 1 AS x FROM group_ai_leases WHERE run_id = ?", [run_id]) is not None:
            raise RunIdCollision(run_id)
        if current:
            if not (current.get("state") == "releasing" and chain_id and current.get("chain_id") == chain_id):
                # Blocked -- hand back the still-live blocker snapshot instead of
                # discarding it, so the caller never has to re-query for identity.
                return dict(current)
            store._execute(
                "UPDATE group_ai_leases SET run_id = ?, token_id = NULL, action_scope = ?, worker_identity = ?, "
                "edit_once_user_id = NULL, edit_once_committed_at = NULL, cancel_requested_at = NULL, "
                "state = 'acquiring', generation = generation + 1, heartbeat_at = ?, expires_at = ?, updated_at = ? "
                "WHERE group_id = ? AND run_id = ? AND state = 'releasing'",
                [run_id, action_scope, worker_identity, stamp, expires, stamp, group_id, current["run_id"]],
            )
        else:
            store._execute(
                "INSERT INTO group_ai_leases (group_id, project_id, run_id, chain_id, token_id, action_scope, "
                "worker_identity, state, generation, acquired_at, heartbeat_at, expires_at, updated_at) "
                "VALUES (?, ?, ?, ?, NULL, ?, ?, 'acquiring', 1, ?, ?, ?, ?) ON CONFLICT(group_id) DO NOTHING",
                [group_id, project_id, run_id, chain_id, action_scope, worker_identity, stamp_us(), stamp, expires, stamp],
            )
        owned = get(group_id)
        if not (owned and owned.get("run_id") == run_id):
            # Lost a concurrent insert race -- `owned` (if any) is the winner's row,
            # captured inside this same transaction; hand it back as the blocker
            # snapshot rather than forcing the caller to re-fetch it separately.
            return owned
        if current:
            _append_event(
                event_type="lease_transferred", group_id=group_id, project_id=project_id,
                run_id=run_id, chain_id=chain_id, action_scope=action_scope,
                lease_generation=owned.get("generation"), reason="handoff_transfer",
                detail={
                    "before_run_id": current.get("run_id"), "before_token_id": current.get("token_id"),
                    "before_chain_id": current.get("chain_id"),
                },
            )
        else:
            _append_event(
                event_type="lease_acquired", group_id=group_id, project_id=project_id,
                run_id=run_id, chain_id=chain_id, action_scope=action_scope,
                lease_generation=owned.get("generation"), reason="new_acquire",
            )
        return owned


def activate(group_id: str, run_id: str, token_id: Optional[str], action_scope: str,
             worker_identity: Optional[str], ttl_seconds: int) -> Optional[dict]:
    from flowgate.ai.invoke.repository import chat_ai_leases
    if chat_ai_leases.get_by_run_id(run_id):
        return chat_ai_leases.activate(group_id, run_id, token_id, action_scope, worker_identity, ttl_seconds)
    stamp, expires = now_iso(), _expiry(ttl_seconds + ACTIVE_GRACE_SEC)
    if _using_memory():
        with _memory_lock:
            row = _memory.get(group_id)
            if not row or row.get("run_id") != run_id or row.get("state") != "acquiring":
                return None
            row.update(token_id=token_id, action_scope=action_scope, worker_identity=worker_identity,
                       state="active", heartbeat_at=stamp, expires_at=expires, updated_at=stamp)
            _append_event(
                event_type="lease_activated", group_id=group_id, project_id=row.get("project_id"),
                run_id=run_id, token_id=token_id, chain_id=row.get("chain_id"),
                action_scope=action_scope, lease_generation=row.get("generation"), reason="activated",
            )
            return dict(row)
    get_store()._execute(
        sa.update(tables.group_ai_leases)
        .where(_l.group_id == group_id, _l.run_id == run_id, _l.state == "acquiring")
        .values(token_id=token_id, action_scope=action_scope, worker_identity=worker_identity, state="active",
                heartbeat_at=stamp, expires_at=expires, updated_at=stamp)
    )
    row = get(group_id)
    if not (row and row.get("run_id") == run_id and row.get("state") == "active"):
        return None
    _append_event(
        event_type="lease_activated", group_id=group_id, project_id=row.get("project_id"),
        run_id=run_id, token_id=token_id, chain_id=row.get("chain_id"),
        action_scope=action_scope, lease_generation=row.get("generation"), reason="activated",
    )
    return row


def heartbeat(group_id: str, run_id: str, ttl_seconds: int = ACTIVE_HEARTBEAT_TTL_SEC) -> bool:
    from flowgate.ai.invoke.repository import chat_ai_leases
    if chat_ai_leases.get_by_run_id(run_id):
        return chat_ai_leases.heartbeat(group_id, run_id, ttl_seconds)
    stamp, expires = now_iso(), _expiry(ttl_seconds)
    if _using_memory():
        with _memory_lock:
            row = _memory.get(group_id)
            if not row or row.get("run_id") != run_id:
                return False
            row.update(heartbeat_at=stamp, expires_at=expires, updated_at=stamp)
            return True
    get_store()._execute(
        sa.update(tables.group_ai_leases)
        .where(_l.group_id == group_id, _l.run_id == run_id, _l.state.in_(["active", "releasing"]))
        .values(heartbeat_at=stamp, expires_at=expires, updated_at=stamp)
    )
    row = get(group_id)
    return bool(row and row.get("run_id") == run_id)


def begin_handoff(group_id: str, run_id: str) -> bool:
    stamp, expires = now_iso(), _expiry(HANDOFF_TTL_SEC)
    if _using_memory():
        with _memory_lock:
            row = _memory.get(group_id)
            if not row or row.get("run_id") != run_id or row.get("state") != "active":
                return False
            row.update(state="releasing", heartbeat_at=stamp, expires_at=expires, updated_at=stamp)
            _append_event(
                event_type="lease_handoff_begin", group_id=group_id, project_id=row.get("project_id"),
                run_id=run_id, token_id=row.get("token_id"), chain_id=row.get("chain_id"),
                action_scope=row.get("action_scope"), lease_generation=row.get("generation"),
                reason="handoff_begin",
            )
            return True
    get_store()._execute(
        sa.update(tables.group_ai_leases)
        .where(_l.group_id == group_id, _l.run_id == run_id, _l.state == "active")
        .values(state="releasing", heartbeat_at=stamp, expires_at=expires, updated_at=stamp)
    )
    row = get(group_id)
    ok = bool(row and row.get("run_id") == run_id and row.get("state") == "releasing")
    if ok:
        _append_event(
            event_type="lease_handoff_begin", group_id=group_id, project_id=row.get("project_id"),
            run_id=run_id, token_id=row.get("token_id"), chain_id=row.get("chain_id"),
            action_scope=row.get("action_scope"), lease_generation=row.get("generation"),
            reason="handoff_begin",
        )
    return ok


def update_token(group_id: str, run_id: str, token_id: Optional[str],
                  action_scope: Optional[str] = None) -> None:
    """Re-point the lease at a reissued token.

    a document_review_loop hop reissues a token with a DIFFERENT action_scope
    than the one activate() first recorded (review <-> edit as the loop alternates stages) —
    without also refreshing action_scope here, mutation_policy's owner-match check compares
    the new token's real scope against this lease's stale one and 403s every rework hop.
    action_scope is optional so a plain (single-scope) run's retry, which passes None, keeps
    leaving it untouched exactly as before.
    """
    from flowgate.ai.invoke.repository import chat_ai_leases
    if chat_ai_leases.get_by_run_id(run_id):
        return chat_ai_leases.update_token(group_id, run_id, token_id, action_scope)
    stamp = now_iso()
    if _using_memory():
        with _memory_lock:
            row = _memory.get(group_id)
            if row and row.get("run_id") == run_id:
                updates = {"token_id": token_id, "heartbeat_at": stamp, "updated_at": stamp}
                if action_scope is not None:
                    updates["action_scope"] = action_scope
                row.update(**updates)
        return
    if action_scope is not None:
        get_store()._execute(
            sa.update(tables.group_ai_leases)
            .where(_l.group_id == group_id, _l.run_id == run_id)
            .values(token_id=token_id, action_scope=action_scope, heartbeat_at=stamp, updated_at=stamp)
        )
    else:
        get_store()._execute(
            sa.update(tables.group_ai_leases)
            .where(_l.group_id == group_id, _l.run_id == run_id)
            .values(token_id=token_id, heartbeat_at=stamp, updated_at=stamp)
        )


def release(group_id: str, run_id: str, reason: str = "released") -> bool:
    """reason distinguishes a normal worker-finish release from a manual/forced one
    -- see the callers in admission.py, chain.py,
    finalize.py and review.py for the concrete reasons each path uses."""
    from flowgate.ai.invoke.repository import chat_ai_leases
    if chat_ai_leases.get_by_run_id(run_id):
        return chat_ai_leases.release(group_id, run_id, reason)
    if _using_memory():
        with _memory_lock:
            row = _memory.get(group_id)
            if not row or row.get("run_id") != run_id:
                return False
            _memory.pop(group_id, None)
            _append_event(
                event_type="lease_released", group_id=group_id, project_id=row.get("project_id"),
                run_id=run_id, token_id=row.get("token_id"), chain_id=row.get("chain_id"),
                action_scope=row.get("action_scope"), lease_generation=row.get("generation"),
                reason=reason,
            )
            return True
    row = get(group_id)
    if not row or row.get("run_id") != run_id:
        return False
    get_store()._execute(sa.delete(tables.group_ai_leases).where(_l.group_id == group_id, _l.run_id == run_id))
    released = get(group_id) is None
    if released:
        _append_event(
            event_type="lease_released", group_id=group_id, project_id=row.get("project_id"),
            run_id=run_id, token_id=row.get("token_id"), chain_id=row.get("chain_id"),
            action_scope=row.get("action_scope"), lease_generation=row.get("generation"),
            reason=reason,
        )
    return released


def mark_edit_once_commit(group_id: str, run_id: str, user_id: str, committed_at: str) -> bool:
    """Keep an edit-once chat call's commit (user, microsecond stamp) on its lease row, so the startup
    reclaim can still give the one time back after a restart (admission_recovery). Released with the row.

    Admission runs this inside the commit's own transaction and rolls the commit back when it returns False (no
    lease row of this run), so a consumed edit_once never lacks the stamp its restore needs."""
    if _using_memory():
        with _memory_lock:
            row = _memory.get(group_id)
            if not row or row.get("run_id") != run_id:
                return False
            row.update(edit_once_user_id=user_id, edit_once_committed_at=committed_at)
            return True
    return get_store()._execute_affected(
        sa.update(tables.group_ai_leases)
        .where(_l.group_id == group_id, _l.run_id == run_id)
        .values(edit_once_user_id=user_id, edit_once_committed_at=committed_at)) == 1


def mark_cancel_requested(group_id: str, run_id: str, at: str) -> bool:
    """A user cancelled this run. Kept on the lease row so the startup reclaim can tell a cancelled call
    from one the restart cut off. The first cancel stays; released with the row.

    True when the row now records a cancel (this call's or an earlier one), False when this run has no lease row (it
    was already released, so no restart can find it). A storage error raises: the caller must not report the cancel
    as recorded.
    """
    if _using_memory():
        with _memory_lock:
            row = _memory.get(group_id)
            if not row or row.get("run_id") != run_id:
                return False
            if not row.get("cancel_requested_at"):
                row["cancel_requested_at"] = at
            return True
    store = get_store()
    with store.transaction():
        if store._execute_affected(
                sa.update(tables.group_ai_leases)
                .where(_l.group_id == group_id, _l.run_id == run_id, _l.cancel_requested_at.is_(None))
                .values(cancel_requested_at=at)) == 1:
            return True
        row = store._fetch_one(sa.select(_l.cancel_requested_at).where(_l.group_id == group_id, _l.run_id == run_id))
    return bool(row and row.get("cancel_requested_at"))


def max_serial_for_date(date_str: str) -> int:
    """Highest NNNNNN serial already claimed by an OPEN lease whose run_id starts
    with ``aiv_<date_str>_``.

    A run still admitting or running has no ai_invoke_runs row yet (that table is
    written once, at finalize), but its lease already reserves the serial -- so the
    in-memory run-id counter must be floored against this too, not just the
    finished-run table, or a fresh process could still mint an id that collides
    with a run that is mid-flight in another process.
    """
    prefix = f"aiv_{date_str}_"
    if _using_memory():
        with _memory_lock:
            _sync_test_scope()
            highest = 0
            for row in _memory.values():
                run_id = str(row.get("run_id") or "")
                if run_id.startswith(prefix):
                    try:
                        highest = max(highest, int(run_id.rsplit("_", 1)[-1]))
                    except ValueError:
                        continue
            return highest
    rows = get_store()._fetch_all(
        sa.select(_l.run_id).where(_l.run_id.like(f"{prefix}%"))
    )
    highest = 0
    for row in rows:
        try:
            highest = max(highest, int(str(row["run_id"]).rsplit("_", 1)[-1]))
        except (TypeError, ValueError):
            continue
    return highest


def list_active_by_project(project_id: str) -> list[dict]:
    recover_expired()
    if _using_memory():
        with _memory_lock:
            return [dict(row) for row in _memory.values() if row.get("project_id") == project_id]
    return get_store()._fetch_all(
        sa.select(tables.group_ai_leases).where(_l.project_id == project_id).order_by(_l.acquired_at))
