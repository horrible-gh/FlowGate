"""Operation job storage.

``operation_job`` (migration 131) CRUD and CAS writes. Every write that moves a job
follows the contract of ``git_concurrency``: the WHERE carries the expected state
(status set / lease_token / cancel flag) and success is the affected-row count from
``_execute_affected`` — never a re-read. Writes whose SET could equal the stored value
bump ``touch_seq`` so MySQL/MariaDB (changed rows) agrees with SQLite/PostgreSQL
(matched rows).

MySQL evaluates a multi-column SET left to right with already-updated values, so any
assignment that reads a column (``claimed_from = status``) comes before the assignment
that overwrites that column. This order has the same meaning on all three engines.
SQLAlchemy writes SET in the column order of the table, so those claims stay SQL text.

Time columns hold ``now_iso()`` strings and callers bind every threshold already
computed in that format. No DB clock function, RETURNING, upsert or SKIP LOCKED.

This module also handles reconciliation claims, DOMAIN_RELEASED wake-up targets,
recovery_required retry claims and kind-filtered candidate reads.

Freeze/pin column writes use ``FREEZE_COLUMNS`` through
``job_write(allow_freeze=True)``; the Group freeze claim lives on ``group_git_state``
(migration 134).
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_j = tables.operation_job.c
_i = tables.server_instance.c
_s = tables.group_git_state.c

WAITING_STATUSES = ("freeze_wait", "pending", "blocked", "retry_wait")
EXECUTING_STATUSES = ("running", "freezing")
TERMINAL_STATUSES = ("succeeded", "failed", "cancelled")

_INSERT_COLUMNS = (
    "job_id", "kind", "project_id", "group_id", "target_key", "request_key",
    "request_key_hash", "request_fingerprint", "has_freeze_phase", "status", "phase",
    "payload", "available_at", "lease_owner", "lease_token", "lease_until",
    "requested_by", "created_at", "updated_at",
)

# Columns an executing context may write through job_write. Freeze/pin columns
# belong to approval-freeze transactions and need allow_freeze=True (approval_freeze only).
WRITABLE_COLUMNS = frozenset((
    "status", "phase", "payload", "evidence", "attempt_count", "available_at",
    "lease_owner", "lease_token", "lease_until", "blocked_domain", "blocked_lock_key",
    "blocked_holder", "blocked_operation", "wait_started_at", "last_error_code",
    "retryable", "release_intent", "recovery_since", "phase_note", "result", "finished_at",
))
FREEZE_COLUMNS = frozenset(("freeze_record", "freeze_completed", "frozen_sha", "frozen_tree", "pin_ref"))


def _non_empty(values: Iterable[str]) -> list:
    values = list(values)
    if not values:
        raise ValueError("empty status set")
    return values


# In these comparisons a missing value matches no row, as in SQL text. SQLAlchemy reads ``== None`` as IS NULL
# and raises on ``< None``.

def _equals(column, value):
    return sa.null() if value is None else column == value


def _at_most(column, value):
    return sa.null() if value is None else column <= value


def _before(column, value):
    return sa.null() if value is None else column < value


def _after(column, value):
    return sa.null() if value is None else column > value


def _claimable(now: str):
    """Publish / freeze / release claimable, as one predicate."""
    due = _at_most(_j.available_at, now)
    return sa.or_(
        sa.and_(_j.status.in_(["pending", "blocked", "retry_wait"]), due, _j.cancel_requested == 0,
                sa.or_(_j.has_freeze_phase == 0, _j.freeze_completed == 1)),
        sa.and_(_j.status == "freeze_wait", due, _j.cancel_requested == 0, _j.release_intent.is_(None)),
        sa.and_(_j.has_freeze_phase == 1, _j.status.in_(["freeze_wait", "pending", "blocked", "retry_wait"]), due,
                sa.or_(_j.cancel_requested == 1, _j.release_intent.is_not(None))),
    )


# ── create / read ───────────────────────────────────────

def insert_job(row: dict) -> None:
    """Insert one job. Raises on a (project_id, kind, request_key_hash) collision; the
    caller re-reads with get_job_by_key and never retries the insert blindly.

    Under PostgreSQL an expected unique violation aborts its transaction, so the caller
    runs this in a transaction of its own.
    """
    unknown = set(row) - set(_INSERT_COLUMNS)
    if unknown:
        raise ValueError(f"unknown operation_job columns: {sorted(unknown)}")
    get_store()._execute(sa.insert(tables.operation_job).values(
        {**{c: row[c] for c in _INSERT_COLUMNS if c in row}, "attempt_count": 0, "touch_seq": 0}))


def get_job(job_id: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.operation_job).where(_j.job_id == job_id))


def get_job_by_key(project_id: str, kind: str, request_key_hash: str) -> Optional[dict]:
    """(g) Idempotent lookup (idx_job_request)."""
    return get_store()._fetch_one(
        sa.select(tables.operation_job)
        .where(_j.project_id == project_id, _j.kind == kind, _j.request_key_hash == request_key_hash))


def count_failed_or_cancelled_by_key_prefix(project_id: str, kind: str, key_prefix: str) -> int:
    """final_approval_publish re-approval seq: failed/cancelled jobs of one doc.

    The doc is identified by the request_key prefix 'fap:{doc_id}:r'; LIKE metacharacters
    in the prefix are escaped with '!' (portable — no backslash, which MySQL treats as a
    string escape).
    """
    escaped = key_prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("n")).select_from(tables.operation_job)
        .where(_j.project_id == project_id, _j.kind == kind, _j.status.in_(["failed", "cancelled"]),
               _j.request_key.like(escaped + "%", escape="!")))
    return int((row or {}).get("n") or 0)


def count_fap_retry_by_key_prefix(project_id: str, key_prefix: str) -> int:
    """FAP attempts eligible for a new key: failed, cancelled, or conflict hand-off.

    A successfully published job stays on its original key so a repeated approval
    returns that job instead of publishing twice.
    """
    escaped = key_prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("n")).select_from(tables.operation_job)
        .where(_j.project_id == project_id, _j.kind == "final_approval_publish",
               sa.or_(_j.status.in_(["failed", "cancelled"]),
                      sa.and_(_j.status == "succeeded", _j.result == "handed_off_to_conflict_review")),
               _j.request_key.like(escaped + "%", escape="!")))
    return int((row or {}).get("n") or 0)


def count_terminal_by_key_prefix(project_id: str, kind: str, key_prefix: str) -> int:
    """Jobs of one request-key prefix that already ended, whatever way (succeeded included).

    branch_merge_publish: a merge that ended (handed off to a conflict that was then aborted,
    or merged) must not hand its result to the next identical request; only a job still in
    flight is "the same click". '!' escapes LIKE metacharacters as above."""
    escaped = key_prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("n")).select_from(tables.operation_job)
        .where(_j.project_id == project_id, _j.kind == kind,
               _j.status.in_(["succeeded", "failed", "cancelled"]),
               _j.request_key.like(escaped + "%", escape="!")))
    return int((row or {}).get("n") or 0)


# ── claim — one job per CAS ───────────────────────────────

def claim_publish(job_id: str, instance_id: str, lease_token: str, lease_until: str, now: str) -> int:
    """pending/blocked/retry_wait -> running. 1 = won, 0 = LOST."""
    return get_store()._execute_affected(
        "UPDATE operation_job "
        "SET claimed_from = status, status = 'running', lease_owner = ?, lease_token = ?, "
        "lease_until = ?, updated_at = ?, touch_seq = touch_seq + 1 "
        "WHERE job_id = ? AND status IN ('pending','blocked','retry_wait') "
        "AND available_at <= ? AND cancel_requested = 0 "
        "AND (has_freeze_phase = 0 OR (freeze_completed = 1 AND frozen_sha IS NOT NULL "
        "AND frozen_tree IS NOT NULL AND pin_ref IS NOT NULL))",
        [instance_id, lease_token, lease_until, now, job_id, now],
    )


def claim_freeze(job_id: str, instance_id: str, lease_token: str, lease_until: str, now: str) -> int:
    """freeze_wait -> freezing (re-freeze). 1 = won, 0 = LOST."""
    return get_store()._execute_affected(
        "UPDATE operation_job "
        "SET claimed_from = status, status = 'freezing', lease_owner = ?, lease_token = ?, "
        "lease_until = ?, updated_at = ?, touch_seq = touch_seq + 1 "
        "WHERE job_id = ? AND status = 'freeze_wait' AND available_at <= ? "
        "AND cancel_requested = 0 AND release_intent IS NULL",
        [instance_id, lease_token, lease_until, now, job_id, now],
    )


def claim_release(job_id: str, instance_id: str, lease_token: str, lease_until: str, now: str) -> int:
    """Waiting job with a freeze record and a cancel/release intent -> freezing (release)."""
    return get_store()._execute_affected(
        "UPDATE operation_job "
        "SET claimed_from = status, status = 'freezing', lease_owner = ?, lease_token = ?, "
        "lease_until = ?, updated_at = ?, touch_seq = touch_seq + 1 "
        "WHERE job_id = ? AND has_freeze_phase = 1 "
        "AND status IN ('freeze_wait','pending','blocked','retry_wait') "
        "AND (cancel_requested = 1 OR release_intent IS NOT NULL) AND available_at <= ?",
        [instance_id, lease_token, lease_until, now, job_id, now],
    )


# ── lease ───────────────────────────────────────────────────────────

def renew_lease(job_id: str, lease_token: str, now: str, lease_until: str) -> int:
    """Extend a lease that is still unexpired by the holder's own clock. 0 = lost.

    touch_seq: renew_now and the loop can renew twice in one second with the same
    lease_until, which MySQL would otherwise report as 0 rows — a false LeaseLost.
    """
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _equals(_j.lease_token, lease_token),
               _j.status.in_(["running", "freezing"]), _after(_j.lease_until, now))
        .values(lease_until=lease_until, updated_at=now, touch_seq=_j.touch_seq + 1))


def job_write(job_id: str, lease_token: str, expected_statuses: Iterable[str],
              changes: dict, now: str, *, allow_freeze: bool = False) -> int:
    """Every phase/evidence/status write of an executing context. 0 = LeaseLost.

    The lease_token + status set condition rejects late writes; touch_seq keeps
    a no-op SET at 1 affected row on MySQL.
    """
    allowed = WRITABLE_COLUMNS | FREEZE_COLUMNS if allow_freeze else WRITABLE_COLUMNS
    unknown = set(changes) - allowed
    if unknown:
        raise ValueError(f"job_write cannot set: {sorted(unknown)}")
    statuses = _non_empty(expected_statuses)
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _equals(_j.lease_token, lease_token), _j.status.in_(statuses))
        .values({**changes, "updated_at": now, "touch_seq": _j.touch_seq + 1}))


# ── candidates ─────────────────────────────────────────────

def _of_kinds(kinds: Optional[Iterable[str]]) -> list:
    """Optional condition on ``kind``: the Runner only picks kinds it has an executor for,
    so a kind whose executor is not installed yet never eats a project's candidate cap."""
    return [] if kinds is None else [_j.kind.in_(_non_empty(kinds))]


