"""Entry points of the review stages of an assigned attempt that ``assigned`` itself never calls: the run end of a
review loop (``after_loop_end``), the person's command review (``command_review``), the re-request of a review
(``rerequest_review_locked``) and a test card's review execution that ended after every case was judged
(``cases_judged_by``, ``approve_judged``).

This module imports ``assigned``; ``assigned`` exports these names again on first use (its module ``__getattr__``),
so the two modules never import each other at import time.
"""
from __future__ import annotations

from flowgate.flow.card.settings import repository
from flowgate.flow.card.settings.review import judged as review_judged
from flowgate.flow.card.settings.review.assigned import (
    _log, _record_unreadable, consume_loop_verdict, drive_review_assignment, ensure_intent_locked)
from flowgate.flow.card.settings.review.assigned_base import (
    _assigned_in_command, _context, _doc, _passed_completion_due, _repair_passed_completion, _run_jobs, AUTO,
    COMMAND_REVIEW, HELD, hold_of, REREQUEST_SAVEPOINT, rerequest_due, review_target, STOPPED, store)
from flowgate.flow.card.settings.runtime import flow_access, run_reads, run_steps
from flowgate.flow.card.settings.stages import assignment as sa


def _drive_command_assignment(flow_id: str, assignment: dict) -> None:
    jobs: list = []
    drive_review_assignment(flow_id, assignment, HELD, jobs)
    _run_jobs(jobs)


def _assignment_of(exec_id: str):
    """(the assignment the execution ``exec_id`` was requested for, its loop), or None: another stage's, one already
    decided or one a newer request replaced."""
    ref = run_steps.assignment_of_exec(exec_id)
    if ref is None or ref[1] != sa.RESULT_REVIEW:
        return None
    a, latest = store.read(*ref), sa.current_review_assignment(ref[0], ref[1])
    if a is None or a.get("verdict") or latest is None or int(latest["seq"]) != int(a["seq"]):
        return None
    loop = run_steps.loop_of_assignment(*ref)
    return (a, loop) if loop else None


def cases_judged_by(flow_id: str, exec_id: str, *, stopped: bool = False) -> bool:
    """The review execution ``exec_id`` of a test card ended without a verdict and every case is judged
    (``review_judged.judged_round``): no review AI is called again, the server approves the card at the loop's end.
    ``stopped``: the loop is closed already (a restart). An open question of the loop is answered first."""
    from flowgate.flow.card.settings.wait import question as question_wait  # noqa: PLC0415

    found = _assignment_of(exec_id)
    if found is None or (stopped and found[1].get("current_stage") != STOPPED):
        return False
    a, loop = found
    doc = _doc(review_target(a, run_reads.node_run(a["run_id"], a["node_key"])))
    if not doc or question_wait.open_questions(flow_id, loop["run_id"]) != []:
        return False
    return review_judged.judged_round(a, loop, doc) is not None


def approve_judged(flow_id: str, exec_id: str) -> None:
    """The closed loop of ``exec_id`` consumed without its run end (the server restarted meanwhile)."""
    found = _assignment_of(exec_id)
    if found is not None:
        _drive_command_assignment(flow_id, found[0])


def rerequest_review_locked(ctx, row: dict) -> bool:
    """Inside the command's Flow guard: resolve a fresh review and request it once.

    Settings version, assignment event and ledger intent commit together. Previous rows stay
    immutable. Post-commit jobs start/drive the new actor. A stopped loop awaiting reconciliation
    records a recovery target, so the later continuation retains the step boundary.
    Per-card savepoint rollback leaves no partial assignment or request.
    """
    flow_id = ctx.flow_id
    run_steps.require_guard(flow_id)
    after: list = []

    def body() -> bool:
        repair = _passed_completion_due(ctx, row)
        if repair is not None:
            from flowgate.flow.graph.engine.run import apply as run_apply
            run_apply.emit_node_state(ctx, row["node_key"], row["status"], row["status"],
                                      "completion_recovery_requested", review_target(repair, row))
            after.append(lambda: _repair_passed_completion(flow_id, repair))
            return True
        found = rerequest_due(flow_id, ctx.run, row, None)
        if found is None:
            return False
        node, cur, doc = found
        if cur["stage_state"] == sa.ACTIVE:
            # A durable stopped loop whose callback was lost is this command's work too.
            # The pre-existing reconciliation job consumes it before command_review runs.
            from flowgate.flow.graph.engine.run import apply as run_apply
            run_apply.emit_node_state(ctx, row["node_key"], row["status"], row["status"],
                                      "review_recovery_requested", doc["doc_id"])
            return True
        nxt, inserted = sa.restart_review_stage(flow_id, cur, sa.mark(doc), ctx=ctx)
        if not inserted:
            return False                            # another writer opened that seq first: it requests, not we
        nxt = ensure_intent_locked(flow_id, ctx.run, node, nxt, doc, AUTO, after, ctx=ctx)
        # A newly resolved no-review/person role must be driven as well as an AI loop.
        after.append(lambda: _drive_command_assignment(flow_id, nxt))
        return True

    numbered = ctx.run.get("last_event_seq")
    try:
        opened = bool(run_steps.isolated(body, REREQUEST_SAVEPOINT))
    except Exception:  # noqa: BLE001 — this card is left as it was; the command goes on
        ctx.run["last_event_seq"] = numbered        # an event rolled back with the savepoint numbers nothing
        _log.warning("command re-request of the review failed flow=%s node=%s", flow_id, row.get("node_key"),
                     exc_info=True)
        return False
    if opened and after:
        ctx.jobs.append(lambda: _run_jobs(after))
    return opened


