"""Remote AI Job supervisor.

The executor (``provider_remote.execute``) watches its own Job while it runs. This module
covers everything that must keep happening without it:

* **Settlement** ("settlement"): a remote Job is settled when it is terminal and, if the server
  expired it without an Agent report, the run token it carried is revoked (``fenced_at``).
  Until then the run that created it counts as alive: Graph launch, Graph recovery, Stop
  and terminal cleanup all ask :func:`run_has_unsettled_job`.
* **Periodic tick** (:func:`tick`, a daemon thread started at bootstrap): applies the
  stage limits, hands over and scrubs Jobs whose owner run vanished or whose retrieval
  deadline passed, retries token revocation of unconfirmed ends, finishes in-process runs
  whose watch was lost once their Job is settled, and keeps restart holds alive.
  It also sweeps unowned review loops and aged unadmitted Graph requests, even without remote Jobs.
* **Restart hold**: at startup, a run of the previous process whose Job is not settled is
  recorded in ``ai_remote_recovery_holds`` (durable) and kept out of the lease reclaim and
  the Graph lease expiry; its token revocation is attempted at once. The tick heartbeats
  its leases and, once the Job is settled, resumes exactly the restart recovery that was
  skipped for it (end record, group lease release + orphan token revoke, Graph lease
  expiry and the Graph execution recovery / Stop continuation).

The existing tick also resumes stranded Graph executions through their own recovery and refill boundaries.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.ai.invoke.engine.runtime import _svc, logger, REVIEW_LOOP_ORPHAN_TTL_SEC, REVIEW_LOOP_SWEEP_EVERY_TICKS
from flowgate.infra.db import tables

SUPERVISOR_INTERVAL_SEC = 15.0
FENCE_REASON = "remote_termination_unconfirmed"
HOLD_TABLE = "ai_remote_recovery_holds"

_h = tables.ai_remote_recovery_holds.c
_j = tables.agent_jobs.c
_e = tables.graph_attempt_runs.c
_g = tables.graph_runs.c

_thread: Optional[threading.Thread] = None
_thread_lock = threading.Lock()
_stop = threading.Event()
_tick_lock = threading.Lock()


def _store():
    from flowgate.infra.db.connection import get_store
    return get_store()


def _jobs():
    from flowgate.ai.agents.jobs import AgentJobService
    return AgentJobService()


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def available(store=None) -> bool:
    """Is the remote Job schema present? A DB-less unit test or a pre-172 schema has none."""
    if store is None:
        try:
            store = _store()
        except Exception:
            return False
    try:
        if store._db is None:
            return False
    except AttributeError:
        pass
    try:
        checker = store.column_exists
    except AttributeError:
        checker = None
    if checker is None:
        # A store without schema introspection (some test doubles): probe the column.
        try:
            store._fetch_all("SELECT fenced_at FROM agent_jobs WHERE 1 = 0", [])
            return True
        except Exception:
            return False
    try:
        return bool(checker("agent_jobs", "fenced_at"))
    except Exception:
        return True


# ── settlement ───────────────────────────────────────────────────────────────

def run_has_unsettled_job(ai_run_id: Optional[str]) -> bool:
    """Fail closed: an unreadable queue means "maybe still running"."""
    if not ai_run_id or not available():
        return False
    try:
        return bool(_jobs().unsettled_ai_jobs(ai_run_id=str(ai_run_id)))
    except Exception:
        logger.warning("ai-invoke %s: remote Job settlement unreadable; treated as alive", ai_run_id, exc_info=True)
        return True


def executions_unsettled(exec_ids: Iterable[str]) -> bool:
    exec_ids = [e for e in exec_ids if e]
    if not exec_ids or not available():
        return False
    try:
        return bool(_jobs().unsettled_ai_jobs(graph_exec_ids=exec_ids))
    except Exception:
        logger.warning("Graph executions %s: remote Job settlement unreadable; treated as alive",
                       exec_ids, exc_info=True)
        return True


def is_held(ai_run_id: Optional[str]) -> bool:
    """A restart hold that has not been resumed yet (fail closed on a read error)."""
    if not ai_run_id or not available():
        return False
    try:
        return _store()._fetch_one(
            sa.select(_h.run_id).where(_h.run_id == str(ai_run_id), _h.resumed_at.is_(None))) is not None
    except Exception:
        logger.warning("ai-invoke %s: restart hold unreadable; treated as held", ai_run_id, exc_info=True)
        return True


def remote_alive(ai_run_id: Optional[str]) -> bool:
    """The run's remote work is not settled, or its restart recovery is still held."""
    return run_has_unsettled_job(ai_run_id) or is_held(ai_run_id)