def claimable_projects(now: str, kinds: Optional[Iterable[str]] = None) -> list[dict]:
    """(i)-1 Projects with a claimable job and their oldest created_at."""
    of_kinds = _of_kinds(kinds)
    return get_store()._fetch_all(
        sa.select(_j.project_id, sa.func.min(_j.created_at).label("oldest"))
        .where(_claimable(now), *of_kinds).group_by(_j.project_id))


def claimable_jobs(project_id: str, now: str, limit: int,
                   kinds: Optional[Iterable[str]] = None) -> list[dict]:
    """(i)-2 Oldest claimable jobs of one project. The round-robin cursor across projects
    is application memory (the caller), not stored."""
    of_kinds = _of_kinds(kinds)
    return get_store()._fetch_all(
        sa.select(_j.job_id, _j.kind, _j.status, _j.has_freeze_phase, _j.cancel_requested, _j.release_intent)
        .where(_j.project_id == project_id, _claimable(now), *of_kinds)
        .order_by(_j.created_at, _j.job_id).limit(int(limit)))


def _reclaimable(threshold: str):
    """The owner_dead / lease_expired predicate shared by (j) and (k)."""
    alive_owner = sa.select(_i.instance_id).where(_i.instance_id == _j.lease_owner, _i.status == "alive")
    return sa.or_(sa.and_(_j.lease_until.is_not(None), _before(_j.lease_until, threshold)),
                  _j.lease_owner.is_(None), sa.not_(sa.exists(alive_owner)))