def command_review(flow_id: str, run_id: str) -> None:
    """After an explicit command's reconciliation, recover a review whose callback was lost.

    The same eligibility as the guarded selection is checked under the node hold and Flow guard.
    A durable assignment event after this command's start proves that selection/reconciliation
    already requested the card; it cannot be requested twice by this continuation. Step scope,
    Hold, active work, pause/stop and Time Machine guards remain in force. Reads never call here.
    """
    try:
        if not repository.available() or not run_reads.graph_owned(flow_id):
            return
        run_row = run_reads.active_run(flow_id)
        if run_row is None or run_row["run_id"] != run_id or not run_reads.person_stage_open(flow_id, run_row):
            return                              # not the Flow's active run, stopped, stopping, a Time Machine operation
        rows = run_reads.node_runs(run_id)
    except Exception:  # noqa: BLE001 — the command stands; nothing is asked
        _log.warning("command re-review not read flow=%s run=%s", flow_id, run_id, exc_info=True)
        return
    for row in rows:
        if row["status"] not in ("open", "review"):
            continue
        try:
            _command_review_row(flow_id, run_row, row)
        except Exception:  # noqa: BLE001 — nothing asked for this node; the next command judges it again
            _log.warning("command re-review failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)


def _command_review_row(flow_id: str, run_row: dict, row: dict) -> None:
    run_id, key = run_row["run_id"], row["node_key"]
    if rerequest_due(flow_id, run_row, row, None, idle_ok=True) is None:
        return
    attempt_id = run_reads.active_attempt_id(run_id, key)
    run_ctx, node = _context(flow_id, run_id, key)
    if run_ctx is None or node is None:
        return
    jobs: list = []
    after: list = []
    with hold_of(HELD, flow_id, run_id, key, attempt_id, COMMAND_REVIEW) as owned:
        if not owned:
            return

        def body():
            if run_reads.active_attempt_id(run_id, key) != attempt_id:
                return None                     # the node was opened again
            if _assigned_in_command(run_id, key):
                return None                     # its guarded selection or reconciliation already asked once
            current_run = run_steps.run_by_id(run_id)
            current_row = run_reads.node_run(run_id, key)
            found = rerequest_due(flow_id, current_run, current_row, attempt_id, idle_ok=True) if current_run and current_row else None
            if found is None:
                return None                     # another command took it first, or the card moved on
            _node, cur, doc = found
            if cur["stage_state"] == sa.ACTIVE:
                return None                     # its stopped verdict has not been consumed yet
            if current_run.get("run_mode") == "step" and key not in (current_run.get("step_node_keys") or ()):
                return None                     # held integration / a selection that did not take this card
            scope = current_run.get("command_subflow")
            if scope is not None and node.get("subflow_key") != scope:
                return None                     # the command is for the cards of one subflow only
            nxt, inserted = sa.restart_review_stage(flow_id, cur, sa.mark(doc))
            if not inserted:
                return None
            if not isinstance(nxt, dict):
                return None
            return ensure_intent_locked(flow_id, current_run, node, nxt, doc, HELD, after)

        nxt = flow_access.with_flow_guard(flow_id, body)
        _run_jobs(after)
    if isinstance(nxt, dict):
        drive_review_assignment(flow_id, nxt, HELD, jobs)
    _run_jobs(jobs)


def after_loop_end(flow_id: str, run: dict, ref: tuple, answered: bool) -> None:
    """``_after_review`` of an assigned loop: its assignment (found by the ledger reference) consumes the verdict."""
    attempt_id, stage, seq = ref
    jobs: list = []
    mode = HELD if answered else AUTO
    try:
        a = store.read(attempt_id, stage, seq)
        latest = sa.current_review_assignment(attempt_id, stage)
        if a is None or latest is None or int(latest["seq"]) != int(seq):
            return                              # an old loop-end cannot advance the command's new assignment
        # the loop the run-end contact names (its ledger reference gave ``ref``): its verdict, even before the ledger
        # records the loop's AI run; any other state is what ``drive_review_assignment`` finishes
        ended = run_reads.review_loop_row(run["run_id"]) if run.get("run_id") else None
        if a["actor"] == sa.AI and a.get("intent_kind") and ended and ended.get("current_stage") == STOPPED:
            consume_loop_verdict(flow_id, a, {**ended, "run_id": run["run_id"]}, mode, jobs)
        else:
            drive_review_assignment(flow_id, a, mode, jobs)
    except sa.AssignmentUnreadable:
        # T §4.6: the loop's verdict is neither consumed nor approved; its B-1 once for the reviewed submission
        _log.warning("review loop end not taken flow=%s attempt=%s: assignment unreadable", flow_id, attempt_id,
                     exc_info=True)
        jobs.clear()
        node = run_reads.attempt_node(attempt_id)
        row = run_reads.node_run(*node) if node else None
        if row is not None:
            doc_id = row.get("result_doc_id") if stage == sa.RESULT_REVIEW else row.get("instruction_doc_id")
            _record_unreadable(flow_id, row["run_id"], row["node_key"], attempt_id, doc_id, stage)
        return
    _run_jobs(jobs)
