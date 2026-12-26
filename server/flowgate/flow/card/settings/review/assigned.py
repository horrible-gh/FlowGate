"""The review stages of an assigned attempt.

- ``open_review_stage_locked`` / ``ensure_intent_locked``: inside one Flow guard a submission's review
  assignment and its execution intent — the review loop's ledger request (``execution.request_loop_locked``, refused
  under a savepoint: the assignment stays ``failed(review_not_started)``), or the automatic approval — commit together.
  An AI assignment left without its intent gets the one request it misses (the ledger's request of the same
  assignment first).
- ``drive_review_assignment`` / ``consume_loop_verdict``: what is left of an assignment, done once — a loop's
  verdict recorded on the assignment before its approval / rejection / B-1, the next step after an approval (the
  result stage after an instruction), a newer submission taken over. The run end, the next save and the
  reconciliation share them.
- ``after_result_work`` / ``after_loop_end`` / ``reconcile_row``: the run-end and run-read branches of an
  assigned attempt; a pre-feature attempt never reaches them (``review_stage`` keeps its own functions).
- ``command_review``: the person's explicit step / full command asks again for the
  result review of an AI card whose review count was spent on a revision its loop reworked and no review answered —
  only that command (``card_settings_ports.command_review``), never a run read nor the reconciliation.

``mode`` is the hold the step is judged in: ``AUTO`` — at an AI run's end (``attempt_hold``, an idle run
refused); ``HELD`` — a person's step, an answered question, an opening's follow-up or a reconciliation
(``person_hold``: an idle run taken, its request made as an explicit one).
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.flow.card.settings import fields, repository
from flowgate.flow.card.settings.review import broken as review_broken
from flowgate.flow.card.settings.review import exhaustion as review_exhaustion
from flowgate.flow.card.settings.review import judged as review_judged
from flowgate.flow.card.settings.review.assigned_base import (  # noqa: F401 -- re-exported
    _ai_author, _assigned_in_command, _attempt_executing, _auto_approval_matches, _b1_stage,
    _chain_limited_after_pass, _claim, _context, _cycle_waits, _doc, _passed_completion_due,
    _reconcile_lost_instruction_end, _record_chain_limit_locked, _repair_passed_completion, _retryable, _run_jobs,
    _same_round, _setting_unreadable, _stage_holds, _start_errors, after_approved, approval_waits_for, approve_for,
    APPROVED, ASSIGNMENT_UNREADABLE, AUTHOR_REVISION, AUTO, b1_stage_of, CHAIN_LIMIT, CHAIN_LIMITED,
    chained_by_server, chained_rounds, command_cycle, COMMAND_REVIEW, EXHAUSTED, EXHAUSTED_REASON, EXHAUSTED_VERDICT,
    HELD, hold_of, instruction_failed, INSTRUCTION_NOT_APPROVED, MOVED, PASSED_STOP, rerequest_due,
    REREQUEST_SAVEPOINT, REVIEW_CHAIN_LIMIT, review_loop_active, review_loop_request, REVIEW_RETRY,
    review_start_tries, review_target, REVISED, STAGE_MOVED, STAGE_NOT_PERSON, STOPPED, store, TAKE_OVER_LATER,
    taken_review_pending)
from flowgate.flow.card.settings.runtime import flow_access, run_reads, run_steps, auto_approval, question_reads
from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.workspace.document.repository import document_review_rounds as review_rounds

_log = logging.getLogger(__name__)
# Moved to ``assigned_entries``, which imports this module: exported again on first use, never at import time.
_ENTRIES = frozenset({"_command_review_row", "_drive_command_assignment", "after_loop_end", "command_review",
                      "rerequest_review_locked"})


def __getattr__(name: str):
    if name in _ENTRIES:
        from flowgate.flow.card.settings.review import assigned_entries  # noqa: PLC0415 -- it imports this module
        return getattr(assigned_entries, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def approval_wait_reasons_for(run_id: str, key: str, attempt_id: Optional[str], submission: Optional[dict],
                              stage: str) -> list[str]:
    """(T-2): the B-1 reasons recorded for this submission (its mark) and stage, oldest first —
    of the current recovery cycle (``command_cycle``, the earlier change the earlier implementation rework)."""
    if not submission:
        return []
    return [str(row["reason"]) for row in _cycle_waits(run_id, key, attempt_id, stage)
            if row.get("submission_mark") == submission and row.get("stage", "result") == stage and row.get("reason")]


def record_once(flow_id: str, run_id: str, key: str, attempt_id: Optional[str], doc_id: Optional[str],
                reason: str, submission: Optional[dict], stage: str = "result") -> None:
    """B-1 with its submission mark, once per submission and reason."""
    if not doc_id or not submission or approval_waits_for(run_id, key, attempt_id, submission, stage, reason):
        return
    auto_approval.record_submission_wait(flow_id, key, doc_id, reason, submission, attempt_id=attempt_id, stage=stage)


def open_review_stage_locked(flow_id: str, run_row: dict, node: dict, attempt_id: str, stage: str, doc: dict,
                             author: str, author_provider_id: Optional[str], mode: str, after: list, ctx=None):
    """Inside the Flow guard. The submission's review assignment (an existing one for the same submission) with its
    intent, ``TAKE_OVER_LATER`` (an earlier submission's loop works), ``CHAIN_LIMITED`` or ``LEGACY``.

    An assignment the server chains by itself (``chained_by_server``, judged here on ``doc``) is counted, and
    refused at ``CHAIN_LIMIT`` with ``REVIEW_CHAIN_LIMIT`` recorded once in this guard."""
    cur = sa.current_review_assignment(attempt_id, stage)
    if cur is not None and not sa.needs_new_submission(cur, doc):
        return cur
    if cur is not None and review_loop_active(cur):
        return TAKE_OVER_LATER
    run_id, key = run_row["run_id"], node["node_key"]
    chained = chained_by_server(cur, doc)
    if chained and chained_rounds(run_id, key, attempt_id, stage) >= CHAIN_LIMIT:
        _record_chain_limit_locked(flow_id, run_id, key, attempt_id, stage, doc, ctx)
        return CHAIN_LIMITED
    seq = (int(cur["seq"]) if cur is not None else 0) + 1
    a = sa.start_stage(flow_id, run_row, node, attempt_id, stage, seq, author=author, basis=sa.mark(doc),
                       author_provider_id=author_provider_id, ctx=ctx, chained=chained)
    if a == sa.LEGACY:
        return sa.LEGACY
    return ensure_intent_locked(flow_id, run_row, node, a, doc, mode, after, ctx=ctx)


def ensure_intent_locked(flow_id: str, run_row: dict, node: dict, a: dict, doc: Optional[dict], mode: str,
                         after: list, ctx=None, rework_first: bool = False) -> dict:
    """Inside the Flow guard: the assignment's execution intent, recorded once (idempotent, E-43).

    ``rework_first``: the loop starts with its rework AI although no review rejected the document (a test card that
    stopped on its broken cases); a loop with no rework AI starts as before.

    ``ctx``: the caller's guarded step context, when it has one. A refused start's
    ``stage_failed`` event is numbered from the stored run row; without ``ctx`` the caller's in-memory
    ``last_event_seq`` stays behind it and its next event (``run_apply.emit_run_status``) reuses the same
    ``event_seq`` (``UNIQUE(run_id, event_seq)``). Callers that number events from ``ctx`` must pass it."""
    from flowgate.flow.graph.run.execution import service as execution  # noqa: PLC0415 — the Graph run's ledger (v0.2)

    run_steps.require_guard(flow_id)
    a = store.read(a["attempt_id"], a["stage"], a["seq"]) or a
    if a.get("intent_kind") or a["stage_state"] in (sa.DONE, sa.FAILED):
        return a
    if a["actor"] == sa.NO_REVIEW:
        store.set_intent(a["attempt_id"], a["stage"], a["seq"], store.INTENT_APPROVAL)
        return store.read(a["attempt_id"], a["stage"], a["seq"]) or a
    if a["actor"] != sa.AI:
        return a
    existing = store.ledger_exec_for(a["attempt_id"], a["stage"], a["seq"])
    if existing:
        store.set_intent(a["attempt_id"], a["stage"], a["seq"], store.INTENT_EXECUTION, existing)
        return store.read(a["attempt_id"], a["stage"], a["seq"]) or a
    doc = doc or _doc(a.get("basis_doc_id"))
    loop = review_loop_request(flow_id, a)
    if rework_first and loop.get("rework_provider_id"):
        loop = {**loop, fields.REWORK_FIRST_KEY: True}
    criteria = loop["review_criteria"]
    purpose = sa.RESULT_REVIEW_ROUND if a["stage"] == sa.RESULT_REVIEW else sa.INSTRUCTION_REVIEW_ROUND
    # the loop runs for the run's issuer, as every card review loop does (0083 WP-4: never the author — a person
    # assignee may lack the review's reject permission); the approval's actor stays the token recipient (L-2 §2.7.4)
    issuer = run_reads.run_issuer(run_row) or sa.issued_to_of(node, run_row)
    project_id = run_reads.project_of(flow_id)
    started: list = []          # the starts an idle run's settlement queued with the request

    def request():
        # the card's stage decides its next step. A submission with no review status (the v0.1
        # submit step never ran on it) is put in review by the system first, in this same savepoint -- and an AI's
        # submission whose finished review answered ``issues`` with no rejection is rejected by it, so the loop starts
        # with that rework. The v0.1 refusal (``document_not_submitted``) no longer stops a card on every try.
        auto_approval.submit_for_card_review(doc["doc_id"], issuer,
                                      answer_issues=a.get("author") == sa.AI and bool(loop.get("rework_provider_id")))
        current = _doc(doc["doc_id"]) or doc
        return execution.request_loop_locked(
            project_id, flow_id, current["doc_id"], issuer, loop,
            fields.review_basis_note(criteria, auto_approval.last_rejection(current["doc_id"])), a["node_key"],
            assignment_ref=sa.ref_of(a), origin=sa.origin(a, purpose, flow_id, doc=current, round_no=1),
            statuses="idle_excepted" if mode == HELD else "writable", attempt_id=a["attempt_id"], jobs=started)

    try:
        exec_id = run_steps.isolated(request, "fg_review_request")
    except Exception as exc:  # noqa: BLE001 — E-42: the request is rolled back, the assignment stays failed
        _log.info("card review not started flow=%s node=%s: %s", flow_id, a["node_key"], exc)
        from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch  # noqa: PLC0415
        info = node_dispatch._start_failure_info(exc)          # why, kept on its stage_failed
        failed = sa.fail(a, sa.REVIEW_NOT_STARTED, ctx, detail=info)
        after.append(lambda error=exc: execution.start_failed(None, error))   # a fence refusal recorded after the commit
        after.append(lambda: _review_not_started(flow_id, failed, doc))
        return failed
    store.set_intent(a["attempt_id"], a["stage"], a["seq"], store.INTENT_EXECUTION, exec_id)
    after.append(lambda: _start_loop(flow_id, a, doc["doc_id"], issuer, loop, criteria, exec_id))
    after.extend(started)       # behind the loop's own start; a request rolled back above hands none over
    return store.read(a["attempt_id"], a["stage"], a["seq"]) or a


def _start_loop(flow_id: str, a: dict, doc_id: str, issuer: str, loop: dict, criteria: str, exec_id: str) -> None:
    """After the commit: start the requested loop, or await the owner of a duplicate start's verdict."""
    failure: dict = {}
    started = auto_approval.start_review_loop(run_reads.project_of(flow_id), flow_id, doc_id, issuer, loop,
                                       lambda last: fields.review_basis_note(criteria, last), a["node_key"],
                                       graph_exec_id=exec_id, attempt_id=a["attempt_id"], failure=failure)
    if started is None and not failure.get("duplicate_start"):
        # L-2 §2.10 / E-13: an admission refusal keeps its own code (``start_refused:<code>``), any other failure of
        # the start is ``start_failed``; no other AI is asked, and no read restarts it (E-40)
        cause = failure.get("cause") or sa.START_FAILED
        # the refusal's safe detail (code / message / phase / retryable) on its stage_failed
        detail = {"detail": failure["detail"]} if failure.get("detail") else {}
        failed = flow_access.with_flow_guard(flow_id, lambda: sa.fail(store.read(a["attempt_id"], a["stage"], a["seq"])
                                                                 or a, cause, **detail))
        _review_not_started(flow_id, failed, _doc(doc_id))


def _review_not_started(flow_id: str, a: dict, doc: Optional[dict]) -> None:
    record_once(flow_id, a["run_id"], a["node_key"], a["attempt_id"], (doc or {}).get("doc_id") or a.get("basis_doc_id"),
                sa.REVIEW_NOT_STARTED, sa.basis_of(a), _b1_stage(a))
    if a["stage"] == sa.INSTRUCTION_REVIEW:
        flow_access.with_flow_guard(flow_id, lambda: run_steps.set_dispatch_error(
            a["run_id"], a["node_key"], "review_not_started:" + str(a.get("fail_cause") or "refused")))


def review_retry_due(a: dict) -> bool:
    """May the review of ``a``'s submission be tried again: no needs_intervention reason recorded for that submission
    (its mark and stage) and fewer than ``SYSTEM_ERROR_RETRY_LIMIT`` tries made — both of the current recovery cycle
    (the earlier change the earlier implementation rework, ``command_cycle``: a command's re-request starts it again; a needs_intervention reason
    recorded after it still stops the retries)."""
    from flowgate.flow.card.intervention import reasons as intervention  # noqa: PLC0415

    recorded = approval_wait_reasons_for(a["run_id"], a["node_key"], a["attempt_id"], sa.basis_of(a), _b1_stage(a))
    if any(not intervention.is_system_error(r) for r in recorded):
        return False
    return review_start_tries(a) < intervention.SYSTEM_ERROR_RETRY_LIMIT


def retry_review_stage(flow_id: str, a: dict, mode: str, jobs: list) -> None:
    """(T-2 rework, review P1): the automatic review of ``a``'s submission is tried again while
    ``review_retry_due`` allows it: a new review assignment (the next ``seq``, the same author and basis, its role
    resolved again: a start that failed for a moment, a setting fixed since) with its intent, in one Flow guard under
    ``hold_of(mode)``; a setting wait it replaces is failed (``setting_unreadable``: its try counted, kept as history).
    A try that fails again is the next row (``review_start_tries``); past the limit the card stays a system error and
    nothing is tried again (an explicit command opens a new attempt). Nothing else is retried here: a needs_intervention
    reason, a node moved on, another consumer's newer assignment. the earlier change the earlier implementation (Q #544) changed the 0119 T-2
    contract for one case only, outside this retry: a review count spent on a revision no review answered is asked
    again by the person's explicit step / full command (``command_review``), never by a read or a reconciliation."""
    if not _retryable(a) or not review_retry_due(a):
        return
    run_id, key = a["run_id"], a["node_key"]
    run_row, node = _context(flow_id, run_id, key)
    if run_row is None or node is None:
        return
    after: list = []
    with hold_of(mode, flow_id, run_id, key, a["attempt_id"], REVIEW_RETRY) as owned:
        if not owned:
            return

        def body():
            cur = sa.current_review_assignment(a["attempt_id"], a["stage"])
            if cur is None or int(cur["seq"]) != int(a["seq"]) or not _retryable(cur):
                return None                         # another consumer took it first
            row = run_reads.node_run(run_id, key)
            doc = _doc(review_target(cur, row))
            if not _stage_holds(cur, row, doc):
                return None
            if cur["actor"] == sa.WAIT_SETUP:
                sa.fail(cur, sa.SETTING_UNREADABLE)
            nxt = sa.start_stage(flow_id, run_row, node, cur["attempt_id"], cur["stage"], int(cur["seq"]) + 1,
                                 author=cur.get("author") or "unknown", basis=sa.basis_of(cur),
                                 author_provider_id=cur.get("author_provider_id"))
            if not isinstance(nxt, dict):
                return None
            nxt = ensure_intent_locked(flow_id, run_row, node, nxt, doc, mode, after)
            if cur["stage"] == sa.INSTRUCTION_REVIEW and nxt.get("stage_state") != sa.FAILED:
                run_steps.clear_dispatch_error(run_id, key, _start_errors(cur))
            return nxt

        nxt = flow_access.with_flow_guard(flow_id, body)
        _run_jobs(after)
    if isinstance(nxt, dict):
        drive_review_assignment(flow_id, nxt, mode, jobs)


def command_review_due(flow_id: str, run_id: str, row: Optional[dict]) -> Optional[tuple]:
    """(the spent result review assignment, the document) when the node run ``row`` takes a command's re-review now,
    else None (NR guards 2 ~ 5, Q #544 5): an assigned attempt, the card not held; its latest result review
    an AI one, done with ``not_passed:review_count_exhausted`` (an AI author) and its B-1 recorded for its basis; the
    node still in review on that document (``_stage_holds``), the document ``revised``; its latest revision — by
    ``(doc_id, revision_no)``, never its submission mark — neither asked already (a result review assignment of any
    attempt and ``seq`` with that basis revision: ``store.asked_for_revision``) nor reviewed (any ``document_reviews``
    row of that revision: ``run_reads.revision_reviewed``; a rejected revision submitted again is the same revision); no AI
    working on the card (its AI run, an execution request, a review loop: ``review_stage.ai_working``)."""
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415

    if row is None or row.get("status") != "review" or not row.get("result_doc_id"):
        return None
    key = row["node_key"]
    attempt_id = run_reads.active_attempt_id(run_id, key)
    if not attempt_id or sa.is_legacy_attempt(attempt_id) or key in run_steps.held_nodes(flow_id):
        return None
    rr = sa.current_review_assignment(attempt_id, sa.RESULT_REVIEW)
    if rr is None or rr["actor"] != sa.AI or rr.get("author") != sa.AI or rr["stage_state"] != sa.DONE \
            or rr.get("verdict") != EXHAUSTED_VERDICT:
        return None
    doc = _doc(row["result_doc_id"])
    if not _stage_holds(rr, row, doc) or doc.get("doc_review_status") != REVISED:
        return None
    if EXHAUSTED_REASON not in approval_wait_reasons_for(run_id, key, attempt_id, sa.basis_of(rr), _b1_stage(rr)):
        return None
    # One request per revision (Q #544 5), judged by ``(doc_id, revision_no)`` only: a revision rejected and put back in
    # review (``rejected`` + submit -> ``revised``) keeps its number — its submission mark (``rejection_count``) and
    # ``submission_judged`` (a resubmission) change, but it is no new revision for this command.
    revision = int(doc.get("revision_no") or 0)
    if store.asked_for_revision(sa.RESULT_REVIEW, doc["doc_id"], revision):
        return None                             # this revision's review was asked already (any attempt, any seq)
    if run_reads.revision_reviewed(doc["doc_id"], review_rounds.round_revision(doc)):
        return None                             # a review row answers this revision already (any verdict)
    if review_stage.ai_working(flow_id, key, doc["doc_id"]):
        return None
    return rr, doc


# ── what is left of an assignment (L-2 §2.8.4) ───────────────────────────────

def drive_review_assignment(flow_id: str, a: dict, mode: str, jobs: list, retry: bool = False) -> None:
    """Outside every guard (the caller's hold, if any, is re-entrant). Only what is left, once.

    (T-2 rework): ``retry`` (the run read's reconciliation, RC-1 / RC-4) — a review whose start
    failed (``failed``: ``review_not_started``) or whose setting could not be read (``wait_setup(setting_unreadable)``:
    ``review_result_unknown``) is a system error, tried again by ``retry_review_stage`` up to its limit."""
    a = store.read(a["attempt_id"], a["stage"], a["seq"]) or a
    run_id, key = a["run_id"], a["node_key"]
    row = run_reads.node_run(run_id, key)
    doc_id = review_target(a, row)
    if a["actor"] == sa.AI:
        if a["stage_state"] == sa.ACTIVE and not a.get("intent_kind"):
            after: list = []
            run_row, node = _context(flow_id, run_id, key)
            if run_row is None or node is None:
                return
            with hold_of(mode, flow_id, run_id, key, a["attempt_id"], "review_intent") as owned:
                if not owned:
                    return
                a = flow_access.with_flow_guard(flow_id, lambda: ensure_intent_locked(flow_id, run_row, node, a,
                                                                                 _doc(doc_id), mode, after))
                _run_jobs(after)
            if not a.get("intent_kind") or a["stage_state"] != sa.ACTIVE:
                return
            # the intent recovered from the ledger: its loop may have ended already (its verdict is consumed below)
        elif a["stage_state"] == sa.FAILED:
            if retry and _consume_failed_pass(flow_id, a, mode, jobs):
                return
            _review_not_started(flow_id, a, _doc(doc_id))
            if retry:
                retry_review_stage(flow_id, a, mode, jobs)     # T-2: a system error, retried (bounded)
            return
        loop = run_steps.loop_of_assignment(a["attempt_id"], a["stage"], a["seq"])
        if loop is None or (loop.get("current_stage") != STOPPED and not a.get("verdict")):
            return
        consume_loop_verdict(flow_id, a, loop, mode, jobs)
        return
    if a["actor"] == sa.NO_REVIEW:
        if not a.get("verdict"):
            if _answer_rework_first(flow_id, a, mode, jobs):
                return                          # the writer reworks with the answers before the approval
            auto_approve(flow_id, a, mode, jobs)
        else:
            after_verdict(flow_id, a, mode, jobs)
        return
    if a["actor"] == sa.WAIT_SETUP and a.get("actor_reason") == sa.SETTING_UNREADABLE:
        record_once(flow_id, run_id, key, a["attempt_id"], doc_id, auto_approval.REVIEW_RESULT_UNKNOWN, sa.basis_of(a),
                    _b1_stage(a))
        if retry:
            retry_review_stage(flow_id, a, mode, jobs)         # T-2: the setting is read again (bounded)
        return
    if a["actor"] == sa.WAIT_UNAVAILABLE and a["stage"] == sa.INSTRUCTION_REVIEW:
        error = "ai_unavailable:" + str(a.get("cause"))
        if row is not None and row.get("dispatch_error_code") != error:
            flow_access.with_flow_guard(flow_id, lambda: run_steps.set_dispatch_error(run_id, key, error))


def _consume_failed_pass(flow_id: str, a: dict, mode: str, jobs: list) -> bool:
    """before retrying, restore only this submission's latest ended pass to the normal consumer.

    The hold fences Stop/rewind; the guard rechecks the current seq, basis and ledger before the FAILED -> ACTIVE
    CAS. ``_claim`` still accepts only ACTIVE/WAITING, and approval keeps its own revision check. Never search past
    a newer non-pass or mismatched loop for an older pass.
    """
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415

    with hold_of(mode, flow_id, a["run_id"], a["node_key"], a["attempt_id"], "review_retry_verdict") as owned:
        if not owned:
            return False

        def body():
            cur = sa.current_review_assignment(a["attempt_id"], a["stage"])
            if cur is None or cur["seq"] != a["seq"] or cur["actor"] != sa.AI \
                    or cur["stage_state"] != sa.FAILED or cur.get("verdict"):
                return None
            row = run_reads.node_run(cur["run_id"], cur["node_key"])
            doc = _doc(review_target(cur, row))
            basis = sa.basis_of(cur)
            if not _stage_holds(cur, row, doc) or basis != sa.mark(doc) or not store.ledger_columns_available():
                return None
            loop = get_store()._fetch_one(
                "SELECT l.* FROM graph_attempt_runs e JOIN ai_invoke_document_review_loops l ON l.run_id = e.ai_run_id "
                "WHERE e.attempt_id = ? AND e.assignment_stage = ? AND e.assignment_seq = ? "
                "AND e.status = 'ended' AND l.current_stage = ? "
                "ORDER BY e.ended_at DESC, e.created_at DESC, e.exec_id DESC LIMIT 1",
                [cur["attempt_id"], cur["stage"], cur["seq"], STOPPED])
            if not loop or loop.get("stop_reason") != PASSED_STOP or loop.get("doc_ref") != basis["doc_id"] \
                    or loop.get("baseline_revision_no") != basis["revision_no"] \
                    or not run_reads.submission_passed(doc["doc_id"]):
                return None
            if not store.update_state(cur["attempt_id"], cur["stage"], cur["seq"], sa.FAILED, sa.ACTIVE):
                return None
            if cur["stage"] == sa.INSTRUCTION_REVIEW:
                run_steps.clear_dispatch_error(cur["run_id"], cur["node_key"], _start_errors(cur))
            return store.read(cur["attempt_id"], cur["stage"], cur["seq"]), loop

        found = flow_access.with_flow_guard(flow_id, body)
        if found is None:
            return False
        current, loop = found
        consume_loop_verdict(flow_id, current, loop, mode, jobs)
        return True


def consume_loop_verdict(flow_id: str, a: dict, loop: dict, mode: str, jobs: list) -> None:
    from flowgate.flow.card.settings.wait import question as question_wait
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415

    if a.get("verdict"):
        return after_verdict(flow_id, a, mode, jobs)
    from flowgate.flow.card.settings.wait import question_loop as question_loop_wait  # noqa: PLC0415

    if question_loop_wait.handed_on(loop):
        return                                              # a parked run's row, never a verdict
    row = run_reads.node_run(a["run_id"], a["node_key"])
    doc = _doc(review_target(a, row))
    if loop.get("run_id") and question_wait.open_questions(flow_id, loop["run_id"]) != []:
        return                                              # its answers come first
    stop = loop.get("stop_reason")
    try:
        left = review_broken.left_at_end(a, loop, doc)
    except Exception:  # noqa: BLE001 — cases that cannot be read decide nothing: the next read consumes the end again
        _log.warning("broken cases not read flow=%s node=%s", flow_id, a["node_key"], exc_info=True)
        if stop not in review_judged.INTERRUPTED:           # a silent end is a person's to look at, as before
            record_once(flow_id, a["run_id"], a["node_key"], a["attempt_id"], doc["doc_id"],
                        auto_approval.REVIEW_RESULT_UNKNOWN, sa.basis_of(a), _b1_stage(a))
            return
        left = None
    if left is not None:
        return _end_with_broken(flow_id, a, loop, doc, left, mode, jobs)
    # the round of the pass row itself (``run_reads.passed_round``), handed to the approval as it was read here
    passed = run_reads.passed_round(doc["doc_id"]) if stop == PASSED_STOP and doc else None
    if stop == PASSED_STOP and not sa.needs_new_submission(a, doc) and passed is not None:
        reviewed = int(doc.get("revision_no") or 0)        # the revision the pass answered (K-6, L-2 §2.8.4)
        if _claim(flow_id, a, sa.PASSED):
            if approve_for(flow_id, a, doc, mode, reviewed, passed) == MOVED:
                take_over_submission(flow_id, a, mode, jobs)    # a newer submission: its own review, no approval
                return
            after_approved(flow_id, a, _doc(doc["doc_id"]), mode, jobs)
    elif stop == PASSED_STOP:
        if _claim(flow_id, a, sa.PASSED):
            take_over_submission(flow_id, a, mode, jobs)
    elif stop == EXHAUSTED and doc and _approve_exhausted(flow_id, a, loop, doc, mode, jobs):
        return
    elif stop in review_judged.INTERRUPTED and doc and _approve_judged(flow_id, a, loop, doc, mode, jobs):
        return
    elif a.get("author") != sa.AI and AUTHOR_REVISION in (stop, loop.get("stop_detail")):
        # the engine's no-rework issues end (0083 WP-4: stop_reason review_count_exhausted, detail awaiting_author_revision)
        if _claim(flow_id, a, sa.ISSUES):                  # rejected by the engine; no B-1 (L-2 §2.8.4)
            take_over_submission(flow_id, a, mode, jobs)
    else:
        if _claim(flow_id, a, sa.NOT_PASSED + str(stop or "unknown")):
            record_once(flow_id, a["run_id"], a["node_key"], a["attempt_id"], (doc or {}).get("doc_id"),
                        review_stage.not_passed(loop), sa.basis_of(a), _b1_stage(a))
            if a.get("author") != sa.AI:
                take_over_submission(flow_id, a, mode, jobs)


def _end_with_broken(flow_id: str, a: dict, loop: dict, doc: dict, left: review_broken.Left, mode: str,
                     jobs: list) -> None:
    """A test card's review ended with broken cases ``left`` (``review_broken``): approved unpassed when a card comes
    after it, else it waits for a person."""
    if not review_exhaustion.has_next_card(flow_id, a["node_key"]):
        if _claim(flow_id, a, sa.NOT_PASSED + review_broken.STOP):
            record_once(flow_id, a["run_id"], a["node_key"], a["attempt_id"], doc["doc_id"], review_broken.REASON,
                        sa.basis_of(a), _b1_stage(a))
            if a.get("author") != sa.AI:
                take_over_submission(flow_id, a, mode, jobs)
        return
    with hold_of(mode, flow_id, a["run_id"], a["node_key"], a["attempt_id"], "exhaustion_approval") as owned:
        if not owned:
            return
        def remember():
            review_exhaustion.remember(a["run_id"], a["node_key"], a["attempt_id"], a["stage"], loop, doc, a["seq"],
                                       left_broken=len(left.cases), round_no=left.round_no)
        if _claim(flow_id, a, sa.AUTO_APPROVED, remember):
            after_verdict(flow_id, {**a, "verdict": sa.AUTO_APPROVED}, mode, jobs)


def _approve_exhausted(flow_id, a, loop, doc, mode, jobs):
    _run, node = _context(flow_id, a["run_id"], a["node_key"])
    if node is None or not review_exhaustion.eligible(flow_id, node, loop, author=a.get("author")):
        return False
    with hold_of(mode, flow_id, a["run_id"], a["node_key"], a["attempt_id"], "exhaustion_approval") as owned:
        if not owned:
            return True
        def remember():
            review_exhaustion.remember(a["run_id"], a["node_key"], a["attempt_id"], a["stage"], loop, doc, a["seq"])
        if _claim(flow_id, a, sa.AUTO_APPROVED, remember):
            after_verdict(flow_id, {**a, "verdict": sa.AUTO_APPROVED}, mode, jobs)
    return True


def _approve_judged(flow_id: str, a: dict, loop: dict, doc: dict, mode: str, jobs: list) -> bool:
    """A test card whose review AI ended without a verdict after every case was judged (``review_judged``): approved as
    its pass would have been. False when the loop's end is a person's to look at, as before. A stopped or rewound card
    refuses the hold: nothing is approved nor recorded on it."""
    try:
        judged = review_judged.judged_round(a, loop, doc)
    except Exception:  # noqa: BLE001 — a source or a case that cannot be read is not judged
        _log.warning("card cases not judged flow=%s node=%s", flow_id, a["node_key"], exc_info=True)
        return False
    if judged is None:
        return False
    with hold_of(mode, flow_id, a["run_id"], a["node_key"], a["attempt_id"], "judged_approval") as owned:
        if not owned:
            return True
        try:
            claimed = _claim(flow_id, a, sa.AUTO_APPROVED, lambda: review_judged.remember(a, loop, doc, judged))
        except review_judged.Moved:
            return False
        if claimed:
            after_verdict(flow_id, {**a, "verdict": sa.AUTO_APPROVED}, mode, jobs)
    return True


def _answer_rework_first(flow_id: str, a: dict, mode: str, jobs: list) -> bool:
    """for a result with no review (``no_review``): once the writer's questions
    are answered (``question_wait._answered`` -> ``_after_work`` inside ``fields.answer_rework``) the same writer
    reworks with the answers — an answer rework loop of this assignment (``fields.answer_rework_loop``: one rework hop,
    no review, no review round) — and only its end approves. True while that rework holds the approval back: requested
    now, still working, or ended without finishing (its B-1, no approval; a person acts as on any failed rework). False
    when the approval goes on: no answered questions, a person's or an instruction's stage, or the rework passed."""
    if a["stage"] != sa.RESULT_REVIEW:
        return False
    loop = run_steps.loop_of_assignment(a["attempt_id"], a["stage"], a["seq"])
    if loop is not None:
        if loop.get("current_stage") != STOPPED:
            return True                                     # the writer reworks: its loop end approves
        if loop.get("stop_reason") == PASSED_STOP:
            return False                                    # reworked with the answers: the approval goes on
        from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415
        doc = _doc(review_target(a, run_reads.node_run(a["run_id"], a["node_key"])))
        if _claim(flow_id, a, sa.NOT_PASSED + str(loop.get("stop_reason") or "unknown")):
            record_once(flow_id, a["run_id"], a["node_key"], a["attempt_id"], (doc or {}).get("doc_id"),
                        review_stage.not_passed(loop), sa.basis_of(a), _b1_stage(a))
        return True
    if not fields.answer_rework_active() or a.get("author") != sa.AI:
        return False
    return _request_answer_rework(flow_id, a, mode)


def _request_answer_rework(flow_id: str, a: dict, mode: str) -> bool:
    """The answer rework loop of the no-review assignment ``a`` requested under its hold and the Flow guard (the
    ledger request carries the assignment, so the loop's end comes back to ``drive_review_assignment``), then started
    after the commit. True once requested; a refused request is the assignment's ``review_not_started`` (a system
    error, as for a review that did not start) and holds the approval back too."""
    from flowgate.flow.graph.run.execution import service as execution  # noqa: PLC0415 — the Graph run's ledger (v0.2)

    run_row, node = _context(flow_id, a["run_id"], a["node_key"])
    doc = _doc(review_target(a, run_reads.node_run(a["run_id"], a["node_key"])))
    if run_row is None or node is None or doc is None:
        return False
    try:
        stored = repository.values(flow_id, a["node_key"])
    except Exception:  # noqa: BLE001 — the loop's other values take their defaults
        stored = {}
    reworker = a.get("author_provider_id") or stored.get("run_ai") or node.get("assignee_provider_id")
    if not reworker:
        return False                                        # no writer to send back: approved as before
    project_id = run_reads.project_of(flow_id)
    loop = fields.answer_rework_loop(stored, reworker=reworker,
                                     reviewer=stored.get("review_ai") or auto_approval.default_reviewer(project_id))
    criteria = loop["review_criteria"]
    issuer = run_reads.run_issuer(run_row) or sa.issued_to_of(node, run_row)
    after: list = []
    started: list = []          # the starts an idle run's settlement queued with the request

    def request():
        auto_approval.submit_for_card_review(doc["doc_id"], issuer, answer_issues=False)
        current = _doc(doc["doc_id"]) or doc
        return execution.request_loop_locked(
            project_id, flow_id, current["doc_id"], issuer, loop,
            fields.review_basis_note(criteria, auto_approval.last_rejection(current["doc_id"])), a["node_key"],
            assignment_ref=sa.ref_of(a), origin=sa.origin(a, sa.RESULT_REWORK, flow_id, doc=current, round_no=1),
            statuses="idle_excepted" if mode == HELD else "writable", attempt_id=a["attempt_id"], jobs=started)

    def body():
        try:
            return run_steps.isolated(request, "fg_answer_rework_request")
        except Exception as exc:  # noqa: BLE001 — the request is rolled back
            _log.info("answer rework not started flow=%s node=%s: %s", flow_id, a["node_key"], exc)
            failed = sa.fail(store.read(a["attempt_id"], a["stage"], a["seq"]) or a, sa.REVIEW_NOT_STARTED)
            after.append(lambda error=exc: execution.start_failed(None, error))
            after.append(lambda: _review_not_started(flow_id, failed, doc))
            return None

    with hold_of(mode, flow_id, a["run_id"], a["node_key"], a["attempt_id"], "review_start") as owned:
        if not owned:
            return True                                     # the step moved on: nothing approves here either
        exec_id = flow_access.with_flow_guard(flow_id, body)
    _run_jobs(after)
    if exec_id:
        _log.info("answer rework requested flow=%s node=%s attempt=%s writer=%s exec=%s", flow_id, a["node_key"],
                  a["attempt_id"], reworker, exec_id)
        _start_loop(flow_id, a, doc["doc_id"], issuer, loop, criteria, exec_id)
        _run_jobs(started)
    return True


def auto_approve(flow_id: str, a: dict, mode: str, jobs: list) -> None:
    row = run_reads.node_run(a["run_id"], a["node_key"])
    doc = _doc(review_target(a, row))
    if _claim(flow_id, a, sa.AUTO_APPROVED):
        if approve_for(flow_id, a, doc, mode) == MOVED:
            take_over_submission(flow_id, a, mode, jobs)      # saved again meanwhile: the newer submission's own
            return
        after_approved(flow_id, a, _doc((doc or {}).get("doc_id")), mode, jobs)


def after_verdict(flow_id: str, a: dict, mode: str, jobs: list) -> None:
    """The verdict was consumed already: only the step left after it (a lost approval / result stage, a takeover).
    (T-2): an approval its B-1 tells failed on the automatic path (a system error: ``approval_refused``,
    ``issuer_missing``, …) is tried again while ``card_intervention.reasons.retry_due`` allows it — each failure records
    its reason again (``auto_approval.approve``), so the retries end at ``SYSTEM_ERROR_RETRY_LIMIT`` records; it was tried once
    before. A needs_intervention reason is never tried again.

    The records counted are those of the submission the approval itself records them for (``approve_for``: the mark of
    the document as it is now, ``sa.mark``) — not the review assignment's basis: an AI result reworked inside its loop
    (a new revision, a rejection counted) keeps its assignment (``needs_new_submission`` is False for an AI author), so
    the basis would find none of its failures and the retries would never end (0119 T-2 rework, review P1). Another
    submission's or attempt's records are not this one's (``approval_wait_reasons_for``: its mark and attempt), nor those
    of a recovery cycle a command's re-request ended (``command_cycle``, the earlier change the earlier implementation rework)."""
    from flowgate.flow.card.intervention import reasons as intervention  # noqa: PLC0415

    row = run_reads.node_run(a["run_id"], a["node_key"])
    doc = _doc(review_target(a, row))
    verdict = a.get("verdict")
    if verdict in (sa.PASSED, sa.AUTO_APPROVED) and doc and not sa.needs_new_submission(a, doc):
        passed = None
        if doc.get("doc_review_status") not in APPROVED and verdict == sa.PASSED:
            passed = run_reads.passed_round(doc["doc_id"])
        if doc.get("doc_review_status") not in APPROVED and (verdict == sa.AUTO_APPROVED or passed is not None) \
                and intervention.retry_due(approval_wait_reasons_for(
                    a["run_id"], a["node_key"], a["attempt_id"], sa.mark(doc), _b1_stage(a))):
            reviewed = None if verdict == sa.AUTO_APPROVED else int(doc.get("revision_no") or 0)
            if approve_for(flow_id, a, doc, mode, reviewed, passed) == MOVED:
                take_over_submission(flow_id, a, mode, jobs)
                return
        after_approved(flow_id, a, _doc(doc["doc_id"]), mode, jobs)
        return
    if a.get("author") != sa.AI:
        take_over_submission(flow_id, a, mode, jobs)


def take_over_submission(flow_id: str, a: dict, mode: str, jobs: list) -> None:
    """L-2 §2.8.4: a person's (or unknown author's) newer submission made while the loop worked takes its own review."""
    from flowgate.flow.card.settings.stages import manual as manual_stage  # noqa: PLC0415

    if a.get("author") == sa.AI:
        return
    row = run_reads.node_run(a["run_id"], a["node_key"])
    if row is None:
        return
    if a["stage"] == sa.RESULT_REVIEW and row["status"] != "review":
        return
    if a["stage"] == sa.INSTRUCTION_REVIEW and (row["status"] != "open" or row.get("stage") != sa.INSTRUCTION):
        return
    doc = _doc(review_target(a, row))
    if not doc or doc.get("doc_review_status") in APPROVED or doc.get("doc_review_status") == "rejected":
        return
    if not sa.needs_new_submission(a, doc):
        return
    # The next assignment's count and limit are judged where it is opened (``open_review_stage_locked``), on
    # the submission read inside that guard — not on what is read here
    if a["stage"] == sa.RESULT_REVIEW:
        manual_stage.follow_person_result(flow_id, a["run_id"], a["node_key"], doc["doc_id"], a["attempt_id"])
    else:
        manual_stage.proceed_written_instruction_held(flow_id, a["run_id"], a["node_key"], a["attempt_id"],
                                                      doc["doc_id"], run_steps.written_by(doc["doc_id"]), jobs, mode)


# ── run-end branches of an assigned attempt (L-2 §2.9) ───────────────────────

def after_result_work(flow_id: str, run_id: str, node: dict, doc_id: str, attempt_id: str, author: dict,
                      mode: str, reconcile: bool = False) -> None:
    """``_after_work`` of an assigned attempt: the result assignment done and the result's review assignment opened
    with its intent in one guard, then what is left of it."""
    key = node["node_key"]
    jobs: list = []
    after: list = []
    try:
        with hold_of(mode, flow_id, run_id, key, attempt_id, "review_start") as owned:
            if not owned:
                return

            def body():
                run_row = run_steps.run_by_id(run_id)
                row = run_reads.node_run(run_id, key)
                if run_row is None or row is None or row["status"] != "review" or row.get("result_doc_id") != doc_id:
                    return STAGE_MOVED
                ra = store.read(attempt_id, sa.RESULT, 0)
                if ra is not None and ra["stage_state"] in (sa.ACTIVE, sa.WAITING):
                    sa.move(ra, sa.DONE)
                return open_review_stage_locked(flow_id, run_row, node, attempt_id, sa.RESULT_REVIEW, _doc(doc_id),
                                                author.get("author") or "unknown", author.get("provider_id"), mode,
                                                after)

            a = flow_access.with_flow_guard(flow_id, body)
            _run_jobs(after)
            if isinstance(a, dict):
                drive_review_assignment(flow_id, a, mode, jobs)
    except sa.AssignmentUnreadable:
        if reconcile:
            raise                                   # the reconciliation skips the node (its caller logs)
        _log.warning("result review not started flow=%s node=%s: assignment unreadable", flow_id, key, exc_info=True)
        jobs.clear()
        _record_unreadable(flow_id, run_id, key, attempt_id, doc_id, sa.RESULT)
        return
    _run_jobs(jobs)


def _record_unreadable(flow_id: str, run_id: str, key: str, attempt_id: Optional[str], doc_id: Optional[str],
                       stage: str) -> None:
    """T §4.6: a post-commit step whose assignment could not be read approved and started nothing; its B-1
    ``assignment_unreadable`` is recorded once per submission (its mark, attempt and stage). Never raises."""
    try:
        doc = _doc(doc_id)
        if doc is not None:
            record_once(flow_id, run_id, key, attempt_id, doc["doc_id"], ASSIGNMENT_UNREADABLE, sa.mark(doc),
                        b1_stage_of(stage))
    except Exception:  # noqa: BLE001
        _log.warning("assignment_unreadable not recorded flow=%s node=%s", flow_id, key, exc_info=True)


def result_run_not_clean(flow_id: str, run_id: str, key: str, attempt_id: str, doc_id: str, reason: str) -> None:
    """A result writer that did not end on its own: its assignment failed (``invoke_failed``) and its B-1 recorded."""
    ra = store.read(attempt_id, sa.RESULT, 0)
    if ra is not None:
        flow_access.with_flow_guard(flow_id, lambda: sa.fail(store.read(attempt_id, sa.RESULT, 0) or ra, sa.INVOKE_FAILED))
    record_once(flow_id, run_id, key, attempt_id, doc_id, reason, sa.mark(_doc(doc_id)))


# ── the run read's reconciliation of an assigned attempt (L-2 §2.11) ─────────

def reconcile_row(flow_id: str, run_row: dict, row: dict) -> None:
    """RC-1 ~ RC-8 for one node of an assigned attempt, in ``HELD``. A read error skips the node (the caller logs)."""
    from flowgate.flow.card.settings.stages import manual as manual_stage
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415

    run_id, key = run_row["run_id"], row["node_key"]
    attempt_id = run_reads.active_attempt_id(run_id, key)
    if review_stage._handoff_pending(flow_id, key) or run_reads.node_ai_run_active(flow_id, key):
        return
    from flowgate.flow.card.completion import human
    node = run_steps.run_node_row(flow_id, run_row, key)
    instruction = human._document(flow_id, node, "instruction") if node and row.get("stage") == sa.INSTRUCTION else None
    if node and ((row.get("result_doc_id") and human.result_approved(flow_id, run_id, key, row["result_doc_id"]))
                 or (instruction and human.instruction_approval(flow_id, node, instruction["doc_id"]))):
        human.refresh(flow_id)
        return
    jobs: list = []
    if row["status"] == "review" and row.get("result_doc_id"):
        doc = _doc(row["result_doc_id"])
        rr = sa.current_review_assignment(attempt_id, sa.RESULT_REVIEW)
        ra = store.read(attempt_id, sa.RESULT, 0)
        if rr is not None and not sa.needs_new_submission(rr, doc):
            drive_review_assignment(flow_id, rr, HELD, jobs, retry=True)                       # RC-1
        elif rr is not None and review_loop_active(rr):
            return
        elif ra is not None and ra["actor"] != sa.PERSON and ra["stage_state"] == sa.DONE and rr is None \
                and not run_reads.result_ai_run(flow_id, run_id, key, row["result_doc_id"]):
            _reconcile_taken_result(flow_id, run_row, row, attempt_id)                         # A-4
        elif ra is not None and ra["actor"] == sa.AI:
            _reconcile_lost_result_end(flow_id, run_row, row, attempt_id)                      # RC-2
        elif ra is not None and ra["actor"] == sa.PERSON and ra["stage_state"] != sa.FAILED:
            manual_stage.follow_person_result(flow_id, run_id, key, row["result_doc_id"], attempt_id,
                                              trigger=manual_stage.RECONCILE)                  # RC-3
        elif ra is not None and doc and (doc.get("doc_review_status") not in APPROVED):
            record_once(flow_id, run_id, key, attempt_id, doc["doc_id"], STAGE_NOT_PERSON, sa.mark(doc))
    elif row["status"] == "open" and row.get("stage") == sa.INSTRUCTION:
        ia = store.read(attempt_id, sa.INSTRUCTION, 0)
        ir = sa.current_review_assignment(attempt_id, sa.INSTRUCTION_REVIEW)
        ins = _doc(row.get("instruction_doc_id"))
        if ir is not None and ins and ir.get("basis_doc_id") == ins["doc_id"] and not sa.needs_new_submission(ir, ins):
            drive_review_assignment(flow_id, ir, HELD, jobs, retry=True)                       # RC-4
        elif ir is not None and review_loop_active(ir):
            return
        elif ia is None or ia["stage_state"] == sa.FAILED:
            pass                                    # E-40 (T-1 failed, reused or not): only a new attempt recovers it
        elif ia.get("reused_doc_id"):
            manual_stage.proceed_written_instruction(flow_id, run_id, key, attempt_id, ia["reused_doc_id"], None,
                                                     HELD, trigger=manual_stage.RECONCILE)     # RC-5
        elif ia["actor"] == sa.PERSON:
            hint = manual_stage.required_instruction(flow_id, run_row, key, row)
            if hint:
                manual_stage.follow_person_instruction(flow_id, run_id, key, hint, attempt_id,
                                                       manual_stage.RECONCILE)                 # RC-6
        elif ia["actor"] == sa.AI:
            _reconcile_lost_instruction_end(flow_id, run_row, row, attempt_id)                 # RC-7
    elif row["status"] == "open" and row.get("stage") == sa.RESULT:
        ra = store.read(attempt_id, sa.RESULT, 0)
        if ra is not None and ra["actor"] == sa.PERSON and ra["stage_state"] == sa.WAITING:
            manual_stage.reconcile_saved_report(flow_id, run_row, row, attempt_id)              # RC-8
    _run_jobs(jobs)


def _reconcile_due(run_id: str, key: str, attempt_id: Optional[str], doc: dict) -> bool:
    """(T-2 rework, review P1): may the lost review opening of the submission ``doc`` be taken
    now? Not when a needs_intervention reason is recorded for it (``run_not_clean``, ``review_not_passed``, ...): the
    card waits for a memo rework / re-review, an explicit step / full command's re-review of a spent count
    (``command_review``, the earlier change the earlier implementation) or the Time Machine. A system error recorded (``assignment_unreadable`` of
    a post-commit step, ...) no longer stops it for good, as any record did before. Its tries are bounded apart from
    the records: the opening either makes the review assignment (the next read drives it, RC-1, where a review that
    does not start is counted, ``review_start_tries``) or fails on a read and writes nothing (the node is skipped)."""
    from flowgate.flow.card.intervention import reasons as intervention  # noqa: PLC0415

    recorded = approval_wait_reasons_for(run_id, key, attempt_id, sa.mark(doc), "result")
    return not any(not intervention.is_system_error(r) for r in recorded)


def _reconcile_lost_result_end(flow_id: str, run_row: dict, row: dict, attempt_id: str) -> None:
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415

    run_id, key, doc_id = run_row["run_id"], row["node_key"], row["result_doc_id"]
    doc = _doc(doc_id)
    if not doc or doc.get("doc_review_status") in APPROVED:
        return
    if not _reconcile_due(run_id, key, attempt_id, doc):
        return
    work = run_reads.result_ai_run(flow_id, run_id, key, doc_id)
    if work is None or not review_stage.ended_cleanly(work) or question_reads.open_questions_of_ai_run(flow_id, work["run_id"]):
        return
    node = run_steps.run_node_row(flow_id, run_row, key)
    if node is None:
        return
    after_result_work(flow_id, run_id, node, doc_id, attempt_id, _ai_author(work, doc_id), HELD, reconcile=True)


def _reconcile_taken_result(flow_id: str, run_row: dict, row: dict, attempt_id: str) -> None:
    """A-4: a result stage of an AI or a wait that took its written report (its assignment done, no AI run
    wrote the bound result) whose review opening after the commit was lost: opened now, as at the taking — a report
    approved before the attempt took it as well (its old approval is no review of this attempt)."""
    run_id, key, doc_id = run_row["run_id"], row["node_key"], row["result_doc_id"]
    doc = _doc(doc_id)
    if not doc:
        return
    if doc.get("doc_review_status") in APPROVED and not run_steps.taken_judged(run_id, key, attempt_id, doc_id):
        return
    if not _reconcile_due(run_id, key, attempt_id, doc):
        return
    node = run_steps.run_node_row(flow_id, run_row, key)
    if node is None:
        return
    after_result_work(flow_id, run_id, node, doc_id, attempt_id, run_steps.written_by(doc_id), HELD, reconcile=True)