def list_expired_leases(threshold: str, limit: int) -> list[dict]:
    """(j) running/freezing jobs whose lease lapsed or whose owner is not alive.

    threshold = now - CLOCK_SKEW_MARGIN_SEC. Read only — moving these jobs is the
    Sweeper's reconcile (reconcile_claim below); nothing re-claims running/freezing
    for execution (invariant I3).
    """
    return get_store()._fetch_all(
        sa.select(_j.job_id, _j.lease_token, _j.lease_owner, _j.lease_until, _j.status)
        .where(_j.status.in_(["running", "freezing"]), _reclaimable(threshold))
        .order_by(_j.lease_until).limit(int(limit)))


def reconcile_claim(job_id: str, status: str, seen_token: Optional[str], seen_owner: Optional[str],
                    threshold: str, instance_id: str, lease_token: str, lease_until: str,
                    reason: str, now: str) -> int:
    """(k) Take an expired/orphaned running|freezing job for reconcile — one Sweeper wins.

    The token/owner read by (j) are re-checked NULL-safely (None = the stored NULL) and the
    death predicate is the same as (j), with the same threshold.
    """
    same_token = _j.lease_token.is_(None) if seen_token is None else _j.lease_token == seen_token
    same_owner = _j.lease_owner.is_(None) if seen_owner is None else _j.lease_owner == seen_owner
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _j.status == status, same_token, same_owner, _reclaimable(threshold))
        .values(lease_owner=instance_id, lease_token=lease_token, lease_until=lease_until, reconcile_claimed=1,
                reconcile_reason=reason, updated_at=now, touch_seq=_j.touch_seq + 1))


