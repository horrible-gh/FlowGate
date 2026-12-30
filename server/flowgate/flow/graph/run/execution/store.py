"""execution ledger. Call requests under the Flow guard; all ownership writes are CAS."""
from __future__ import annotations

import json
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.ai.invoke.repository.group_ai_leases import ACTIVE_HEARTBEAT_TTL_SEC
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.ports.graph_execution_hooks import ExecutionLeaseLost

_e = tables.graph_attempt_runs.c
_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c


class LeaseLost(ExecutionLeaseLost):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def deadline():
    return (datetime.now(timezone.utc) + timedelta(seconds=ACTIVE_HEARTBEAT_TTL_SEC)).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")


def _equals(column, value):
    """As in SQL text, a missing value matches no row; ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


def get(exec_id):
    return run_store._one(sa.select(tables.graph_attempt_runs).where(_equals(_e.exec_id, exec_id)))


def _assignment_columns():
    from flowgate.ai.roles import assignment_store
    return assignment_store.ledger_columns_available()


def request(attempt_id, run_id, kind, payload, assignment=None):
    """``assignment`` = ``(stage, seq)`` of the stage assignment making this request (the earlier change the earlier implementation, DB-1
    W-11): stored in ``assignment_stage`` / ``assignment_seq`` once migration 164 added them, so the request is
    found again by its assignment (R-9). None, or a DB without the columns: the request is written as before.
    the stored request also carries ``run_event_seq`` (the run event it was made at)."""
    if kind not in ("write", "review", "rework"):
        raise ValueError(kind)
    if run_store._one("SELECT 1 AS present FROM graph_attempt_runs WHERE attempt_id = ? "
                      "AND status IN ('requested', 'running')", [attempt_id]):
        raise LeaseLost("attempt already has an execution")
    exec_id = "exe_" + secrets.token_hex(12)
    # the run event this request was made at (the run's ``last_event_seq`` inside the guard
    # making it), so its AI launches are told to the command whose events hold it, never by their time.
    stored = dict(payload)
    anchor = run_store._one("SELECT last_event_seq FROM graph_runs WHERE run_id = ?", [run_id])
    if anchor and anchor.get("last_event_seq") is not None:
        stored["run_event_seq"] = int(anchor["last_event_seq"])
    columns, values = "", []
    if assignment is not None and _assignment_columns():
        columns, values = ", assignment_stage, assignment_seq", [assignment[0], int(assignment[1])]
    count = run_store._affected(
        "INSERT INTO graph_attempt_runs (exec_id, attempt_id, run_id, kind, status, created_at, request_json"
        + columns + ") SELECT ?, ?, ?, ?, 'requested', ?, ?" + ", ?" * len(values) + " WHERE EXISTS "
        "(SELECT 1 FROM graph_node_attempts WHERE attempt_id = ? AND run_id = ? AND status = 'active' "
        "AND COALESCE(result_commit, '') = '' AND COALESCE(integration_status, 'none') IN ('', 'none'))",
        [exec_id, attempt_id, run_id, kind, now(), json.dumps(stored, ensure_ascii=False), *values,
         attempt_id, run_id])
    if count != 1:
        raise LeaseLost("attempt is not active")
    return exec_id


def eligible(row):
    return bool(run_store._one(
        sa.select(_a.attempt_id).select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_equals(_a.attempt_id, row["attempt_id"]), _a.status == "active",
               _r.status.in_(["running", "paused"]))))


def _attempt_goes_on():
    """The attempt of the ``graph_attempt_runs`` row being updated is active and its run is not over."""
    return sa.exists(
        sa.select(_a.attempt_id).select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_a.attempt_id == _e.attempt_id, _a.status == "active", _r.status.in_(["running", "paused"])))


def acquire(exec_id, ai_run_id):
    token = secrets.token_hex(24)
    count = run_store._affected(
        sa.update(tables.graph_attempt_runs)
        .where(_equals(_e.exec_id, exec_id), _e.status == "requested", _attempt_goes_on())
        .values(status="running", lease_token=token, lease_expires_at=deadline(), ai_run_id=ai_run_id))
    if count != 1:
        raise LeaseLost("execution acquire refused")
    return token


def renew(exec_id, token):
    count = run_store._affected(
        sa.update(tables.graph_attempt_runs)
        .where(_equals(_e.exec_id, exec_id), _equals(_e.lease_token, token), _e.status == "running",
               _e.lease_expires_at > now(), _e.cancel_requested_at.is_(None), _attempt_goes_on())
        .values(lease_expires_at=deadline(), lease_touch_seq=_e.lease_touch_seq + 1))
    if count != 1:
        raise LeaseLost("execution renew refused")


def finish(exec_id, token, status, expected="running"):
    if status not in ("ended", "cancelled", "lost") or expected not in ("requested", "running"):
        raise ValueError((expected, status))
    if expected == "requested" and status != "cancelled":
        raise ValueError("unacquired executions can only be cancelled")
    ended_at = now()
    # No token names the unacquired execution here, unlike the lease comparisons above.
    held = _e.lease_token.is_(None) if token is None else _e.lease_token == token
    lapsed = [_e.lease_expires_at <= now()] if status == "lost" else []
    count = run_store._affected(
        sa.update(tables.graph_attempt_runs)
        .where(_equals(_e.exec_id, exec_id), _e.status == expected, held, *lapsed)
        .values(status=status, ended_at=ended_at))
    if count != 1:
        raise LeaseLost("execution terminal update refused")


def end(exec_id, token):
    finish(exec_id, token, "ended")


def cancel(exec_id, token, expected="running"):
    finish(exec_id, token, "cancelled", expected)


def mark_lost(exec_id, token):
    finish(exec_id, token, "lost")


def request_cancel(exec_id, token):
    count = run_store._affected(
        sa.update(tables.graph_attempt_runs)
        .where(_equals(_e.exec_id, exec_id), _equals(_e.lease_token, token), _e.status == "running")
        .values(cancel_requested_at=now(), lease_touch_seq=_e.lease_touch_seq + 1))
    if count != 1:
        raise LeaseLost("execution cancel request refused")


def cancel_requested(exec_id, ai_run_id):
    """Cancel only this launcher's unacquired request."""
    return run_store._affected(
        sa.update(tables.graph_attempt_runs)
        .where(_equals(_e.exec_id, exec_id), _e.status == "requested", _e.lease_token.is_(None),
               _equals(_e.ai_run_id, ai_run_id))
        .values(status="cancelled", ended_at=now()))