def prior_remote_unsettled(run: dict) -> bool:
    """① defensive check for a run that replaces another one.

    Same run (an earlier attempt), the same Graph execution (a replay re-uses it), or --
    outside Graph -- the same group (a group runs one AI run at a time, so any other
    run's live Job there belongs to the run this one follows).
    """
    if not available():
        return False
    exec_id = run.get("graph_exec_id")
    try:
        rows = _jobs().unsettled_ai_jobs(
            ai_run_id=run.get("run_id"),
            graph_exec_ids=[exec_id] if exec_id else None,
            group_id=None if exec_id else run.get("group_id"),
        )
    except Exception:
        logger.warning("ai-invoke %s: previous remote Job state unreadable", run.get("run_id"), exc_info=True)
        return True
    return bool(rows)


# ── fencing (token revocation of an unconfirmed end) ─────────────────────────

def _status_code(exc: Exception):
    try:
        return exc.status_code
    except AttributeError:
        return None


def revoke_token(token_id: Optional[str]) -> bool:
    """Revoke a run token through the audited path. A token that does not exist is fenced."""
    if not token_id:
        return True
    try:
        from flowgate.account.identity.tokens import service as token_service
        token_service.revoke(token_id, reason=FENCE_REASON)
        return True
    except Exception as exc:
        if _status_code(exc) == 404:
            return True
        logger.warning("ai-invoke: token %s revocation failed", token_id, exc_info=True)
        return False


def fence_job(svc, row: dict) -> bool:
    """Revoke the token one Job carried and record it on that Job (and its siblings)."""
    if not revoke_token(row.get("ai_token_id")):
        return False
    try:
        if row.get("ai_token_id"):
            svc.mark_fenced(token_id=row["ai_token_id"])
        svc.mark_fenced(job_id=row["job_id"], attempt_id=row["attempt_id"])
        return True
    except Exception:
        logger.warning("ai-invoke: fence record failed for job %s", row.get("job_id"), exc_info=True)
        return False


def _fence_run(svc, run_id: str) -> bool:
    """Revoke every token the run's Jobs carried on restart."""
    of_run = sa.null() if run_id is None else _j.ai_run_id == run_id    # ``== None`` would be IS NULL
    rows = _store()._fetch_all(
        sa.select(_j.ai_token_id).where(of_run, _j.ai_token_id.is_not(None)).distinct())
    ok = all([revoke_token(r["ai_token_id"]) for r in rows])
    if ok:
        svc.mark_fenced(ai_run_id=run_id)
    return ok


# ── restart hold ─────────────────────────────────────────────────────────────

def _hold_rows(active_only: bool = True) -> list[dict]:
    holds = sa.select(tables.ai_remote_recovery_holds)
    if active_only:
        holds = holds.where(_h.resumed_at.is_(None))
    return _store()._fetch_all(holds.order_by(_h.held_at, _h.run_id))


def held_run_ids() -> set[str]:
    """Runs whose restart recovery is on hold. Raises when it cannot be read."""
    if not available():
        return set()
    return {row["run_id"] for row in _hold_rows()}