def recovery_retry_candidates(now: str, since_after: str, limit: int) -> list[dict]:
    """Jobs in recovery_required due for an automatic reconcile, inside the window."""
    return get_store()._fetch_all(
        sa.select(_j.job_id)
        .where(_j.status == "recovery_required", _at_most(_j.available_at, now),
               _after(_j.recovery_since, since_after))
        .order_by(_j.available_at, _j.job_id).limit(int(limit)))


def claim_recovery(job_id: str, instance_id: str, lease_token: str, lease_until: str,
                   now: str, since_after: str, threshold: str) -> int:
    """Reconciliation claim: lease on a recovery_required job, status unchanged.

    A lease another Sweeper still holds (lease_until >= threshold) loses the CAS, so a
    retry runs on one instance at a time.
    """
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _j.status == "recovery_required", _at_most(_j.available_at, now),
               _after(_j.recovery_since, since_after),
               sa.or_(_j.lease_until.is_(None), _before(_j.lease_until, threshold)))
        .values(lease_owner=instance_id, lease_token=lease_token, lease_until=lease_until, updated_at=now,
                touch_seq=_j.touch_seq + 1))


# ── wake-up targets ──────────────────────────

def blocked_job_ids(lock_key: str, limit: int) -> list[str]:
    rows = get_store()._fetch_all(
        sa.select(_j.job_id)
        .where(_equals(_j.blocked_lock_key, lock_key), _j.status.in_(["blocked", "freeze_wait"]))
        .order_by(_j.created_at, _j.job_id).limit(int(limit)))
    return [r["job_id"] for r in rows]


def blocked_job_ids_of_project(project_id: str, limit: int) -> list[str]:
    """domain '*' release (a whole project freed): any blocked/freeze_wait job there."""
    rows = get_store()._fetch_all(
        sa.select(_j.job_id)
        .where(_j.project_id == project_id, _j.status.in_(["blocked", "freeze_wait"]))
        .order_by(_j.created_at, _j.job_id).limit(int(limit)))
    return [r["job_id"] for r in rows]


# ── cancel ────────────────────────────────────────────────────────

def cancel_unfrozen_waiting(job_id: str, now: str, result: str) -> int:
    """(a) Waiting job without a freeze record -> cancelled at once."""
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _j.status.in_(["freeze_wait", "pending", "blocked", "retry_wait"]),
               sa.or_(_j.has_freeze_phase == 0, _j.freeze_record.is_(None)),
               sa.or_(_j.kind != "final_approval_publish",
                      sa.and_(_j.lease_token.is_(None), _j.lease_owner.is_(None), _j.lease_until.is_(None))))
        .values(status="cancelled", cancel_requested=1, finished_at=now, result=result,
                lease_owner=None, lease_token=None, lease_until=None, updated_at=now,
                touch_seq=_j.touch_seq + 1))


def cancel_unstarted_gate_publish(job_id: str, now: str, note: str) -> int:
    """(Stop): a ``gate_publish`` job no worker ever claimed (still waiting, never
    run: no attempt, no lease) did nothing outside the DB, so it is cancelled at once; ``phase_note`` tells why."""
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _j.kind == "gate_publish", _j.status.in_(["pending", "blocked", "retry_wait"]),
               _j.attempt_count == 0, _j.lease_token.is_(None))
        .values(status="cancelled", cancel_requested=1, finished_at=now, result=note, phase_note=note,
                lease_owner=None, lease_token=None, lease_until=None, updated_at=now,
                touch_seq=_j.touch_seq + 1))


