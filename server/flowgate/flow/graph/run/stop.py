"""Stop: end a run's work and leave it idle (stopped) — ``POST /runs/{run_id}/stop``.

idle(blocked_recovery) also accepts Stop via the same stopping path; an
unfinished Time Machine refuses it with 409 ``graph_time_machine_in_progress``. Stop preserves the
``recovery_reset_required`` round-split marker.

Pause (``POST /runs/{run_id}/pause``) keeps the run's work going; Stop ends it, in this order:

(a) one Flow guard transaction, under the exclusive hold of the Flow's Stop gate (``fencing.exclusive``: every
    attempt token side effect in flight - a source write, a document registration or verdict, a chat command's
    creation or spawn - completes first, and none starts until the commit): the run becomes ``stopping``, every
    ``requested`` execution ``cancelled`` and every ``running`` one gets ``cancel_requested_at``; the commands this run
    has on the command queue are cancelled or asked to end, so none starts after it. From this commit
    on the fence (``fencing``) refuses every attempt token write, result, finalize hand-off and review report of the
    run, and ``acquire`` refuses a new execution (``execution_store.eligible``: running / paused only). The Flow
    stays locked (``editing.LOCKED``).
(b) outside every guard: the running executions' AI writing / review / rework processes are cancelled through the
    existing kill path (``ai_invoke_service.cancel_run``: the process tree kill), and their end is awaited for the
    existing kill path's own wait (``KILL_WAIT_SEC``). The commands this run started on its command cards are cancelled
    and awaited the same way; commands a person started on a card go on.
(c) only once every process is confirmed ended, in one guard: the executions are ``cancelled``, the active attempts
    ``invalidated`` (``user_stop``) and their tokens revoked through the existing reclaim path;
(d) in the same guard the open / review nodes that are not done go back to ``pending``; outside it the worktrees of
    the attempts this Stop invalidated are removed (``workspace.cleanup``: Git locks are never taken inside a Flow
    guard);
(e) once each workspace is removed or retained safely, in a last guard the run becomes ``idle`` with
    the reason ``stopped`` and the Flow is unlocked. Done nodes keep their state. Stopped work is
    automatically snapshotted to lasting refs before removal; a snapshot/cleanup failure retains the original
    workspace but does not keep the run locked. Requested/running processes still block completion.

A process whose end is not confirmed within the wait keeps the run ``stopping`` (a ``stop_pending`` run event names
the reason) and nothing of (c)~(e) happens; the fence goes on refusing. Worktree disposal failures instead
record ``cleanup_preserved`` and keep the source for a later clean-up; they no longer block Stop. the run's merge sessions (``graph_attempt_merge``) are aborted before (c) (the abort under the
group's G, ``result_merge.abort_for_stop``); while one of them is still open (G busy, the Git abort failed) nothing of
(c)~(e) happens — no attempt is invalidated, no token revoked, no worktree removed, no node reset — and the run stays
stopping (``stop_pending``, ``merge_session_abort_pending``) until a repeated Stop or the server start aborts it. An
attempt whose merge is in progress (``integrating``) is neither invalidated nor reset — it goes on to its end (done
stays done) and the run stays stopping until then; its end goes on with the Stop (``result_merge``).
in (c) a confirm gate held by a decision whose ``gate_publish`` job did nothing
outside (no effect evidence) and is not being run has its decision canceled and the job cancelled
(``no_effect_canceled``); the gate then goes back to pending like any open node and its attempt is closed. A gate whose
job is running gets its cancel request (the job cancels itself at its next phase boundary when it did nothing outside,
else it parks for recovery); a waiting job that already acted is parked (``recovery_required``) for a retry or a
resolve. Such a gate keeps its decision and its open state, and the run stays stopping until that job ended (its end
lets the Stop go on, ``gate_decisions.publish.after_terminal``).
The Stop goes on when that execution's own end arrives (``on_execution_finished``), on a repeated
Stop, after Git locks are released (``result_merge.on_lock_released``), and at server start (``recover``);
each of them retries the removal for the attempts already invalidated. A root-bound node (its root
document's state, no attempt, no token) is not a run's work and keeps its state. The next step / full command opens
the pending nodes with new attempts; nothing of the invalidated ones is reused (their tokens are revoked and are no
evidence for the result binder any more, ``run_store.token_ids``).
"""
from __future__ import annotations