def startup_hold_remote_runs() -> set[str]:
    """Before any restart lease recovery: settle what can be settled, hold the rest.

    1. The previous process's Jobs: NEW -> cancelled, claimed -> asked to stop with
       retrieval handed over, terminal -> handed over; settled bodies scrubbed.
    2. Every run that still has an unsettled Job is recorded as held (durable, so a
       second restart keeps it) and its token revocation is attempted immediately.
    Returns the held run ids (including holds left by an earlier restart).
    """
    if not available():
        return set()
    svc = _jobs()
    try:
        settled = svc.sweep_orphaned_ai_jobs()
        if settled:
            logger.info("[ai_invoke] startup settled %d orphaned remote AI Job(s)", settled)
    except Exception:
        logger.warning("[ai_invoke] startup remote AI Job sweep failed", exc_info=True)
    store = _store()
    for row in svc.unsettled_ai_run_ids():
        run_id = row["ai_run_id"]
        if _svc().get_run_record(run_id) is not None:
            continue                    # admitted by this process: its executor owns it
        ts = _stamp()
        existing = store._fetch_one(sa.select(_h.run_id, _h.resumed_at).where(_h.run_id == run_id))
        if existing is None:
            project_id = None
            if row.get("ai_group_id"):
                try:
                    from flowgate.workspace.project.repository import groups as db_groups
                    project_id = (db_groups.get_by_id(row["ai_group_id"]) or {}).get("project_id")
                except Exception:
                    project_id = None
            store._execute(sa.insert(tables.ai_remote_recovery_holds).values(
                run_id=run_id, group_id=row.get("ai_group_id"), project_id=project_id,
                graph_exec_id=row.get("graph_exec_id"), token_id=row.get("ai_token_id"), held_at=ts, updated_at=ts))
        elif existing.get("resumed_at"):
            store._execute(sa.update(tables.ai_remote_recovery_holds).where(_h.run_id == run_id)
                           .values(resumed_at=None, held_at=ts, updated_at=ts))
        _try_fence_hold(svc, run_id)
    held = held_run_ids()
    if held:
        logger.warning("[ai_invoke] startup holds recovery of %d run(s) with a live remote Job", len(held))
    return held


def _try_fence_hold(svc, run_id: str) -> bool:
    store = _store()
    try:
        ok = _fence_run(svc, run_id)
        error = None if ok else "token_revoke_failed"
    except Exception as exc:
        ok, error = False, type(exc).__name__
    ts = _stamp()
    if ok:
        store._execute(sa.update(tables.ai_remote_recovery_holds).where(_h.run_id == run_id)
                       .values(token_revoked_at=sa.func.coalesce(_h.token_revoked_at, ts), last_error=None,
                               updated_at=ts))
    else:
        store._execute(sa.update(tables.ai_remote_recovery_holds).where(_h.run_id == run_id)
                       .values(last_error=error, updated_at=ts))
    return ok


def _graph_lease_deadline() -> str:
    from flowgate.ai.invoke.repository.group_ai_leases import ACTIVE_HEARTBEAT_TTL_SEC
    return (datetime.now(timezone.utc) + timedelta(seconds=ACTIVE_HEARTBEAT_TTL_SEC)).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")


def _heartbeat_hold(hold: dict) -> None:
    """Keep a held run's leases from the expiry-based reclaim."""
    from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
    run_id = hold["run_id"]
    lease = db_group_ai_leases.get_by_run_id(run_id)
    if lease:
        db_group_ai_leases.heartbeat(lease["group_id"], run_id)
    store = _store()
    try:
        table_exists = store.table_exists
    except AttributeError:
        table_exists = None
    if table_exists is None or table_exists("graph_attempt_runs"):
        store._execute(sa.update(tables.graph_attempt_runs)
                       .where(_e.ai_run_id == run_id, _e.status == 'running')
                       .values(lease_expires_at=_graph_lease_deadline()))


def _resume_hold(svc, hold: dict) -> bool:
    """One held run: heartbeat, retry revocation, and resume its recovery once settled."""
    run_id = hold["run_id"]
    try:
        _heartbeat_hold(hold)
    except Exception:
        logger.warning("ai-invoke %s: held lease heartbeat failed", run_id, exc_info=True)
    if not hold.get("token_revoked_at"):
        _try_fence_hold(svc, run_id)
    if svc.unsettled_ai_jobs(ai_run_id=run_id):
        return False
    from flowgate.ai.invoke.engine import admission
    exec_rows = admission.resume_remote_held_recovery(run_id)
    ts = _stamp()
    _store()._execute(sa.update(tables.ai_remote_recovery_holds)
                      .where(_h.run_id == run_id, _h.resumed_at.is_(None))
                      .values(resumed_at=ts, updated_at=ts))
    _continue_graph(exec_rows)
    logger.info("ai-invoke %s: remote Job settled; held restart recovery resumed", run_id)
    return True


def _continue_graph(exec_rows: list[dict]) -> None:
    """The Graph half of the restart recovery for executions that were held."""
    if not exec_rows:
        return
    try:
        from flowgate.flow.graph.run.execution import service as execution
        from flowgate.flow.graph.run import stop
    except Exception:
        logger.warning("Graph recovery modules unavailable for held executions", exc_info=True)
        return
    for row in exec_rows:
        try:
            execution.recover_execution(row["exec_id"])
        except Exception:
            logger.warning("Graph execution recovery failed for held %s", row.get("exec_id"), exc_info=True)
        try:
            stop.on_execution_finished(row.get("group_id"), row.get("run_id"))
        except Exception:
            logger.warning("Graph stop continuation failed for held %s", row.get("exec_id"), exc_info=True)