def gate_publish_reopen(job_id: str, now: str) -> int:
    """(retry): a parked ``gate_publish`` job (``recovery_required``, no live lease)
    goes back to ``pending`` - the same job, its phase and evidence kept. A new claim gives it a new lease, so a lease
    of an earlier claim can never write again."""
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _j.kind == "gate_publish", _j.status == "recovery_required",
               sa.or_(_j.lease_until.is_(None), _before(_j.lease_until, now)))
        .values(status="pending", available_at=now, cancel_requested=0, phase_note=None, retryable=1,
                recovery_since=None, attempt_count=0, lease_owner=None, lease_token=None, lease_until=None,
                updated_at=now, touch_seq=_j.touch_seq + 1))


def source_card_reopen(job_id: str, now: str) -> int:
    """A waiting ``source_card_create`` job (parked for recovery, between two tries, or behind a lock) may be claimed
    now, with its tries counted from the start. No other kind, and never a job someone holds a live lease of."""
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _j.kind == "source_card_create",
               _j.status.in_(["recovery_required", "retry_wait", "blocked"]),
               sa.or_(_j.lease_until.is_(None), _before(_j.lease_until, now)))
        .values(status="pending", available_at=now, phase_note=None, retryable=1, recovery_since=None,
                attempt_count=0, lease_owner=None, lease_token=None, lease_until=None, updated_at=now,
                touch_seq=_j.touch_seq + 1))


def gate_publish_close(job_id: str, now: str, status: str, result: str, note: Optional[str],
                       from_statuses: Iterable[str]) -> int:
    """end a ``gate_publish`` job that no writer holds (no live lease):
    ``succeeded`` (effects confirmed) or ``cancelled`` (no effect / recovery abandoned, told by ``phase_note``). One
    CAS: a job a worker claimed meanwhile is not closed (0 = the caller answers ``gate_job_active``)."""
    if status not in ("succeeded", "cancelled"):
        raise ValueError(f"a gate job does not end {status!r}")
    statuses = _non_empty(from_statuses)
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _j.kind == "gate_publish", _j.status.in_(statuses),
               sa.or_(_j.lease_until.is_(None), _before(_j.lease_until, now)))
        .values(status=status, finished_at=now, result=result, phase_note=note,
                cancel_requested=1 if status == "cancelled" else 0,
                lease_owner=None, lease_token=None, lease_until=None, updated_at=now,
                touch_seq=_j.touch_seq + 1))


def gate_publish_park(job_id: str, now: str, code: str, note: str) -> int:
    """(Stop): a waiting ``gate_publish`` job whose earlier claim already acted is
    parked in ``recovery_required`` (never retried on its own) for a person's retry or resolve."""
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _j.kind == "gate_publish", _j.status.in_(["pending", "blocked", "retry_wait"]),
               _j.lease_token.is_(None))
        .values(status="recovery_required", last_error_code=code, phase_note=note, retryable=1,
                recovery_since=None, lease_owner=None, lease_token=None, lease_until=None, updated_at=now,
                touch_seq=_j.touch_seq + 1))


def mark_cancel_for_release(job_id: str, release_intent: str, now: str) -> int:
    """Idle freeze job: persist release intent, including recovery before the first freeze step.
    Only release may claim it; pin verification still gates its terminal state.
    """
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id,
               _j.status.in_(["freeze_wait", "pending", "blocked", "retry_wait", "recovery_required"]),
               _j.has_freeze_phase == 1, _j.release_intent.is_(None), _j.cancel_requested == 0,
               _j.lease_token.is_(None), _j.lease_owner.is_(None), _j.lease_until.is_(None),
               _j.phase.in_(["freeze_pending", "F1", "F3", "publish_pending", "admission", "fetched"]))
        .values(cancel_requested=1, release_intent=release_intent, status="freeze_wait", available_at=now,
                updated_at=now, touch_seq=_j.touch_seq + 1))


def requeue_approval_recovery(job_id: str, now: str, threshold: str) -> int:
    """Manual re-judge beyond the automatic window: same job, phase, evidence and intent.
    A fenced old writer cannot write; resource locks still protect any live Git command.
    """
    from flowgate.delivery.gate.jobs.store import approval_rejudgeable
    if not approval_rejudgeable(get_job(job_id) or {}, threshold=threshold):
        return 0
    to_release = sa.or_(_j.release_intent.is_not(None), _j.phase.in_(["freeze_pending", "F1", "F3"]))
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _j.kind == "final_approval_publish", _j.status == "recovery_required",
               sa.or_(sa.and_(_j.lease_token.is_(None), _j.lease_owner.is_(None), _j.lease_until.is_(None)),
                      _before(_j.lease_until, threshold)))
        .values(status=sa.case((to_release, "freeze_wait"), else_="retry_wait"),
                available_at=now, lease_owner=None, lease_token=None, lease_until=None,
                recovery_since=sa.case((_j.release_intent.is_(None), sa.null()), else_=_j.recovery_since),
                updated_at=now, touch_seq=_j.touch_seq + 1))