def cancel_ineligible(exec_id):
    """A losing launcher may only cancel an unowned request whose prerequisites disappeared."""
    return run_store._affected(
        sa.update(tables.graph_attempt_runs)
        .where(_equals(_e.exec_id, exec_id), _e.status == "requested", _e.lease_token.is_(None),
               sa.not_(_attempt_goes_on()))
        .values(status="cancelled", ended_at=now()))


def working(run_id):
    return bool(run_store._one(
        sa.select(_e.exec_id).where(_e.run_id == run_id, _e.status.in_(["requested", "running"])).limit(1)))


# the run-end hand-offs in flight (in-process). An execution that ended on its own and was owned to its end
# is followed by its finalize's run-end stage (the instruction approval and the result stage, the result's review or
# approval); until that stage is over the run is still worked on (``settle.working``), so it never goes idle between
# the execution's ledger end and what follows it. Cleared by the finalize (``handoff_end``) or after the TTL.
HANDOFF_TTL_SEC = 600
_handoffs: dict[str, tuple[str, float]] = {}            # exec_id -> (run_id, deadline)
_handoffs_lock = threading.Lock()


def begin_handoff(exec_id, run_id):
    """Marks past the TTL go here: a read (``handing_off``) drops none."""
    with _handoffs_lock:
        clock = time.monotonic()
        for left in [key for key, (_owner, until) in _handoffs.items() if until <= clock]:
            del _handoffs[left]
        _handoffs[exec_id] = (run_id, clock + HANDOFF_TTL_SEC)


def end_handoff(exec_id):
    """-> the run whose hand-off ended, or None."""
    with _handoffs_lock:
        found = _handoffs.pop(exec_id, None)
    return found[0] if found else None


def handing_off(run_id):
    """A read only: a mark past the TTL counts for nothing and stays where it is."""
    with _handoffs_lock:
        clock = time.monotonic()
        return any(owner == run_id and until > clock for owner, until in _handoffs.values())