# ── in-process runs whose watch ended before their Job settled ────────────────

def _live_owner(owner) -> bool:
    from flowgate.ai.agents.jobs import PROCESS_OWNER_PREFIX, retrieval_held_in_process
    owner = str(owner or "")
    prefix = PROCESS_OWNER_PREFIX + ":"
    if not owner.startswith(prefix):
        return False
    if retrieval_held_in_process(owner):
        return True     # a run-less remote API call (probe / AI Evaluation / title) still waiting
    run = _svc().get_run_record(owner[len(prefix):])
    return run is not None and run.get("status") != "finished"


def _settle_in_process(svc) -> None:
    from flowgate.ai.invoke.engine.providers import terminal
    with _svc()._runs_lock:
        runs = list(_svc()._runs.values())
    for run in runs:
        if not run.get("remote_job_active") or run.get("_remote_watch_live"):
            continue
        run_id = run.get("run_id")
        try:
            rows = svc.unsettled_ai_jobs(ai_run_id=run_id)
        except Exception:
            logger.warning("ai-invoke %s: remote Job state unreadable; run kept alive", run_id, exc_info=True)
            continue
        if rows:
            for row in rows:
                if row["status"] in ("NEW", "CLAIMED", "STARTED"):
                    # The executor gave this Job up; it must still stop (idempotent).
                    try:
                        svc.cancel_ai_job(row["job_id"], row["attempt_id"])
                    except Exception:
                        logger.warning("ai-invoke %s: remote Job cancel retry failed", run_id, exc_info=True)
                else:
                    fence_job(svc, row)
            _keep_leases(run)
            continue
        run["remote_job_active"] = False
        if run.get("title_only"):
            with _svc()._runs_lock:
                _svc()._runs.pop(run_id, None)
            continue
        if run.get("lease_cleanup_pending") and run.get("status") != "finished":
            # The worker already reached its terminal boundary and parked the leases.
            terminal.cleanup(run, reason="remote_job_settled")


def _keep_leases(run: dict) -> None:
    from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
    from flowgate.flow.graph.ports import graph_execution_hooks
    try:
        if run.get("group_id") and not run.get("graph_exec_id"):
            db_group_ai_leases.heartbeat(run["group_id"], run["run_id"])
        if run.get("graph_exec_id"):
            graph_execution_hooks.call("heartbeat", str(run["run_id"]))
    except Exception:
        logger.warning("ai-invoke %s: lease heartbeat of a waiting remote run failed", run.get("run_id"),
                       exc_info=True)


# ── the periodic tick ────────────────────────────────────────────────────────

# The previous pass's eligible, unclaimed rows. No time/death inference is made here.
_graph_refill_candidates: dict[str, tuple] = {}


def _recover_graph() -> None:
    """Single-worker deployment (FLOWGATE_WORKERS=1): reuse Graph recovery/refill.

    Expiry only selects candidates; _recover_snapshot alone confirms termination
    and fences loss. Stopping rows continue exclusively through Stop. An unclaimed
    request must have identical state on two consecutive ticks before refill.
    """
    global _graph_refill_candidates
    from flowgate.flow.graph.run.execution import service as execution, store as ledger, scheduling
    from flowgate.flow.graph.run.result import merge as result_merge
    store = _store()
    if not store.table_exists("graph_attempt_runs"):
        _graph_refill_candidates = {}
        return
    rows = store._fetch_all(
        sa.select(tables.graph_attempt_runs, _g.group_id, _g.status.label("run_status"), _g.last_event_seq)
        .join(tables.graph_runs, _g.run_id == _e.run_id)
        .where(sa.or_(sa.and_(_e.status == 'running', _e.lease_expires_at <= ledger.now()),
                      sa.and_(_e.status == 'requested', _g.status.in_(['running', 'paused']))))
        .order_by(_e.created_at, _e.exec_id))
    previous, _graph_refill_candidates = _graph_refill_candidates, {}
    refilled: set[str] = set()
    for row in rows:
        try:
            if is_held(row.get("ai_run_id")):
                continue
            if row["status"] == "running":
                _continue_graph([row])
            elif row.get("ai_run_id"):
                if scheduling.starting(row["exec_id"], row["ai_run_id"]):
                    continue    # CH: admitted, its worktree still being prepared; not ended
                live = _svc().get_run_record(row["ai_run_id"])
                if not live or live.get("status") == "finished":
                    execution.recover_execution(row["exec_id"])
            elif row["run_status"] == "running" and not result_merge.holding(row["run_id"]):
                slots = scheduling.available(row["run_id"], row["group_id"])
                if slots > 0:
                    state = (dict(row), slots)
                    _graph_refill_candidates[row["exec_id"]] = state
                    if previous.get(row["exec_id"]) == state and row["group_id"] not in refilled:
                        refilled.add(row["group_id"])
                        execution.settle(row["group_id"])
        except Exception:
            logger.warning("Graph runtime continuation failed for %s", row.get("exec_id"), exc_info=True)