def mark_cancel_requested(job_id: str, now: str) -> int:
    """(c) Executing job: flag only; the executor checks it at a phase boundary."""
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _j.status.in_(["freezing", "running"]), _j.kind != "final_approval_publish")
        .values(cancel_requested=1, updated_at=now, touch_seq=_j.touch_seq + 1))


# ── Group freeze claim (migration 134) ─────────────────────

def touch_job_lease(job_id: str, lease_token: str, expected_statuses: Iterable[str], now: str) -> int:
    """(q) first UPDATE: the job lease still ours, inside the claim's transaction."""
    statuses = _non_empty(expected_statuses)
    return get_store()._execute_affected(
        sa.update(tables.operation_job)
        .where(_j.job_id == job_id, _equals(_j.lease_token, lease_token), _j.status.in_(statuses))
        .values(touch_seq=_j.touch_seq + 1, updated_at=now))


def set_group_freeze_claim(group_id: str, job_id: str, state: str, now: str) -> int:
    """(q) second UPDATE. 1 = the claim is this job's (first time or same job again),
    0 = another job holds it (or the Group has no group_git_state row)."""
    return get_store()._execute_affected(
        sa.update(tables.group_git_state)
        .where(_equals(_s.group_id, group_id),
               sa.or_(_s.approval_freeze_job_id.is_(None), _equals(_s.approval_freeze_job_id, job_id)))
        .values(approval_freeze_job_id=job_id, approval_freeze_state=state, approval_freeze_at=now,
                touch_seq=_s.touch_seq + 1))


def clear_group_freeze_claim(group_id: str, job_id: str) -> int:
    """Clear freeze claim: only the owning job's claim. 0 = not (or no longer) ours."""
    return get_store()._execute_affected(
        sa.update(tables.group_git_state)
        .where(_equals(_s.group_id, group_id), _equals(_s.approval_freeze_job_id, job_id))
        .values(approval_freeze_job_id=None, approval_freeze_state=None, approval_freeze_at=None,
                touch_seq=_s.touch_seq + 1))


def get_group_freeze_claim(group_id: str) -> Optional[dict]:
    """{'job_id', 'state', 'at'} or None."""
    row = get_store()._fetch_one(sa.select(tables.group_git_state).where(_equals(_s.group_id, group_id)))
    if not row or not row.get("approval_freeze_job_id"):
        return None
    return {"job_id": row["approval_freeze_job_id"], "state": row.get("approval_freeze_state"),
            "at": row.get("approval_freeze_at")}


def group_state_exists(group_id: str) -> bool:
    return get_store()._fetch_one(sa.select(_s.group_id).where(_equals(_s.group_id, group_id))) is not None


def projects_with_kind(kind: str) -> list[str]:
    """Orphan pin sweep: only projects that ever had a job of this kind can hold
    a pin the sweep may delete."""
    rows = get_store()._fetch_all(
        sa.select(_j.project_id).where(_j.kind == kind).distinct().order_by(_j.project_id))
    return [r["project_id"] for r in rows]


def active_jobs_of_group(group_id: str, kind: str) -> list[dict]:
    """Non-terminal jobs of one Group and kind, oldest first (used by the approval
    in-flight probe and the approval-retry route; idx_job_group, migration 135)."""
    return get_store()._fetch_all(
        sa.select(tables.operation_job)
        .where(_equals(_j.group_id, group_id), _j.kind == kind, _j.status.not_in(TERMINAL_STATUSES))
        .order_by(_j.created_at, _j.job_id))


def jobs_of_group(group_id: str, kind: str, statuses: Iterable[str]) -> list[dict]:
    """Jobs of one Group and kind in the given statuses, oldest first (used by the
    cleanup job's pin record and the orphan pin sweep's cleanup_terminal)."""
    values = _non_empty(statuses)
    return get_store()._fetch_all(
        sa.select(tables.operation_job)
        .where(_equals(_j.group_id, group_id), _j.kind == kind, _j.status.in_(values))
        .order_by(_j.created_at, _j.job_id))