import logging
import time
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.ai.invoke.repository import ai_invoke_runs
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.run.execution import store as ledger, workspace, fencing
from flowgate.flow.graph.run.result import merge as result_merge
from flowgate.shared import ai_run_ports

log = logging.getLogger(__name__)

STOPPING, STOPPED, IDLE = "stopping", "stopped", "idle"
CAUSE_STOP, CAUSE_PENDING = "user_stop", "stop_pending"
INVALIDATED_REASON = "user_stop"
PENDING_REASON = "process_exit_unconfirmed"
CLEANUP_PENDING_REASON = "worktree_cleanup_pending"
SESSION_PENDING_REASON = "merge_session_abort_pending"      # a graph_attempt_merge session is still open
# The existing kill path's own waits: the process tree kill (taskkill, 10 s) and the reap after it (5 s).
KILL_WAIT_SEC = 15
POLL_SEC = 0.2
RESET_STATUSES = ("open", "review")

_a = tables.graph_node_attempts.c
_e = tables.graph_attempt_runs.c
_map = tables.graph_run_token_map.c
_n = tables.graph_node_runs.c
_r = tables.graph_runs.c


def _equals(column, value):
    """As in SQL text, a missing value matches no row; ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


def _context(run: dict, actor: Optional[str]):
    from flowgate.flow.graph.engine.run import apply as run_apply
    return run_apply.load_context(run, (db_groups.get_by_id(run["group_id"]) or {}).get("project_id"), actor)


def _command_cards():
    from flowgate.card_commands import engine
    return engine


def stop_run(group: dict, run_id: str, reason: Optional[str], user_id: str, *,
             allow_idle: bool = False, recheck=None) -> dict:
    """``run_state_ports.stop``. A running, paused or idle run with gate reservations (or blocked_recovery) stops; a stopping one goes on with its stop (a repeated Stop);
    idle(blocked_recovery) with an unfinished Time Machine is 409 ``graph_time_machine_in_progress``;
    any other entry state is 409 ``run_not_running``. Stop never clears ``recovery_reset_required``. Answers the run as it is: idle (stopped), or still stopping with the
    executions and command runs whose end was not confirmed (``unconfirmed_exec_ids``,
    ``unconfirmed_command_run_ids``), the stopped attempts whose worktree is not
    removed yet (``cleanup_pending_attempt_ids``) or, the earlier implementation, the attempts whose merge session is not aborted yet
    (``merge_session_pending_attempt_ids``)."""
    flow_id = group["group_id"]
    launchers: list[str] = []
    commands: list[str] = []            # the queue requests this Stop asked to end

    def begin() -> None:
        from flowgate.flow.graph.engine.graph_service import require_writable
        require_writable(flow_id)
        if recheck is not None:
            recheck()
        run = run_store.run_by_id(run_id)
        if run is None or run["group_id"] != flow_id:
            raise GraphApiError(404, "run_not_found", {"run_id": run_id})
        if run["status"] == STOPPING:
            return
        from flowgate.delivery.gate.decisions import repository as gate_decisions
        # Park can display another card's wait. Stop admission follows reservations, never that display reason.
        recovery_idle = run["status"] == IDLE and (
            allow_idle or run.get("idle_reason") == "blocked_recovery" or bool(gate_decisions.reservations_of_run(run_id)))
        if recovery_idle:
            from flowgate.flow.graph.time_machine.operation import require_no_operation
            require_no_operation(flow_id)
        if run["status"] not in ("running", "paused") and not recovery_idle:
            raise GraphApiError(409, "run_not_running", {"run_id": run_id, "status": run["status"]})
        now = run_store.utc_now_ms()
        if run_store._affected(
                sa.update(tables.graph_runs)
                .where(_equals(_r.run_id, run_id), _r.status.in_(["running", "paused", "stopped", "idle"]))
                .values(status="stopping", stopped_at=now, updated_at=now)) != 1:
            raise AssertionError("stop missed its run")
        ai_run_ports.chat_cards_changed(flow_id=flow_id, stopped=True)
        launchers.extend(r["ai_run_id"] for r in run_store._all(
            sa.select(_e.ai_run_id)
            .where(_e.run_id == run_id, _e.status == "requested", _e.ai_run_id.is_not(None))))
        stamp = ledger.now()
        run_store._affected(
            sa.update(tables.graph_attempt_runs).where(_e.run_id == run_id, _e.status == "requested")
            .values(status="cancelled", ended_at=stamp))
        run_store._affected(
            sa.update(tables.graph_attempt_runs)
            .where(_e.run_id == run_id, _e.status == "running", _e.cancel_requested_at.is_(None))
            .values(cancel_requested_at=stamp, lease_touch_seq=_e.lease_touch_seq + 1))
        commands.extend(_command_cards().ask_cancel(run_id))
        from flowgate.flow.graph.engine.run import apply as run_apply
        run_apply.emit_run_status(_context(run, user_id), run["status"], STOPPING, CAUSE_STOP, reason)

    with fencing.exclusive(flow_id):
        with_flow_guard(flow_id, begin)
    _cancel_commands(run_id, commands)
    _kill(run_id, launchers)
    deadline = time.monotonic() + KILL_WAIT_SEC
    while (unconfirmed(run_id) or _command_cards().running_of_graph_run(run_id)) and time.monotonic() < deadline:
        time.sleep(POLL_SEC)
        _cancel_commands(run_id)
    pending, cleanup_pending = advance(flow_id, run_id, actor=user_id, record_pending=True)
    from flowgate.flow.graph.engine.run.service import run_payload
    return {"run": run_payload(run_id, with_nodes=False), "unconfirmed_exec_ids": pending,
            "unconfirmed_command_run_ids": _command_cards().running_of_graph_run(run_id),
            "cleanup_pending_attempt_ids": cleanup_pending,
            "merge_session_pending_attempt_ids": result_merge.session_pending(run_id)}


def _kill(run_id: str, launchers=()) -> None:
    """(b) the existing process tree kill of every running execution, and of a launcher still waiting to start."""
    from flowgate.ai.invoke import service as ai_invoke_service
    running = [r["ai_run_id"] for r in run_store._all(
        sa.select(_e.ai_run_id).where(_e.run_id == run_id, _e.status == "running", _e.ai_run_id.is_not(None)))]
    for ai_run_id in dict.fromkeys([*running, *launchers]):
        try:
            ai_invoke_service.cancel_run(ai_run_id)
        except Exception as exc:  # noqa: BLE001 — an AI run this process no longer has (404) is no failure
            try:
                gone = exc.status_code == 404
            except AttributeError:
                gone = False
            if not gone:
                log.warning("Graph stop could not cancel AI run %s", ai_run_id, exc_info=True)


def _cancel_commands(run_id: str, asked=()) -> None:
    """(b) the commands this run started; one that could not be cancelled is still waited for."""
    try:
        _command_cards().cancel_graph_run(run_id, asked)
    except Exception:  # noqa: BLE001
        log.warning("Graph stop could not cancel the commands of run %s", run_id, exc_info=True)


def _process_ended(row: dict) -> bool:
    """The execution's AI process is confirmed ended: its run finished, or its own Graph end (after the provider
    stopped) was taken; with no live run in this process, its durable end record (the earlier implementation recovery's rule)."""
    from flowgate.ai.invoke import service as ai_invoke_service
    ai_run_id = row.get("ai_run_id")
    if not ai_run_id:
        return False
    live = ai_invoke_service.get_run_record(ai_run_id)
    if live is None:
        if ai_invoke_runs.get(ai_run_id) is None:
            return False
        # a restart-held run whose remote Job is not
        # settled (or whose held recovery has not resumed) has not ended.
        from flowgate.ai.invoke.engine.providers import remote_supervisor
        return not remote_supervisor.remote_alive(ai_run_id)
    if live.get("status") == "finished":
        return True
    return live.get("graph_exec_id") == row["exec_id"] and bool(live.get("graph_execution_finished"))


def unconfirmed(run_id: str) -> list[str]:
    """The running executions of the run whose process end is not confirmed yet."""
    rows = run_store._all(
        sa.select(_e.exec_id, _e.ai_run_id).where(_e.run_id == run_id, _e.status == "running")
        .order_by(_e.created_at, _e.exec_id))
    return [r["exec_id"] for r in rows if not _process_ended(r)]


def _revoke(token_ids, reason: str = INVALIDATED_REASON) -> None:
    from flowgate.ai.invoke import service as ai_invoke_service
    for token_id in token_ids:
        ai_invoke_service._reclaim_orphan_lease_token({"token_id": token_id}, reason)


def invalidate_attempt(attempt_id: str, reason: str) -> bool:
    """Inside the Flow guard and exclusive fence: invalidate and reclaim its tokens (0083 WP-2)."""
    changed = run_store._affected(
        sa.update(tables.graph_node_attempts)
        .where(_equals(_a.attempt_id, attempt_id), _a.status == "active")
        .values(status="invalidated", active_node_key=None, invalidated_reason=reason, ended_at=ledger.now()))
    if changed:
        _revoke((r["token_id"] for r in run_store._all(
            sa.select(_map.token_id).where(_equals(_map.attempt_id, attempt_id)))), reason)
    return bool(changed)


def reset_node(ctx, row: dict, cause: str, note: Optional[dict] = None) -> bool:
    """Shared Stop / recovery reset. Callers decide which nodes may be reset; done/root nodes stay intact."""
    if row["status"] == "done" or int(row.get("root_bound") or 0):
        return False
    from flowgate.flow.graph.engine.run import apply as run_apply
    run_id = row["run_id"]
    moved = run_store._affected(
        sa.update(tables.graph_node_runs)
        .where(_n.run_id == run_id, _n.node_key == row["node_key"], _n.status == row["status"])
        .values(status="pending", result_doc_id=None, opened_at=None, finished_at=None, dispatch_token_issued=None,
                dispatch_issued_to=None, dispatch_mention_id=None, dispatch_error_code=None, stage=None,
                instruction_doc_id=None, result_event_floor=None, updated_at=run_store.utc_now_ms()))
    if moved:
        # A node opened before migration 151 has tokens of no attempt: they are revoked with it.
        _revoke((r["token_id"] for r in run_store._all(
            sa.select(_map.token_id)
            .where(_map.run_id == run_id, _map.node_key == row["node_key"], _map.attempt_id.is_(None)))), cause)
        history = {"previous_result_doc_id": row.get("result_doc_id"),
                   "previous_instruction_doc_id": row.get("instruction_doc_id")}
        note = {**(note or {}), "payload": {**history, **((note or {}).get("payload") or {})}}
        run_apply.emit_node_state(ctx, row["node_key"], row["status"], "pending", cause, None, note=note)
    return bool(moved)


def _settle_executions(run: dict, actor: Optional[str]) -> list[str]:
    """(c) and the node half of (d), inside the guard; the run stays stopping. Returns the run's invalidated
    attempts (their worktrees go next)."""
    from flowgate.flow.graph.engine.run import apply as run_apply
    run_id, stamp = run["run_id"], ledger.now()
    run_store._affected(
        sa.update(tables.graph_attempt_runs)
        .where(_e.run_id == run_id, _e.status.in_(["requested", "running"]))
        .values(status="cancelled", ended_at=stamp))
    # a merge in progress goes on to its end (``result_merge``); its attempt and node are left to it, and the
    # Stop's idle (stopped) waits for it (``finish_stop``: an active attempt).
    merging = {r["node_key"] for r in result_merge.integrating(run_id)}
    # a gate whose accepted job may have acted keeps its attempt and its open state (resolved, not reset).
    gates_held, gate_notes = _settle_gate_decisions(run_id)
    not_kept = [_a.node_key.not_in(sorted(gates_held))] if gates_held else []
    active = [r["attempt_id"] for r in run_store._all(
        sa.select(_a.attempt_id)
        .where(_a.run_id == run_id, _a.status == "active",
               sa.func.coalesce(_a.integration_status, "none") != "integrating", *not_kept))]
    for attempt_id in active:
        invalidate_attempt(attempt_id, INVALIDATED_REASON)
    ctx = _context(run, actor)
    for row in run_store.node_runs(run_id):
        if row["status"] not in RESET_STATUSES or int(row.get("root_bound") or 0) or row["node_key"] in merging:
            continue
        if row["node_key"] in gates_held:
            continue                            # its job may have acted; it is resolved, not reset
        reset_node(ctx, row, CAUSE_STOP, note=gate_notes.get(row["node_key"]))
    return stopped_attempts(run_id)


def _settle_gate_decisions(run_id: str) -> tuple[set, dict]:
    """(Stop), inside (c)'s guard: the run's gates held by a decision (accepted, failed,
    recovery_required). One with no effect outside and no writer is canceled (decision ``canceled``, job ``cancelled`` /
    ``no_effect_canceled``): the gate then goes back to pending and its attempt ends with the other open nodes. The others
    stay held; only LIVE jobs keep the run stopping. A running job is asked to cancel (it cancels itself at its next phase boundary
    when it did nothing outside, else it parks for recovery), a waiting job that already acted is parked for a person's
    retry / resolve (``recovery_required``), a conflict handed to the merge review waits for that review. Returns (the
    gates still held, ``{node key: event note}`` linking the stop event of each canceled gate to its decision).
    the effects (``publish.effects_now``) count the push phase's ``remote_sync`` row, and the open review is
    the decision's active conflict (``recovery._conflict_open`` -> ``publish._conflict_merge_id``: a remote sync's
    review first, else the merge's)."""
    from flowgate.delivery.gate.decisions import (
        history,
        recovery as gate_recovery,
        repository as gate_decisions,
    )
    from flowgate.delivery.gate.decisions.publish import job as publish
    from flowgate.infra.db import operation_job as db_jobs
    from flowgate.delivery.gate.jobs import store as job_store
    held, notes = set(), {}
    for node_key, decision in gate_decisions.reservations_of_run(run_id).items():
        job_id = decision.get("job_id")
        job = job_store.get_job(job_id) if job_id else None
        # the phases' evidence checked against the decision's own refs (an archive cut off after its ref
        # is an unknown effect, never none) - a local ref read, no lock and no network.
        effects = publish.effects_now(decision)
        writer = job_store.gate_writer_active(job)
        cancelable = decision["status"] in gate_recovery.CANCELABLE and not gate_recovery._conflict_open(decision)
        if effects == gate_decisions.EFFECTS_NONE and not writer and cancelable:
            if job is None or job_store.close_gate_publish(job_id, "cancelled", job_store.GATE_CANCEL_NO_EFFECT,
                                                          result={"decision_id": decision["decision_id"],
                                                                  "canceled_by": "stop"}):
                if not gate_decisions.move(decision["decision_id"], decision["decision_version"],
                                           gate_decisions.CANCELED):
                    raise AssertionError("gate decision moved under the stop's guard")
                notes[node_key] = {"payload": history.decision_link(decision["decision_id"])}
                continue
        if job is not None:
            if writer:
                db_jobs.mark_cancel_requested(job_id, ledger.now())
            elif effects != gate_decisions.EFFECTS_NONE and job["status"] in ("pending", "blocked", "retry_wait") \
                    and job_store.park_gate_publish(job_id, "stop_requested"):
                if decision["status"] != gate_decisions.RECOVERY_REQUIRED and not gate_decisions.move(
                        decision["decision_id"], decision["decision_version"], gate_decisions.RECOVERY_REQUIRED,
                        last_error_code="stop_requested"):
                    raise AssertionError("gate decision moved under the stop's guard")
        held.add(node_key)
    return held, notes


def stopped_attempts(run_id: str) -> list[str]:
    """The run's attempts a Stop invalidated: their worktrees must be gone before the run is idle (stopped)."""
    return [r["attempt_id"] for r in run_store._all(
        sa.select(_a.attempt_id)
        .where(_a.run_id == run_id, _a.status == "invalidated", _a.invalidated_reason == INVALIDATED_REASON)
        .order_by(_a.created_at, _a.attempt_id))]


@result_merge.defer_lock_retries()
def advance(flow_id: str, run_id: str, *, actor: Optional[str] = None,
            record_pending: bool = False) -> tuple[list[str], list[str]]:
    """(c)~(e) for a stopping run once every process is confirmed ended. Returns (the executions whose end is still
    unconfirmed, the stopped attempts whose worktree is not removed yet); with either non-empty the run stays
    stopping and locked (``record_pending`` records why). Idempotent: every step re-reads the run inside its guard,
    a run that is no longer stopping is left alone, and a repeated call retries the removal of the worktrees of the
    attempts already invalidated."""
    from flowgate.flow.graph.engine.run import apply as run_apply
    held: dict = {}
    run = run_store.run_by_id(run_id)
    if run is not None and run["status"] == STOPPING:
        # (D2): an integrating attempt no integration holds any more (its end raised) is recovered first —
        # done stays done, a merge not made yet goes pending and is invalidated below — else the Stop waits for it
        # forever (``finish_stop``: an active attempt). Never while a drain of the Flow runs (it hands over to the Stop).
        result_merge.reclaim_integrating(flow_id)
        # the run's merge sessions, before its attempts; one still open holds the whole of (c)~(e).
        left = result_merge.abort_for_stop(flow_id, run_id)
        if left:
            log.warning("Graph stop waits for merge session aborts run=%s attempts=%s", run_id, left)
            if record_pending:
                def note_sessions() -> None:
                    run = run_store.run_by_id(run_id)
                    if run is not None and run["status"] == STOPPING:
                        run_apply.emit_run_status(_context(run, actor), STOPPING, STOPPING, CAUSE_PENDING,
                                                  SESSION_PENDING_REASON)
                with_flow_guard(flow_id, note_sessions)
            return list(unconfirmed(run_id)), []

    def settle_executions() -> None:
        run = run_store.run_by_id(run_id)
        if run is None or run["status"] != STOPPING:
            return
        if result_merge.session_pending(run_id):
            held["sessions"] = True             # a merge session opened or kept since: nothing settles yet
            return
        pending, commands = unconfirmed(run_id), _command_cards().running_of_graph_run(run_id)
        if pending or commands:
            held["pending"], held["commands"] = pending, commands
            if record_pending:
                run_apply.emit_run_status(_context(run, actor), STOPPING, STOPPING, CAUSE_PENDING, PENDING_REASON)
            return
        held["attempts"] = _settle_executions(run, actor)

    with_flow_guard(flow_id, settle_executions)
    if held.get("sessions"):
        log.warning("Graph stop waits for merge session aborts run=%s", run_id)
        return list(unconfirmed(run_id)), []
    if "attempts" not in held:
        if held.get("pending") or held.get("commands"):
            log.warning("Graph stop waits for unconfirmed process ends run=%s executions=%s commands=%s", run_id,
                        held["pending"], held["commands"])
        return list(held.get("pending") or []), []
    deferred = [a for a in held["attempts"] if not workspace.cleanup_for_stop(a)]
    if deferred:
        # (d) is not complete: the run stays stopping (fenced, locked) and says why; the removal is retried by the
        # next advance (the execution's end, a repeated Stop, the start-up recovery).
        log.warning("Graph stop waits for attempt worktree removal run=%s attempts=%s", run_id, deferred)
        if record_pending:
            def note() -> None:
                run = run_store.run_by_id(run_id)
                if run is not None and run["status"] == STOPPING:
                    run_apply.emit_run_status(_context(run, actor), STOPPING, STOPPING, CAUSE_PENDING,
                                              CLEANUP_PENDING_REASON)
            with_flow_guard(flow_id, note)
        return [], deferred

    def finish_stop() -> None:
        run = run_store.run_by_id(run_id)
        if run is None or run["status"] != STOPPING:
            return
        from flowgate.delivery.gate.decisions.intake.run_hold import gate_activity, LIVE
        activity = gate_activity(run_id)
        if LIVE in activity.values() or ledger.working(run_id) or result_merge.session_pending(run_id):
            return
        # Parked gates retain their active attempt/decision for recovery, but do not keep Stop in flight.
        active_attempts = run_store._all(
            sa.select(_a.node_key).where(_a.run_id == run_id, _a.status == "active"))
        if any(a["node_key"] not in activity for a in active_attempts):
            return
        now = run_store.utc_now_ms()
        if run_store._affected(
                sa.update(tables.graph_runs).where(_equals(_r.run_id, run_id), _r.status == "stopping")
                .values(status="idle", idle_reason=STOPPED, finished_at=now, updated_at=now)) != 1:
            raise AssertionError("stop missed its run")
        ai_run_ports.chat_cards_changed(flow_id=flow_id)
        ctx = _context(run, actor)
        ctx.run["idle_reason"] = STOPPED
        run_apply.emit_run_status(ctx, STOPPING, IDLE, CAUSE_STOP, None)

    with_flow_guard(flow_id, finish_stop)
    return [], []


def on_execution_finished(flow_id: str, run_id: str) -> None:
    """An execution's own end arrived (its provider stopped), or a command run's: a Stop waiting for it goes on. Never
    raises."""
    try:
        run = run_store.run_by_id(run_id)
        if run is not None and run["status"] == STOPPING:
            advance(flow_id, run_id)
    except Exception:  # noqa: BLE001
        log.exception("Graph stop could not go on after an execution ended run=%s", run_id)


def recover() -> None:
    """Server start, before the execution recovery: every stopping run goes on with its stop."""
    if not run_store.available():
        return
    for row in run_store._all(sa.select(_r.run_id, _r.group_id).where(_r.status == "stopping")):
        try:
            advance(row["group_id"], row["run_id"], record_pending=True)
        except Exception:  # noqa: BLE001
            log.exception("Graph stop recovery failed for %s", row["run_id"])