_unowned_sweep_ticks = 0
_unowned_request_candidates: dict[str, tuple] = {}


def _sweep_unowned() -> None:
    global _unowned_sweep_ticks, _unowned_request_candidates
    _unowned_sweep_ticks += 1
    if _unowned_sweep_ticks % REVIEW_LOOP_SWEEP_EVERY_TICKS:
        return
    previous, _unowned_request_candidates = _unowned_request_candidates, {}
    try:
        store = _store()
        if store is None:
            return
        loops_available = store.table_exists("ai_invoke_document_review_loops")
        graph_available = store.table_exists("graph_attempt_runs")
    except Exception:
        return  # DB-less processes have no recovery work.
    try:
        if loops_available:
            _svc().sweep_unowned_review_loops()
    except Exception:
        logger.warning("unowned review-loop supervisor sweep failed", exc_info=True)
    try:
        if graph_available:
            from flowgate.flow.graph.run.execution import service as execution
            def confirm(row):
                state = tuple(row.get(key) for key in
                              ("status", "ai_run_id", "lease_token", "created_at", "attempt_id"))
                _unowned_request_candidates[row["exec_id"]] = state
                return previous.get(row["exec_id"]) == state
            execution._close_unowned_requests(
                started_before=datetime.now(timezone.utc) - timedelta(seconds=REVIEW_LOOP_ORPHAN_TTL_SEC),
                run_statuses=("running",), reason="stalled_unowned_request", confirm=confirm)
    except Exception:
        logger.warning("unowned Graph request supervisor sweep failed", exc_info=True)


def tick() -> None:
    """One supervisor pass. Each step is independent: one failing never skips the others."""
    with _tick_lock:
        steps = []
        if available():
            svc = _jobs()
            steps.extend((
                ("advance", lambda: svc.advance_ai_jobs()),
                ("sweep", lambda: svc.sweep_orphaned_ai_jobs(_live_owner)),
                ("fence", lambda: [fence_job(svc, row) for row in svc.unfenced_expired_ai_jobs()]),
                ("in_process", lambda: _settle_in_process(svc)),
                ("holds", lambda: [_resume_hold_safely(svc, hold) for hold in _hold_rows()]),
                ("graph", _recover_graph),
            ))
        steps.append(("unowned_sweep", _sweep_unowned))
        for name, step in steps:
            try:
                step()
            except Exception:
                logger.warning("ai-invoke remote supervisor step %s failed", name, exc_info=True)


def _resume_hold_safely(svc, hold: dict) -> None:
    try:
        _resume_hold(svc, hold)
    except Exception:
        logger.warning("ai-invoke %s: held restart recovery could not resume yet", hold.get("run_id"),
                       exc_info=True)


def _loop() -> None:
    while not _stop.wait(SUPERVISOR_INTERVAL_SEC):
        try:
            tick()
        except Exception:
            logger.warning("ai-invoke remote supervisor tick failed", exc_info=True)


def start() -> bool:
    """Start the daemon supervisor once per process (bootstrap)."""
    global _thread
    with _thread_lock:
        if _thread is not None and _thread.is_alive():
            return False
        _stop.clear()
        _thread = threading.Thread(target=_loop, name="ai-remote-job-supervisor", daemon=True)
        _thread.start()
        return True


def stop_supervisor(timeout: float = 5.0) -> None:
    """Stop the daemon supervisor (application shutdown)."""
    global _thread
    _stop.set()
    with _thread_lock:
        thread, _thread = _thread, None
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout)
