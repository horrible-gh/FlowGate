"""The card's review stage: what follows a Graph node's AI result.

A Graph node's AI run writes the result and the result binder puts the node in review. The card then
decides what follows (``fields.after_result``), once that run has ended and released the Flow's group
AI lease (``ai_run_end_hooks``, registered by ``integration``):

- review count not 0: the card's review AI reviews the result with the v0.1 document review loop —
  the same engine the AI invoke dialog starts — with the card's review count and review basis, the
  rework going to the AI that runs the node (``fields.review_loop``). Every review hop, the first one
  included, is told that basis (``fields.review_basis_note``). The review AI is the card's, or
  the project's default reviewer when the card names none;
- when that review loop ends: passed -> the result is approved; any other end (hold, count spent,
  stalled, failure, stop) -> the card needs intervention (T-2 — see below);
- no review -> the result is approved at once.

Both only follow a node's AI run that ended on its own (``ended_cleanly``: end reason ``exited``, no stop
code). A run that was cancelled, timed out, paused, ran out of providers or failed after its result was
bound starts no review and approves nothing: the card needs intervention (T-2). This is
the AI run's own end, not the Graph run's [다음 단계] stop — a node AI run that ends cleanly while the Graph
run is stopped is approved as ever (the node is done, only its propagation waits).

(CH ~10): the after review setting (follow / human) is gone and what
follows is always the former follow; a card that stored human no longer stops here, as agreed.

An approval is the v0.1 approval (``auto_approval.approve``) followed by the same Graph contact a
person's approval reaches, so the node moves on exactly as if a person had approved it — while the run
is stopped the node is done and only its propagation waits (``frontier.resolve_node_event`` defer).
Only AI nodes read their card (as at dispatch). The card is locked while its review runs (``settings``).

``ai_working`` is the judgement the Graph asks (``card_settings_ports.ai_working``) whether a node in
review is still worked on by AI — its own AI run, or the card's review loop — and so not waiting for a
person's approval (the node's ``awaiting_approval`` and the card approval API share it).

(CH / 10 O2): before its result, an AI card with its instruction used runs an
instruction stage (``node_dispatch``). When the AI run of that stage ends (``_after_instruction``):

- it ended on its own (``ended_cleanly``) and the card's instruction is written (``card_documents.lines.has_body``:
  the stage's recorded instruction, its instruction line's document, or an instruction the node's tokens
  registered) -> the instruction is approved at once, with no review — the card's review count is the
  result's alone — and the Graph starts the result stage with that instruction attached;
- otherwise (stopped, failed, nothing written) -> the stage failed: the node records it as an AI start
  failure (``ai_invoke_failed``) and the result stage does not start. (0111 T-A1: not for questions it asked — the
  ``question_pending`` end, or nothing written by a clean end that asked: they wait, see below.)

``approve_instruction`` is that automatic approval (also the Graph's ``card_settings_ports.approve_instruction``
handler, for an instruction found written when the stage starts). the earlier change the earlier implementation (T-3): it is the v0.2
completion's own instruction approval (``card_completion.instruction``: the body gate, then the approved display written by
the system, a written never submitted instruction opened — no v0.1 review transition, no TR approval hook, no Graph
contact), the run issuer as ``requested_by`` only, binding nothing. A refusal is a system error of the instruction stage
(T-2): the result stage does not start and the reconciliation retries it.

the card's review and rework hops open with the card's memos turned on for AI reading, as
its instruction and result stages do (``auto_approval.start_review_loop``, ``card_memo_hooks``). A single
per-document AI run (``action_scope`` edit, no review loop) on a card's document is no stage of the card: its end
starts no review and approves nothing (``on_run_ended`` follows only a node's instruction stage, a node's ``new``
run and a review loop). A node's ``new`` run reviews or approves only the result it registered itself
(``run_reads.node_of_ai_run``): a result a person registered on the node while the run went on (the card line write)
is never reviewed or approved by the run's end; it waits for the card approval.

(the Graph run's idle judgement, the discussion): the run-end port is called after the AI run
released its lease, so between that release and this stage (the review loop's start, the automatic approval) neither
the node's own AI run nor a review works on the result, and the Graph run would take the card for one awaiting a
person's approval and go idle. Right before the release (``on_run_ending``) a node's run this stage will follow — its
result run that ended on its own, or its review loop that passed — marks the node as still worked on
(``ai_working``) until ``on_run_ended`` has followed it; the mark is cleared there whatever happened (and expires
after ``STAGE_HANDOFF_TTL_SEC`` should that hook never come), and the Graph run is then judged again
(``run_reads.settle_graph_run``): running while the review it started works, otherwise waiting for the approval.

a Graph execution's end reaches this stage only when it was owned to its close (the finalize's
``graph_end_owned``), and until this stage is over the Graph keeps the run working (the execution's run-end hand-off),
so the instruction -> result and result -> review / approval steps of a run's last execution find it running. Every
step here is judged for the attempt the ended execution was made for (``run_reads.attempt_of_ai_run``): the automatic
approvals (the instruction's with the result stage's start, the result's) run under the Stop gate's shared hold
(``run_reads.attempt_hold``) and so commit before a Stop's ``stopping`` does or are refused after it; the review loop's
start is refused unless that attempt still works on the result (``execution.request_loop``). An old attempt's late
end — the node opened again after a Stop — approves, starts and records nothing of the new one (refused, recorded).

a run that asked questions still unanswered when it ended leaves its step — the instruction's
approval and the result stage, the result's review or approval, a passed review's approval — until they are answered
(``question_wait``: the card's instruction AI answers first, the step goes on after the last answer); a result writer
that ended with no result and asked questions has them answered too and writes again. Every run end of the Flow is
followed by ``question_wait.follow`` (a responder's end, a question waiting for one).

(T-A1, NR the earlier change A-1): an instruction stage's AI run that asked and ended before
its instruction was (fully) written (``exited`` / ``question_pending``) is no failure of the stage: it waits for its
answers (``question_wait.hold``) and records nothing. Once they are answered the stage goes on from
``continue_instruction_after_answers``, never from the ended run judged again: a written instruction of a clean end is
reviewed or approved and the result stage starts; otherwise the instruction AI writes again on the same attempt
(``node_dispatch.retry_instruction_stage``, once). Both under ``run_reads.person_hold`` with ``idle_ok``, and only while the
answered run's execution is still the attempt's latest (``question_reads.instruction_continuation_due``, judged under that hold):
an earlier run's answers told again after the stage was written again do nothing. Any other stop code fails the stage
as before.

(T-A2, NR the earlier change A-2): every other step that goes on after its run's questions are
answered — a passed review's approval (``_after_review``: an instruction's approval and the result stage, a result's
approval), the result writer's review start or approval (``_after_work``) — is judged as the answered instruction stage is:
under ``run_reads.person_hold`` (``_step_hold`` ``answered``), the result stage ``idle_ok``. The answer's wake no longer keeps
the run running until the step (a run read's settle may judge it idle in between, 0084 seq 8~11), and the step's own
request takes an idle run back to running. At the run's end the steps keep ``run_reads.attempt_hold``: the execution's run-end
hand-off keeps the run running there.

WP-4 (a new path, kept apart from the AI cards' one above): a work plan card a person writes follows its
result as an AI card does once the result binder bound it (``person_result``, the ``card_settings_ports`` port, inside the
binder's Flow guard; the step itself is a job after its commit, ``follow_person_result``). Every submission — the result,
a new revision of it (``revised``), the same document put back in review (``mark_revised``) — is followed:

- review count not 0 (any count, or until it passes: the same here): one AI review of that submission, a loop of its own
  with no rework AI (``review_count`` 1, ``rework_provider_id`` None). A pass is approved by ``_after_review`` as an AI
  card's is (``run_reads.node_of_result`` takes a person's reviewed plan node); ``issues`` rejects the document and ends the
  loop (the engine's ``awaiting_author_revision`` stop) — no AI reworks it, the node stays in review and its author
  revises and submits again; a hold or any other end waits for a person's approval. The AI never repeats on its own;
- review 'none': the automatic approval at once (``auto_approval.approve``: the run issuer's ``document.approve`` resolved as
  the approve button resolves it, the v0.1 transition rules and the TR hook; without it nothing is tried and a person
  approves). Never the author's own authority.

A person's run / test card is not followed: a person approves it. (the earlier change the earlier implementation rework, rej_01M6DQW6YF0SCQ5D P1 —
superseded: no person approves a card any more, so a pre-feature attempt of any card a person writes with a result stage —
run, test or plan, ``fields.after_result`` — follows its submissions here as the plan does, see the note after this
docstring.) The guards are the existing parts: the binder marks the
node as worked on (``_handoffs``, as the earlier implementation's run end does) before its own settlement, so the run is not judged waiting
for an approval until the job has started or refused the step; the job takes nothing on a stopped run or while a Time
Machine operation is unfinished (``run_reads.person_stage_open``, ``wake_graph_run``'s conditions); it is judged for the
attempt the result was bound on (its start ``review_start``, its approval ``result_approval``; a pass is approved under the
review execution's own attempt, ``review_approval``) — an old attempt's step is refused and recorded; and a review starts
only when none works on the document, the document is not rejected (a submission not yet made) and no verdict answers its
current submission yet (``run_reads.submission_judged``), so a bind told twice starts one loop. On an idle run the review is
requested as a person's explicit review request (Q439, ``run_reads.explicit_request``), which takes the run back to running.
Both steps are judged under the Stop gate's shared hold, kept for the step (``run_reads.person_hold``: the attempt, an idle run
taken too, and the run's Stop / Time Machine conditions judged again under the hold), so a Stop or a Time Machine rewind
between the job's start and its approval refuses it (recorded) instead of being crossed.

The submissions it follows: the binder's (a result, a new revision, ``mark_revised``, and the same document's new revision
an inbox edit registers — ``inbox_edited``), its reconciliation's (a submission bound after a lost contact), and one made
while a loop worked on an earlier one: when that loop ends, the node's current submission no verdict answers takes its
review (``_take_over_submission``; a pass of an older revision of the same document approves nothing).

(NR the earlier change, Q #511 o3). the earlier implementation contract revised for the Graph AI cards: an AI
card's automatic approvals — its result's (review 'none', a passed review) and its instruction's — are made under the server's
automatic approval authority (``auto_approval.AUTOMATION_APPROVE_PERMISSIONS``: ``document.approve`` alone), no longer the run
issuer's ``document.approve``; the issuer stays the approval's actor, an empty issuer approves nothing (``issuer_missing``)
and every other condition of the approval (workflow head, body / test gate, revision, TR2 validation) stays. A person's
work plan result keeps the issuer's authority (0083 WP-4), and a person's card approval keeps its own ``document.approve``
check (403). Where an automatic approval is not made, why is added as a run event (B-1, ``auto_approval.record_approval_wait``):
``issuer_lacks_approve`` (a person's work plan only), ``issuer_missing``, ``approval_refused``, ``review_not_started``,
``review_not_passed:<stop reason>``, ``run_not_clean:<stop code / end reason>``, ``review_result_unknown``.

B-3: a run read reconciles a stage the run end never followed — its ``on_run_ended`` lost (a restart, the hand-off mark
expired, an end the Graph did not own) — once (``reconcile``): only for an AI node in review with its own result whose
writer ended on its own, no AI working on it and no B-1 reason recorded yet. It approves automatically only as the run end
does: the card's review 'none' as stored (no row, or the integer 0) with no review loop of the result, or the result's
latest loop passed for the node's current attempt and the current revision (``submission_passed``). A card that needs a
review and has no loop of the result yet takes its review loop once, never an approval. Anything else — a review never
started, not finished, not passed, or a setting / loop that cannot be told — approves nothing and records its reason once,
so the next read tries nothing again. The instruction stage follows the same rules on ``instruction_review_count``, on an
idle run too (``run_reads.person_hold``): its review starts as an explicit request, its approval is followed by the result
stage's start (``start_result_stage`` ``idle_ok``), and an approved instruction whose result stage never started takes it.
"""
# (T-2, the discussion seq 9 / T-2): no general card waits for a person's approval any more — the
# "a person approves the card" fallbacks above (a loop that did not pass after its automatic rework, an AI run that
# did not end on its own) record their B-1 reason as before (``auto_approval.record_approval_wait``, nothing converted) and
# that reason makes the card ``needs_intervention`` (``flowgate.flow.card.intervention``): only its descendants wait, and a
# memo with a rework / re-review request, the person's step / full command for a review count spent on a revision no
# review answered (``assigned_review.command_review``) or the Time Machine moves it — never the
# card approval. The automatic
# completion path's own failures (``issuer_missing``, ``approval_refused``, ``review_not_started``,
# ``review_result_unknown``) make it a ``system_error`` instead: the reconciliation below (B-3) tries the path again
# while ``card_intervention.reasons.retry_due`` allows it (a needs_intervention reason never; system errors up to
# ``SYSTEM_ERROR_RETRY_LIMIT`` records of the submission), where it tried once before.
# (rej_01M6DQW6YF0SCQ5D P1, the discussion seq 9 T-3 "human-authored results receive AI review when configured; otherwise
# complete as human_submitted on submission"): a pre-feature attempt (no stage assignment record: ``manual_stage.person_result``
# answers ``LEGACY``) of a run / test card a person writes is no longer left to a person's card approval, which is gone —
# its submissions (the result, a new revision, ``mark_revised``, a lost contact's binding) take the same post-commit step
# as the 0083 WP-4 plan: its card's review set (review count not 0) -> one AI review of the submission (no rework AI;
# a pass completes it as ``ai_review_passed``), none -> its completion at once as ``human_submitted`` (the submission's
# author the actor, the run's issuer ``requested_by`` only). Nothing recorded before is converted. The authority of the
# completion: a plan keeps the run issuer's own (0083 WP-4), a run / test card the server's automatic authority as its
# assigned attempt's (``assigned_review.approve_for``, ``_person_authority``). A step lost after the binder's commit (a
# restart, the job's failure) is judged again by the run read's reconciliation (``_reconcile_person_result``), once:
# the step's own guards (the submission approved, a loop working on it, a verdict answering it, the node's mark) start
# no second review and complete it once.
# supersedes the original no-review instruction policy described above:
# instruction_review_count/AI gate all configured card-owned instructions (including design),
# while zero preserves the existing approval behavior. See work_plan_deploy/CARD_STAGES.md.
from __future__ import annotations

import contextlib
import logging
import threading
import time
from typing import Optional

from flowgate.flow.card.completion import instruction as card_instruction
from flowgate.flow.card.completion import run_records as completion_records
from flowgate.flow.card.documents import lines as card_lines
from flowgate.flow.card.intervention import reasons as intervention
from flowgate.flow.card.settings import fields
from flowgate.flow.card.settings.runtime import flow_access, run_reads, run_steps, auto_approval, question_reads
from flowgate.flow.card.settings.wait import action_guard, question as question_wait
from flowgate.flow.card.settings import repository, settings

_log = logging.getLogger(__name__)

PASSED = "review_passed"
EXITED = "exited"
APPROVED = ("approved", "wf_done")
PERSON_AUTHOR = "person"        # (T-1): a person's submission (``stage_assignment.PERSON``)
# how long a node stays marked as followed when on_run_ended never comes.
STAGE_HANDOFF_TTL_SEC = 600

_handoffs: dict[tuple[str, str], tuple[str, float]] = {}      # (flow, node) -> (AI run id, deadline)
_handoff_lock = threading.Lock()


def ended_cleanly(run: dict) -> bool:
    """The AI run ended on its own: the worker's end reason is ``exited`` (not cancelled, timeout,
    user_paused, all_providers_failed, worker_error, …) and finalization gave it no stop code (cancelled,
    timeout, user_paused, providers_exhausted, provider_failed, question_pending, an inbox stop, …). The
    outcome alone does not tell it: a run that bound its result and was then stopped still counts it."""
    return run.get("end_reason") == EXITED and not run.get("stop_code")


def on_run_ending(run: dict) -> None:
    """``ai_run_end_hooks.on_run_ending`` handler: a run of a Graph Flow is about to release
    its lease. A node's run this stage will follow marks the node as still worked on until ``on_run_ended``."""
    flow_id = run.get("group_id")
    if not flow_id or not run.get("run_id") or not repository.available() or not run_reads.graph_owned(flow_id):
        return
    node_key = _followed_node(flow_id, run)
    if node_key is not None:
        with _handoff_lock:
            _handoffs[(flow_id, node_key)] = (run["run_id"], time.monotonic() + STAGE_HANDOFF_TTL_SEC)


def _followed_node(flow_id: str, run: dict) -> Optional[str]:
    """The node whose result this stage follows after ``run``: its review loop passed (the approval follows), or its
    result run ended on its own with its own result (the review or the approval follows)."""
    if run.get("document_review_loop"):
        loop = run_reads.review_loop_row(run["run_id"]) or run.get("document_review_loop") or {}
        instruction = run_reads.instruction_node_of_document(flow_id, run.get("doc_ref"))
        node = (instruction[0] if instruction else run_reads.node_of_result(flow_id, run.get("doc_ref"))) if loop.get("stop_reason") == PASSED else None
        return node["node_key"] if node else None
    if run.get("mode") != "single" or not run_reads.is_result_writer(run) or not ended_cleanly(run):
        return None
    if run_reads.instruction_node_of_ai_run(flow_id, run["run_id"]) is not None:
        return None                             # the instruction stage: the node stays open
    found = run_reads.node_of_ai_run(flow_id, run["run_id"])
    return found[0]["node_key"] if found else None


def _handoff_pending(flow_id: str, node_key: str) -> bool:
    with _handoff_lock:
        mark = _handoffs.get((flow_id, node_key))
        if mark is not None and mark[1] <= time.monotonic():
            _handoffs.pop((flow_id, node_key), None)
            return False
    return mark is not None


def handoff_owned_by(run_id: str) -> bool:
    """Read ownership without consuming a stage hand-off; discard expired marks."""
    with _handoff_lock:
        instant = time.monotonic()
        for key, (_owner, deadline) in list(_handoffs.items()):
            if deadline <= instant:
                _handoffs.pop(key, None)
        return any(owner == run_id for owner, _deadline in _handoffs.values())


def _clear_handoffs(run_id: Optional[str]) -> bool:
    with _handoff_lock:
        keys = [k for k, (owner, _deadline) in _handoffs.items() if owner == run_id]
        for key in keys:
            _handoffs.pop(key, None)
    return bool(keys)


def on_run_ended(run: dict) -> None:
    """``ai_run_end_hooks.on_run_ended`` handler: a run of a Graph Flow ended and released its lease."""
    flow_id = run.get("group_id")
    if not flow_id or not repository.available() or not run_reads.graph_owned(flow_id):
        _clear_handoffs(run.get("run_id"))
        return
    try:
        from flowgate.flow.card.settings import brief_stage
        from flowgate.flow.card.settings import ts_execution as test_execution
        if test_execution.finish(run):
            return
        if brief_stage.finish(run):
            return
        if run.get("document_review_loop"):
            from flowgate.flow.card.settings.wait import question_loop as question_loop_wait  # noqa: PLC0415

            if not question_loop_wait.parked(run):
                _after_review(flow_id, run)
            # v02test.0051 the earlier implementation: parked at its hop boundary for its questions — the loop has not ended, nothing is
            # judged; ``question_wait.follow`` below puts the questions to the card's responder
        elif run.get("mode") == "single" and run.get("action_scope") in ("new", "edit"):
            stage = run_reads.instruction_node_of_ai_run(flow_id, run["run_id"])
            if stage is not None:
                _after_instruction(flow_id, run, *stage)
            elif run_reads.is_result_writer(run):
                _after_work(flow_id, run)
    finally:
        if _clear_handoffs(run.get("run_id")):
            run_reads.settle_graph_run(flow_id)    # running while its review works, else the approval wait
        question_wait.follow(run)               # a responder's end, a question waiting for its responder
        if run.get("document_review_loop"):
            # v02test.0051 the earlier implementation: answers given while this parked run was still finishing go on now that it ended
            question_wait.follow_parked_end(run)


def _after_instruction(flow_id: str, run: dict, node: dict, row: dict) -> None:
    """The instruction stage's AI run ended: approve the written instruction and start the result stage, or
    record the stage's failure."""
    key, issuer = node["node_key"], run.get("issued_to") or ""
    # the attempt this AI run worked for; an AI run of an attempt the node no longer has (opened again
    # after a Stop) approves, records and starts nothing (refused and recorded by the Graph).
    attempt_id = run_reads.attempt_of_ai_run(run)
    if question_wait.ended_asking(run):
        # T-A1: it asked and ended before its instruction was (fully) written — a question wait, not the stage's
        # failure. Answered already (none open): the step goes on at once, as after the last answer.
        if question_wait.hold(flow_id, run, node, asked_by_instruction=True):
            return
        continue_instruction_after_answers(flow_id, run, node, row)
        return
    if not ended_cleanly(run):
        _log.info("card instruction stage failed flow=%s node=%s run=%s: run ended %s/%s",
                  flow_id, key, run.get("run_id"), run.get("end_reason"), run.get("stop_code"))
        run_reads.instruction_stage_failed(flow_id, row["run_id"], key, attempt_id)
        _assigned_instruction_failed(flow_id, attempt_id, row["run_id"], key)   # its assignment failed
        return
    if question_wait.hold(flow_id, run, node, asked_by_instruction=True):
        return                                  # its questions are answered first
    if action_guard.blocks(flow_id, run, key, "instruction"):
        return                                  # v02gui.0015 T3: answered before its end, the action not taken
    doc_id = written_instruction(flow_id, node, row)
    if doc_id is None:
        _log.info("card instruction stage failed flow=%s node=%s run=%s: no instruction written",
                  flow_id, key, run.get("run_id"))
        run_reads.instruction_stage_failed(flow_id, row["run_id"], key, attempt_id)
        _assigned_instruction_failed(flow_id, attempt_id, row["run_id"], key)
        return
    if review_instruction(flow_id, node, doc_id, issuer, row["run_id"], attempt_id, run=run):
        return
    jobs: list = []
    with run_reads.attempt_hold(row["run_id"], key, attempt_id, "instruction_approval") as owned:
        if not owned:
            return
        # (T-2 rework): no card approval takes an instruction whose automatic approval failed any
        # more — the stage stays (a system error of the instruction stage, retried by ``_reconcile_instruction``)
        if approve_instruction(flow_id, node, doc_id, issuer, attempt_id=attempt_id) is True:
            run_reads.start_result_stage(flow_id, row["run_id"], key, doc_id, issuer, attempt_id, defer=jobs)
    for job in jobs:                                # the result stage's AI start, after the hold
        job()


def continue_instruction_after_answers(flow_id: str, run: dict, node: dict, row: dict) -> None:
    """(T-A1): the instruction stage's AI run ``run`` asked questions and every one is answered now
    (``question_wait._answered``, or none left open at its end): the stage goes on without judging the ended run again.

    - (a) it ended on its own and the card's instruction is written (``written_instruction``): the instruction's review,
      or its automatic approval and the result stage's start — as the reconciliation takes them (``person_hold``: an idle
      run taken too, ``start_result_stage`` ``idle_ok``), so a run judged idle meanwhile does not refuse it;
    - (b) nothing written, or it ended asking (``question_pending``: what it wrote never read the answers, so it is never
      approved): the instruction AI writes again on the same attempt (``retry_instruction_stage``, once per asking run:
      a second call for the same answers finds that run no longer the attempt's latest execution) — into the stage's
      instruction document when there is one (edit), else a new one. No new attempt.

    Both only while ``run`` is still the stage's run to go on from (``question_reads.instruction_continuation_due``: its
    execution the attempt's latest, none requested / running since, its questions all answered), judged first and again
    under each step's own hold (``_answered_hold``): an earlier run's answers told again after a later run of the stage
    was requested — that one perhaps written partly and asking in turn — approve, review and request nothing, and the
    later run's questions are still waited on."""
    key, issuer = node["node_key"], run.get("issued_to") or ""
    attempt_id = run_reads.attempt_of_ai_run(run)
    run_id, asker = row["run_id"], run.get("run_id")
    if not question_reads.instruction_continuation_due(run_id, key, asker):
        _log.info("card instruction stage not continued flow=%s node=%s run=%s: not the stage's latest run, or asking",
                  flow_id, key, asker)
        return
    if action_guard.blocks(flow_id, run, key, "instruction"):
        return                                  # v02gui.0015 T3: the answers require a new attempt, none was opened
    doc_id = written_instruction(flow_id, node, row) if ended_cleanly(run) else None
    if doc_id is None:
        _log.info("card instruction stage written again flow=%s node=%s run=%s: answered, %s",
                  flow_id, key, asker, run.get("stop_code") or "no instruction written")
        jobs: list = []
        with _answered_hold(flow_id, run_id, key, attempt_id, "instruction_retry", asker) as owned:
            if not owned:
                return
            question_reads.retry_instruction_stage(flow_id, run_id, key, issuer, asker,
                                           instruction_target(flow_id, node, row), attempt_id, defer=jobs)
        for job in jobs:                            # the instruction stage's AI start, after the hold
            job()
        return
    if review_instruction(flow_id, node, doc_id, issuer, run_id, attempt_id,
                          hold=_answered_hold(flow_id, run_id, key, attempt_id, "answered_instruction_review_start",
                                              asker)):
        return
    _reconciled_result_stage(flow_id, run_id, key, node, doc_id, issuer, attempt_id,
                             hold=_answered_hold(flow_id, run_id, key, attempt_id, "answered_instruction_approval",
                                                 asker))


@contextlib.contextmanager
def _answered_hold(flow_id: str, run_id: str, key: str, attempt_id: Optional[str], operation: str,
                   asker_ai_run_id: Optional[str]):
    """0111 T-A1: ``run_reads.person_hold`` (an idle run taken too) with the answered continuation judged again under it
    (``question_reads.instruction_continuation_due``), so the step and its judgement share the Stop gate's hold. Yields whether
    the step may go on; a run no longer the stage's latest is no refusal of the attempt and records nothing."""
    with run_reads.person_hold(flow_id, run_id, key, attempt_id, operation) as owned:
        yield bool(owned) and question_reads.instruction_continuation_due(run_id, key, asker_ai_run_id)


def instruction_target(flow_id: str, node: dict, row: dict) -> Optional[str]:
    """T-A1: the instruction document an instruction stage written again edits — the one the stage recorded, its
    instruction line's document, or the latest instruction the node's tokens registered (a partial submission) — with
    or without a body; None: a new one is written."""
    found = settings.instruction_document(flow_id, node)
    if not found.get("doc_type"):
        return None
    candidates = [row.get("instruction_doc_id"), found.get("doc_id")]
    candidates += [d["doc_id"] for d in run_reads.registered_instructions(flow_id, row["run_id"], node["node_key"],
                                                                       found["doc_type"])]
    for doc_id in dict.fromkeys(c for c in candidates if c):
        if completion_records.document(doc_id) is not None:
            return doc_id
    return None


def written_instruction(flow_id: str, node: dict, row: dict) -> Optional[str]:
    """The card's instruction the stage wrote, when it has a body: the one the stage recorded (the line's
    document it wrote into, or the one its tokens registered), its instruction line's document, or — after a
    lost registration contact — the latest instruction the node's tokens registered."""
    found = settings.instruction_document(flow_id, node)
    if not found.get("doc_type"):
        return None
    candidates = [row.get("instruction_doc_id"), found.get("doc_id")]
    candidates += [d["doc_id"] for d in run_reads.registered_instructions(flow_id, row["run_id"], node["node_key"],
                                                                       found["doc_type"])]
    for doc_id in dict.fromkeys(c for c in candidates if c):
        if card_lines.has_body(completion_records.document(doc_id)):
            return doc_id
    return None


def _assigned_attempt(attempt_id: Optional[str]) -> bool:
    """the attempt is an assigned one (L-2); its steps are ``assigned_review``'s."""
    from flowgate.flow.card.settings.stages import assignment as sa  # noqa: PLC0415

    return bool(attempt_id) and not sa.is_legacy_attempt(attempt_id)


def _assigned_instruction_failed(flow_id: str, attempt_id: Optional[str], run_id: Optional[str] = None,
                                 key: Optional[str] = None) -> None:
    attempt_id = attempt_id or (run_reads.active_attempt_id(run_id, key) if run_id and key else None)
    if _assigned_attempt(attempt_id):
        from flowgate.flow.card.settings.review import assigned as assigned_review  # noqa: PLC0415

        assigned_review.instruction_failed(flow_id, attempt_id)


def approve_instruction(flow_id: str, node: dict, doc_id: str, actor_user_id: str, *, mark: Optional[dict] = None,
                        attempt_id: Optional[str] = None, expected_revision: Optional[int] = None):
    """Approve the card's instruction ``doc_id`` at once, with no review (``card_settings_ports.approve_instruction``):
    True when it is approved. the earlier change the earlier implementation (B-4, Q #511 o3 — the earlier implementation revision): under the server's automatic
    approval authority (``auto_approval.AUTOMATION_APPROVE_PERMISSIONS``), the issuer ``actor_user_id`` kept as the approval's
    actor. With no issuer (``issuer_missing``), or on any refusal (``approval_refused``), nothing is approved (False) and
    why is recorded (B-1). the earlier change the earlier implementation (T-2 rework): no card approval takes it any more — a system error of
    the instruction stage; the callers start the result stage only after an approval (True) and the reconciliation
    retries it. the earlier change the earlier implementation (K-6): ``expected_revision`` (the revision an assigned review
    passed) is the revision approved or none; a revision moved meanwhile approves and records nothing
    (``auto_approval.REVISION_MOVED``: the caller hands the newer submission to its own review)."""
    key = node.get("node_key")
    if not actor_user_id:
        _log.info("card instruction not approved flow=%s node=%s doc=%s: no run issuer", flow_id, key, doc_id)
        auto_approval.record_approval_wait(flow_id, key, doc_id, auto_approval.ISSUER_MISSING, stage=fields.INSTRUCTION_STAGE,
                                    mark=mark, attempt_id=attempt_id)
        return False
    doc = completion_records.document(doc_id)
    if doc is None:
        return False
    if doc.get("doc_review_status") in APPROVED:
        return True
    try:
        # (T-3): the v0.2 completion's instruction approval, by the system (no v0.1 approval)
        card_instruction.approve(doc_id, requested_by=actor_user_id, expected_revision=expected_revision)
    except card_instruction.RevisionMoved:
        _log.info("card instruction not approved flow=%s node=%s doc=%s: its revision moved", flow_id, key, doc_id)
        return auto_approval.REVISION_MOVED
    except Exception:  # noqa: BLE001 — a system error of the instruction stage (T-2): the reconciliation retries it
        _log.warning("card instruction approval refused flow=%s node=%s doc=%s", flow_id, key, doc_id, exc_info=True)
        auto_approval.record_approval_wait(flow_id, key, doc_id, auto_approval.APPROVAL_REFUSED, stage=fields.INSTRUCTION_STAGE,
                                    mark=mark, attempt_id=attempt_id)
        return False
    auto_approval.record_approval_authority(flow_id, key, doc_id, actor_user_id, stage=fields.INSTRUCTION_STAGE)
    return True


def _step_hold(flow_id: str, run_id: str, key: str, attempt_id: Optional[str], operation: str, answered: bool):
    """The hold a run-end step is judged in: at the run's end ``run_reads.attempt_hold`` (the execution's run-end hand-off
    keeps the run running); after its questions were answered (``answered``, the earlier change the earlier implementation) ``run_reads.person_hold``
    — an idle run taken too, its Stop / Time Machine conditions judged again under the hold."""
    if answered:
        return run_reads.person_hold(flow_id, run_id, key, attempt_id, operation)
    return run_reads.attempt_hold(run_id, key, attempt_id, operation)


@contextlib.contextmanager
def _answered_result_hold(flow_id: str, run_id: str, key: str, attempt_id: Optional[str], operation: str,
                          asker_ai_run_id: str):
    """flowgate.v02.0111 T#3 (review rejection P2): ``run_reads.person_hold`` with the result writer's answered step judged
    again under it (``question_reads.result_continuation_due``: the writer's execution still its attempt's latest, nothing
    requested since) — so the same answers told twice, or told again after the review it started ended without passing,
    start no second review and approve nothing. A writer no longer the attempt's latest is no refusal and records
    nothing."""
    with run_reads.person_hold(flow_id, run_id, key, attempt_id, operation) as owned:
        yield bool(owned) and question_reads.result_continuation_due(run_id, key, asker_ai_run_id)


def _after_work(flow_id: str, run: dict, answered: bool = False) -> None:
    """The node's AI run ended: start the card's review, or approve at once. ``answered``: after the run's questions
    were answered (``question_wait._answered``), under ``_step_hold``'s ``person_hold``."""
    found = run_reads.node_of_ai_run(flow_id, run["run_id"])
    if found is None:
        question_wait.hold_without_result(flow_id, run)     # a writer with no result that asked questions
        return                                  # not a node's AI run, or no result of its own bound
    node, doc_id = found
    attempt_id = run_reads.attempt_of_ai_run(run)                                          # 
    run_now = run_reads.active_run_id(flow_id)
    resolved = attempt_id or (run_reads.active_attempt_id(run_now, node["node_key"]) if run_now else None)
    assigned = _assigned_attempt(resolved)              # not known -> the node's active attempt judges
    if assigned:
        attempt_id = resolved
    if not ended_cleanly(run):
        _log.info("card review stage skipped flow=%s node=%s run=%s: run ended %s/%s, needs intervention",
                  flow_id, node["node_key"], run.get("run_id"), run.get("end_reason"), run.get("stop_code"))
        if assigned:                            # the result assignment failed, its B-1 with its mark
            from flowgate.flow.card.settings.review import assigned as assigned_review  # noqa: PLC0415

            assigned_review.result_run_not_clean(flow_id, run_reads.active_run_id(flow_id) or "", node["node_key"],
                                                 attempt_id, doc_id, run_not_clean(run))
            return
        auto_approval.record_approval_wait(flow_id, node["node_key"], doc_id, run_not_clean(run), attempt_id=attempt_id)
        return                                  # stopped or failed: needs_intervention (0119 T-2), no person's approval
    run_id = run_reads.active_run_id(flow_id)
    if run_id is None:
        return
    if question_wait.hold(flow_id, run, node):
        return                                  # its questions are answered first
    if action_guard.blocks(flow_id, run, node["node_key"], "work"):
        return                                  # v02gui.0015 T3: no review, no automatic approval until a new attempt
    if assigned:                                # (L-2): the result's review assignment
        from flowgate.flow.card.settings.review import assigned as assigned_review  # noqa: PLC0415

        assigned_review.after_result_work(flow_id, run_id, node, doc_id, attempt_id,
                                          assigned_review._ai_author(run, doc_id),
                                          assigned_review.HELD if answered else assigned_review.AUTO)
        return
    stored = repository.values(flow_id, node["node_key"])
    step = fields.after_result(fields.card_kind(node.get("node_type"), node.get("doc_type")), stored)
    if step == fields.REVIEW:
        _start_result_review(flow_id, run_id, node, doc_id, stored, run.get("issued_to") or "", run.get("provider_id"),
                             attempt_id, hold=_answered_result_hold(flow_id, run_id, node["node_key"], attempt_id,
                                                                    "review_start", run["run_id"]) if answered else None,
                             writer_first=answered)
    elif step == fields.APPROVE:
        if answered and fields.answer_rework_active():
            # F57 ⓪ rule 1 (0057 0001-R 4.3.1, Q-1): a card with no review — the writer that asked works again with the
            # answers first (one rework hop, no review round); that loop's end approves (``_after_review``)
            _start_result_review(flow_id, run_id, node, doc_id, stored, run.get("issued_to") or "",
                                 run.get("provider_id"), attempt_id,
                                 hold=_answered_result_hold(flow_id, run_id, node["node_key"], attempt_id, "review_start",
                                                            run["run_id"]), rework_only=True, writer_first=True)
            return
        with (_answered_result_hold(flow_id, run_id, node["node_key"], attempt_id, "result_approval", run["run_id"])
              if answered else _step_hold(flow_id, run_id, node["node_key"], attempt_id, "result_approval",
                                          False)) as owned:
            if owned:
                auto_approval.approve(flow_id, doc_id, run.get("issued_to") or "", auto_approval.AUTOMATION,
                               node_key=node["node_key"], attempt_id=attempt_id, author=auto_approval.AUTHOR_AI)


def run_not_clean(run: dict) -> str:
    """B-1 ``run_not_clean:<stop code, else end reason>`` of an AI run that did not end on its own."""
    return auto_approval.RUN_NOT_CLEAN + str(run.get("stop_code") or run.get("end_reason") or "unknown")


def _start_result_review(flow_id: str, run_id: str, node: dict, doc_id: str, stored: dict, issuer: str,
                         provider_id: Optional[str], attempt_id: Optional[str], hold=None, rework_only: bool = False,
                         writer_first: bool = False) -> None:
    """The card's review loop of its AI result, for ``attempt_id``. With no reviewer or rework AI, or a refused start,
    nothing reviews it and ``review_not_started`` is recorded (B-1). ``hold``: the context the start is judged in (the
    B-3 reconciliation's), else ``attempt_owns``. ``rework_only`` (F57 ⓪ rule 1): a card with no review — the writer's answer
    rework loop (``fields.answer_rework_loop``), no review hop; the reviewer column falls back to the writer.
    ``writer_first`` (F57 ⓪ rule 1, after answers): the rework AI is ``provider_id`` — the AI the asking run actually ran
    on — before the card's ``run_ai`` / assignee, so the AI that asked is the one that reworks with the answers."""
    key = node["node_key"]
    project_id = run_reads.project_of(flow_id)
    reviewer = stored.get("review_ai") or auto_approval.default_reviewer(project_id)
    if writer_first:
        # F57 ⓪ rule 1 (0057 0001-R 4.3.1, Q-1): after answers the AI that asked reworks — the provider its run
        # actually ran on (a fallback AI, or the card's AI before a change of assignment), not the card's set-up
        reworker = provider_id or stored.get("run_ai") or node.get("assignee_provider_id")
    else:
        reworker = stored.get("run_ai") or node.get("assignee_provider_id") or provider_id
    if rework_only and reworker:
        reviewer = reviewer or reworker
    if not reviewer or not reworker:
        _log.warning("card review not started flow=%s node=%s: no reviewer or rework AI", flow_id, key)
        auto_approval.record_approval_wait(flow_id, key, doc_id, auto_approval.REVIEW_NOT_STARTED, attempt_id=attempt_id)
        return
    loop = (fields.answer_rework_loop(stored, reworker=reworker, reviewer=reviewer) if rework_only
            else fields.review_loop(stored, reviewer=reviewer, reworker=reworker))
    criteria = loop["review_criteria"]

    def start():
        return auto_approval.start_review_loop(project_id, flow_id, doc_id, issuer, loop,
                                        lambda last: fields.review_basis_note(criteria, last), key, attempt_id=attempt_id)

    if hold is None:
        if not run_reads.attempt_owns(run_id, key, attempt_id, "review_start"):
            return
        started = start()
    else:
        with hold as owned:
            if not owned:
                return
            with run_reads.explicit_request():     # Q439: an idle run (waiting for the approval) takes it back to running
                started = start()
    if started is None:
        auto_approval.record_approval_wait(flow_id, key, doc_id, auto_approval.REVIEW_NOT_STARTED, attempt_id=attempt_id)


def _after_review(flow_id: str, run: dict, answered: bool = False) -> None:
    """A review loop on a node's result ended: a passed result is approved. ``answered``: after the loop's questions
    were answered (``question_wait._answered``), under ``_step_hold``'s ``person_hold`` (the result stage ``idle_ok``)."""
    doc_id = run.get("doc_ref")
    ref = run_steps.assignment_of_exec(run.get("graph_exec_id"))
    if ref is not None and ref[1] in ("result_review", "instruction_review") and _assigned_attempt(ref[0]):
        from flowgate.flow.card.settings.review import assigned as assigned_review  # noqa: PLC0415

        assigned_review.after_loop_end(flow_id, run, ref, answered)      # (L-2)
        return
    from flowgate.flow.card.settings.review import exhaustion as review_exhaustion

    instruction = run_reads.instruction_node_of_document(flow_id, doc_id)
    if instruction is not None:
        node, row = instruction
        loop = run_reads.review_loop_row(run["run_id"]) or run.get("document_review_loop") or {}
        exhausted = review_exhaustion.eligible(flow_id, node, loop)
        if loop.get("stop_reason") != PASSED and not exhausted:
            auto_approval.record_approval_wait(flow_id, node["node_key"], doc_id, not_passed(loop),
                                        stage=fields.INSTRUCTION_STAGE)
            return
        if question_wait.hold(flow_id, run, node, asked_by_instruction=True):
            return
        jobs: list = []
        with _step_hold(flow_id, row["run_id"], node["node_key"], run_reads.attempt_of_ai_run(run),
                        "instruction_review_approval", answered) as owned:
            if not owned:
                return
            decision = None
            if exhausted:
                decision = flow_access.with_flow_guard(flow_id, lambda: review_exhaustion.remember(
                    row["run_id"], node["node_key"], run_reads.attempt_of_ai_run(run), fields.INSTRUCTION_STAGE,
                    {**loop, "run_id": run["run_id"]}, completion_records.document(doc_id)))
            # T-2 rework: a failed automatic approval keeps the instruction stage (a system error, retried)
            if approve_instruction(flow_id, node, doc_id, run.get("issued_to") or "",
                                   attempt_id=run_reads.attempt_of_ai_run(run),
                                   expected_revision=decision["revision_no"] if decision else None) is True:
                if decision:
                    review_exhaustion.approved(flow_id, row["run_id"], decision)
                run_reads.start_result_stage(flow_id, row["run_id"], node["node_key"], doc_id,
                                          run.get("issued_to") or "", run_reads.attempt_of_ai_run(run), defer=jobs,
                                          idle_ok=answered)
        for job in jobs:
            job()
        return
    node = run_reads.node_of_result(flow_id, doc_id)
    if node is None:
        _take_over_submission(flow_id, run)     # WP-4: a person's newer submission made while it worked
        return
    loop = run_reads.review_loop_row(run["run_id"]) or run.get("document_review_loop") or {}
    person = run_reads.person_plan_reviewed(flow_id, node)
    attempt_id = run_reads.attempt_of_ai_run(run)
    exhausted = not person and review_exhaustion.eligible(flow_id, node, loop)
    if loop.get("stop_reason") != PASSED and not exhausted:
        if not person:                          # B-1: an AI card's review that ended without passing (H1)
            auto_approval.record_approval_wait(flow_id, node["node_key"], doc_id, not_passed(loop), attempt_id=attempt_id)
        _take_over_submission(flow_id, run)     # WP-4: likewise (a person's revision made in place)
        return                                  # hold, count spent, stalled, failure: needs_intervention (0119 T-2)
    run_id = run_reads.active_run_id(flow_id)
    if run_id is None:
        return
    if person and not run_reads.submission_passed(doc_id):
        _take_over_submission(flow_id, run)     # WP-4: the pass answers an older revision; the current one waits
        return
    if question_wait.hold(flow_id, run, node):
        return                                  # its questions are answered first
    # the review execution's attempt must still work on the node; the approval commits under the Stop gate.
    # (B-4): an AI card's under the system's authority, a person's work plan under the issuer's.
    with _step_hold(flow_id, run_id, node["node_key"], attempt_id, "review_approval", answered) as owned:
        if owned:
            decision = None
            if exhausted:
                decision = flow_access.with_flow_guard(flow_id, lambda: review_exhaustion.remember(
                    run_id, node["node_key"], attempt_id, fields.RESULT_STAGE,
                    {**loop, "run_id": run["run_id"]}, completion_records.document(doc_id)))
            done = auto_approval.approve(flow_id, doc_id, run.get("issued_to") or "",
                                  _person_authority(node) if person else auto_approval.AUTOMATION,
                                  node_key=node["node_key"], attempt_id=attempt_id,
                                  expected_revision=decision["revision_no"] if decision else None,
                                  author=PERSON_AUTHOR if person else auto_approval.AUTHOR_AI)
            if done is True and decision:
                review_exhaustion.approved(flow_id, run_id, decision)


def not_passed(loop: dict) -> str:
    """B-1 ``review_not_passed:<stop reason>`` of an ended loop, or ``review_result_unknown`` when it tells none."""
    reason = loop.get("stop_reason")
    return auto_approval.REVIEW_NOT_PASSED + str(reason) if reason else auto_approval.REVIEW_RESULT_UNKNOWN


def review_running(_flow_id: str, _node_key: str, doc_id: Optional[str]) -> bool:
    """The current attempt's latest loop, or a loop with owner evidence, still works."""
    return run_reads.running_review_loop(_flow_id, _node_key, doc_id) is not None


def ai_working(flow_id: str, node_key: str, doc_id: Optional[str]) -> bool:
    """``card_settings_ports.ai_working`` handler: the node's own AI run has not ended yet (it still
    holds the Flow's group AI lease), the card's review loop works on its result ``doc_id``, or this stage is
    about to follow the node's run that just released the lease (``on_run_ending``)."""
    return (_handoff_pending(flow_id, node_key) or run_reads.node_ai_run_active(flow_id, node_key)
            or review_running(flow_id, node_key, doc_id))


# ── a person's work plan ───────────────────────────

PERSON_HANDOFF = "person:"                      # the hand-off mark of a person's result: "person:<its document>"


def person_result(flow_id: str, node: dict, doc_id: str):
    """``card_settings_ports.person_result`` handler (0083 WP-4), inside the result binder's Flow guard before its
    settlement: a result of ``node`` was submitted, revised or put back in review. A work plan card a person writes
    whose run may take the step marks the node as worked on and answers the job that follows it after the commit
    (``follow_person_result``, for the attempt bound now); anything else None (an AI card follows its AI run's end, a
    person's run / test card waits for a person's approval)."""
    key = node.get("node_key")
    if not key or not doc_id or not repository.available():
        return None
    from flowgate.flow.card.settings.stages import manual as manual_stage, assignment as sa  # noqa: PLC0415

    if sa.enabled() and sa.role_card(node):     # (L-2): every role card's person result stage
        job = manual_stage.person_result(flow_id, node, doc_id)
        if job != sa.LEGACY:
            return job
    # (P1): a person's run / test / plan result of a pre-feature attempt — not the plan alone
    if settings.uses_ai(flow_id, node):
        return None                             # an AI card follows its AI run's end
    if fields.after_result(_kind(node), repository.values(flow_id, key)) is None:
        return None                             # no result stage (requirement, check): nothing follows
    run = run_reads.active_run(flow_id)
    if run is None or not run_reads.person_stage_open(flow_id, run):
        return None                             # stopped, stopping, a Time Machine operation: a person decides
    return _person_job(flow_id, run["run_id"], key, doc_id, run_reads.active_attempt_id(run["run_id"], key))


def _kind(node: dict) -> Optional[str]:
    return fields.card_kind(node.get("node_type"), node.get("doc_type"))


def _person_authority(node: dict) -> Optional[str]:
    """(P1): the authority a person's result is completed under — a work plan keeps the run
    issuer's own (0083 WP-4: None, ``issuer_lacks_approve`` without it); a run / test card the server's automatic
    authority (``auto_approval.AUTOMATION``), as its assigned attempt's (``assigned_review.approve_for``). Never the author's."""
    return None if _kind(node) == fields.PLAN else auto_approval.AUTOMATION


def _person_job(flow_id: str, run_id: str, node_key: str, doc_id: str, attempt_id: Optional[str]):
    """The node is marked as worked on ('s ``_handoffs``, owner ``person:<doc>``) and the step that follows the
    submission ``doc_id`` for ``attempt_id`` is answered."""
    with _handoff_lock:
        _handoffs[(flow_id, node_key)] = (PERSON_HANDOFF + doc_id, time.monotonic() + STAGE_HANDOFF_TTL_SEC)
    return lambda: follow_person_result(flow_id, run_id, node_key, doc_id, attempt_id)


def _take_over_submission(flow_id: str, run: dict) -> None:
    """WP-4: a review loop of a person's work plan ended (``_after_review``) while the plan was submitted again — a
    new revision, or the same document revised in place — which no loop took then (one loop at a time). That current
    submission now takes its own review through the same post-commit step (``follow_person_result``), for the attempt the
    ended review's execution was made for: a Stop, a Time Machine operation or an attempt invalidated since takes nothing
    over (the step's guards and ``run_reads.person_hold``), and a submission a verdict already answers starts nothing."""
    attempt_id = run_reads.attempt_of_ai_run(run)
    found = run_reads.attempt_node(attempt_id)
    if found is None:
        return
    run_id, key = found
    node = run_reads.node_of_key(flow_id, key)
    if node is None or not run_reads.person_plan_reviewed(flow_id, node):
        return                                  # an AI card's loop: what it left needs intervention (0119 T-2)
    active, row = run_reads.active_run(flow_id), run_reads.node_run(run_id, key)
    if active is None or active["run_id"] != run_id or row is None or row["status"] != run_reads.REVIEW_NODE_STATUS:
        return
    doc_id = row.get("result_doc_id")
    if not doc_id or (completion_records.document(doc_id) or {}).get("doc_review_status") in APPROVED:
        return
    if run_reads.review_loop_active(doc_id) or run_reads.submission_judged(doc_id):
        return                                  # another loop works on it, or a verdict answers it
    _person_job(flow_id, run_id, key, doc_id, attempt_id)()


def follow_person_result(flow_id: str, run_id: str, node_key: str, doc_id: str, attempt_id: Optional[str]) -> None:
    """After the binder's commit (0083 WP-4): the card's review of a person's submission starts, or its automatic
    approval is made; the node's mark is then cleared whatever happened and the run judged again (running while the
    review works, else waiting for a person's approval)."""
    try:
        _follow_person_result(flow_id, run_id, node_key, doc_id, attempt_id)
    except Exception:  # noqa: BLE001 — a post-commit step: the result stays in review for a person
        _log.warning("person work plan stage failed flow=%s node=%s doc=%s", flow_id, node_key, doc_id, exc_info=True)
    finally:
        if _clear_handoffs(PERSON_HANDOFF + doc_id):
            run_reads.settle_graph_run(flow_id)


def _follow_person_result(flow_id: str, run_id: str, node_key: str, doc_id: str, attempt_id: Optional[str]) -> None:
    run = run_reads.active_run(flow_id)
    if run is None or run["run_id"] != run_id or not run_reads.person_stage_open(flow_id, run):
        return                                  # another run, stopped, stopping, a Time Machine operation
    row = run_reads.node_run(run_id, node_key)
    node = run_reads.node_of_key(flow_id, node_key)
    if row is None or node is None or row["status"] != run_reads.REVIEW_NODE_STATUS or row.get("result_doc_id") != doc_id:
        return                                  # not (any more) the node's result in review
    doc = completion_records.document(doc_id) or {}
    if doc.get("doc_review_status") in APPROVED:
        return
    stored = repository.values(flow_id, node_key)
    step = fields.after_result(_kind(node), stored)            # (P1): the card's own kind
    issuer = run_reads.run_issuer(run)
    if step == fields.REVIEW:
        _start_person_review(flow_id, run, node_key, {**doc, "doc_id": doc_id}, stored, issuer, attempt_id)
    elif step == fields.APPROVE:
        # the attempt bound must still work on the node, on a run that may take the stage, judged under the
        # Stop gate's shared hold kept until the approval — its transition, TR hook and Graph contact — is over.
        with run_reads.person_hold(flow_id, run_id, node_key, attempt_id, "result_approval") as owned:
            if owned:                           # a plan: the issuer's own authority (issuer_lacks_approve); else the system's
                auto_approval.approve(flow_id, doc_id, issuer, _person_authority(node), node_key=node_key, attempt_id=attempt_id,
                               author=PERSON_AUTHOR)


def _start_person_review(flow_id: str, run: dict, node_key: str, doc: dict, stored: dict, issuer: str,
                         attempt_id: Optional[str]) -> None:
    """One AI review of a person's submission: a loop of its own, review count 1, no rework AI (0083 WP-4)."""
    doc_id = doc["doc_id"]
    if run_reads.review_loop_active(doc_id):
        return                                  # a review works on it: one loop
    if doc.get("doc_review_status") == "rejected" or run_reads.submission_judged(doc_id):
        return                                  # not submitted again yet, or this submission has its verdict
    project_id = run_reads.project_of(flow_id)
    reviewer = stored.get("review_ai") or auto_approval.default_reviewer(project_id)
    if not reviewer:
        _log.warning("person work plan review not started flow=%s node=%s: no reviewer", flow_id, node_key)
        return
    loop = fields.review_loop({**stored, "review_count": 1}, reviewer=reviewer, reworker=None)
    criteria = loop["review_criteria"]
    # The attempt bound, the run and its Stop / Time Machine conditions judged under the Stop gate's shared hold, kept
    # while the review is requested (its own request judges the attempt again, ``execution.request_loop``).
    with run_reads.person_hold(flow_id, run["run_id"], node_key, attempt_id, "review_start") as owned:
        if not owned:
            return
        with run_reads.explicit_request():         # Q439: an idle run takes it and goes back to running
            auto_approval.start_review_loop(project_id, flow_id, doc_id, issuer, loop,
                                     lambda last: fields.review_basis_note(criteria, last), node_key,
                                     attempt_id=attempt_id)


def review_instruction(flow_id: str, node: dict, doc_id: str, actor: str, run_id: str, attempt_id=None,
                       hold=None, run: Optional[dict] = None) -> bool:
    """A configured instruction review gates the result; 0 retains existing automatic approval.

    Reuse the durable review/rework loop, with instruction-specific AI/count and rework provider.
    Missing providers, failed admission and a rejected review leave the instruction pending.
    ``hold``: the context the start is judged in — the reconciliation's ``run_reads.person_hold``
    (an idle run taken too, its Stop / Time Machine conditions judged again), the loop then requested as an explicit
    request (Q439: the idle run goes back to running) — else ``attempt_owns``.
    """
    attempt = attempt_id or run_reads.active_attempt_id(run_id, node["node_key"])
    if _assigned_attempt(attempt):              # (L-2): the written instruction's review stage
        from flowgate.flow.card.settings.review import assigned as assigned_review
        from flowgate.flow.card.settings.stages import manual as manual_stage  # noqa: PLC0415

        author = assigned_review._ai_author(run, doc_id) if run is not None else run_steps.written_by(doc_id)
        manual_stage.proceed_written_instruction(flow_id, run_id, node["node_key"], attempt, doc_id, author,
                                                 assigned_review.HELD if hold is not None else assigned_review.AUTO)
        return True
    stored = repository.values(flow_id, node["node_key"])
    test_card = fields.card_kind(node.get("node_type"), node.get("doc_type")) == fields.TEST
    count = 0 if test_card else (stored.get("instruction_review_count") or 0)     # a test card's: its brief's
    if count == 0 or (completion_records.document(doc_id) or {}).get("doc_review_status") in APPROVED:
        return False
    if hold is None and not run_reads.attempt_owns(run_id, node["node_key"], attempt_id, "instruction_review_start"):
        return True
    if run_reads.review_loop_active(doc_id):
        return True
    if ((completion_records.document(doc_id) or {}).get("doc_review_status") != "rejected"
            and run_reads.submission_judged(doc_id)):
        # A verdict already answers this submission (the same guard the result stage and the
        # person's review use): a loop that ended without its rejection -- a failed one, or a
        # stopped run -- must not be followed by a fresh review of the same revision. A
        # rejected document is still taken: its new loop starts with the rework.
        return True
    project_id = run_reads.project_of(flow_id)
    reviewer = stored.get("instruction_review_ai") or auto_approval.default_reviewer(project_id)
    reworker = fields.instruction_provider(stored) or node.get("assignee_provider_id")
    if not reviewer or not reworker:
        _log.warning("instruction review missing provider flow=%s node=%s", flow_id, node["node_key"])
        auto_approval.record_approval_wait(flow_id, node["node_key"], doc_id, auto_approval.REVIEW_NOT_STARTED,
                                    stage=fields.INSTRUCTION_STAGE)
        return True
    loop = fields.review_loop({**stored, "review_count": count}, reviewer=reviewer, reworker=reworker)
    criteria = loop["review_criteria"]

    def start():
        return auto_approval.start_review_loop(project_id, flow_id, doc_id, actor, loop,
                                        lambda last: fields.review_basis_note(criteria, last), node["node_key"],
                                        attempt_id=attempt_id)

    if hold is None:
        started = start()
    else:
        with hold as owned:
            if not owned:
                return True                     # stopped, stopping, a Time Machine operation, another attempt: recorded
            with run_reads.explicit_request():     # Q439: an idle run (waiting for a person) takes it back to running
                started = start()
    if started is None:
        auto_approval.record_approval_wait(flow_id, node["node_key"], doc_id, auto_approval.REVIEW_NOT_STARTED,
                                    stage=fields.INSTRUCTION_STAGE)
    return True


# ── a lost run-end stage (B-3, NR the earlier change) ──────────

NO_REVIEW, NEEDS_REVIEW = "none", "review"


def review_setting(flow_id: str, node_key: str, field: str = "review_count") -> Optional[str]:
    """The card's review setting as stored, not as ``fields.after_result`` reads it (that one takes a value it cannot
    read for 'none'): ``NO_REVIEW`` (no row, or the integer 0), ``NEEDS_REVIEW`` (a non-zero value of the card's own
    choices, ``flow_access.repeat_choices``: -1, 1..the configured max — the earlier change, no frozen 1, 2, 3), else
    None — unknown (a row that does not parse, a string, any other number)."""
    value = repository.stored(flow_id, node_key, field)
    if value is repository.ABSENT:
        return NO_REVIEW
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    if value == 0:
        return NO_REVIEW
    return NEEDS_REVIEW if value in flow_access.repeat_choices() else None


def reconcile(flow_id: str) -> None:
    """``card_settings_ports.reconcile_stage`` handler (B-3), on a run read and a Resume, outside every Flow guard: each AI
    node whose run-end stage was lost is followed once. Never raises (the read goes on)."""
    try:
        if not repository.available() or not run_reads.graph_owned(flow_id):
            return
        run_row = run_reads.active_run(flow_id)
        if run_row is None or not run_reads.person_stage_open(flow_id, run_row):
            return                              # stopped, stopping, a Time Machine operation: nothing is taken
        rows = run_reads.node_runs(run_row["run_id"])
    except Exception:  # noqa: BLE001 — a run read is never failed by its reconciliation
        _log.warning("card stage reconciliation failed flow=%s", flow_id, exc_info=True)
        return
    # The run-end event may have been missed while every card was waiting.
    # Reconcile outside the Flow guard, like the other deferred stage work.
    from flowgate.flow.card.settings.wait import question as question_wait
    question_wait.reconcile(flow_id)
    for row in rows:
        try:
            if action_guard.node_reason(flow_id, row) is not None:
                continue                        # v02gui.0015 T3: held until a new attempt — no lost step is taken
            if _assigned_attempt(run_reads.active_attempt_id(run_row["run_id"], row["node_key"])):
                from flowgate.flow.card.settings.review import assigned as assigned_review  # noqa: PLC0415

                assigned_review.reconcile_row(flow_id, run_row, row)       # RC-1 ~ RC-8
                continue
            if row["status"] == run_reads.REVIEW_NODE_STATUS and row.get("result_doc_id"):
                _reconcile_result(flow_id, run_row["run_id"], row)
                _reconcile_person_result(flow_id, run_row, row)          # (P1): a person's lost step
            elif row["status"] == run_reads.OPEN_NODE_STATUS and row.get("stage") == fields.INSTRUCTION_STAGE:
                _reconcile_instruction(flow_id, run_row["run_id"], row)
        except Exception:  # noqa: BLE001 — nothing taken for this node; the next read judges it again
            _log.warning("card stage reconciliation failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)


def _ai_card(flow_id: str, node_key: str) -> Optional[dict]:
    node = run_reads.node_of_key(flow_id, node_key)
    if node is None or not settings.uses_ai(flow_id, node):
        return None
    return node


def _reconcile_result(flow_id: str, run_id: str, row: dict) -> None:
    """B-3 for a node in review with a result (3.9.2 ① ~ ④)."""
    key, doc_id = row["node_key"], row["result_doc_id"]
    node = _ai_card(flow_id, key)
    if node is None or fields.after_result(fields.card_kind(node.get("node_type"), node.get("doc_type")), {}) is None:
        return                                  # a person's card, a gate, R / B: no automatic approval
    if (completion_records.document(doc_id) or {}).get("doc_review_status") in APPROVED or ai_working(flow_id, key, doc_id):
        return
    attempt_id = run_reads.active_attempt_id(run_id, key)
    if not intervention.retry_due(auto_approval.approval_waits(run_id, key, doc_id, attempt_id)):
        return                                  # T-2: needs intervention, or its system error retries are spent
    work = run_reads.result_ai_run(flow_id, run_id, key, doc_id)
    if work is None or not ended_cleanly(work) or question_reads.open_questions_of_ai_run(flow_id, work["run_id"]):
        return                                  # not its own AI result, not ended on its own, its questions wait
    issuer = work.get("issued_to") or ""

    def unknown() -> None:
        auto_approval.record_approval_wait(flow_id, key, doc_id, auto_approval.REVIEW_RESULT_UNKNOWN, attempt_id=attempt_id)

    try:
        setting = review_setting(flow_id, key)
        loops = run_reads.review_loops(doc_id)
        if setting == NO_REVIEW:
            if loops:
                return unknown()                # its review started before the card was set to 'none'
            return _reconciled_approval(flow_id, run_id, key, doc_id, issuer, attempt_id)
        if setting is None:
            return unknown()
        if not loops:                           # ③ the run end was lost before its review started: start it, never approve
            return _start_result_review(flow_id, run_id, node, doc_id, repository.values(flow_id, key), issuer,
                                        work.get("provider_id"), attempt_id,
                                        hold=run_reads.person_hold(flow_id, run_id, key, attempt_id, "reconcile_review_start"))
        latest = loops[0]
        if latest.get("current_stage") != run_reads.STOPPED_LOOP_STAGE:
            return                              # ④-b not finished
        from flowgate.flow.card.settings.review import exhaustion as review_exhaustion
        if review_exhaustion.eligible(flow_id, node, latest):
            return _reconcile_exhausted(flow_id, run_id, node, doc_id, issuer, attempt_id, latest, fields.RESULT_STAGE)
        if latest.get("stop_reason") != PASSED:
            return auto_approval.record_approval_wait(flow_id, key, doc_id, not_passed(latest), attempt_id=attempt_id)
        if not _loop_of_attempt(latest, attempt_id) or not run_reads.submission_passed(doc_id):
            return unknown()                    # ④-d an earlier attempt's pass, or a pass of an earlier revision
        if _review_asks(flow_id, latest):
            return                              # its review's questions wait (``_after_review``'s hold)
        return _reconciled_approval(flow_id, run_id, key, doc_id, issuer, attempt_id)     # ② passed
    except Exception:  # noqa: BLE001 — ④-d a read that failed: nothing is approved, nor tried again
        _log.warning("card result reconciliation failed flow=%s node=%s", flow_id, key, exc_info=True)
        unknown()


def _reconcile_exhausted(flow_id, run_id, node, doc_id, issuer, attempt_id, loop, stage):
    from flowgate.flow.card.settings.review import exhaustion as review_exhaustion
    if not _loop_of_attempt(loop, attempt_id) or _review_asks(flow_id, loop):
        return
    key = node["node_key"]
    jobs = []
    with run_reads.person_hold(flow_id, run_id, key, attempt_id, "reconcile_exhaustion") as owned:
        if not owned:
            return
        decision = flow_access.with_flow_guard(flow_id, lambda: review_exhaustion.remember(
            run_id, key, attempt_id, stage, loop, completion_records.document(doc_id)))
        if stage == fields.INSTRUCTION_STAGE:
            done = approve_instruction(flow_id, node, doc_id, issuer, attempt_id=attempt_id,
                                       expected_revision=decision["revision_no"])
        else:
            done = auto_approval.approve(flow_id, doc_id, issuer, auto_approval.AUTOMATION, node_key=key,
                                  attempt_id=attempt_id, expected_revision=decision["revision_no"], author=auto_approval.AUTHOR_AI)
        if done is True:
            review_exhaustion.approved(flow_id, run_id, decision)
            if stage == fields.INSTRUCTION_STAGE:
                run_reads.start_result_stage(flow_id, run_id, key, doc_id, issuer, attempt_id, defer=jobs, idle_ok=True)
    for job in jobs:
        job()


def _person_card(flow_id: str, node_key: str) -> Optional[dict]:
    """A card a person writes (no AI runs it) with a result stage (run / test / plan), or None."""
    node = run_reads.node_of_key(flow_id, node_key)
    if node is None or settings.uses_ai(flow_id, node) or fields.after_result(_kind(node), {}) is None:
        return None
    return node


def _reconcile_person_result(flow_id: str, run_row: dict, row: dict) -> None:
    """(rej_01M6DQW6YF0SCQ5D P1): a pre-feature attempt's person result in review whose
    post-commit step was lost — a restart between the binder's commit and its job, a job that failed — is judged again on
    a run read, as that job judges it (``follow_person_result``), and only when it has something left to do:

    - the card reviews it: no loop works on it and no verdict answers the current submission yet -> its one review; the
      current submission's pass of this attempt whose completion was lost -> its completion (``ai_review_passed``);
    - review 'none' -> its completion (``human_submitted``).

    Never while the binder's job is about to follow it (the node's mark), nor for a submission completed already, a
    rejected one (its author submits again), or one whose recorded reasons tell no retry (``retry_due``: a reason that
    needs intervention never, a system error up to its limit). The step's own guards make a repeated read start no second
    review and complete nothing twice (the completion record's key)."""
    run_id, key, doc_id = run_row["run_id"], row["node_key"], row["result_doc_id"]
    node = _person_card(flow_id, key)
    if node is None or _handoff_pending(flow_id, key):
        return
    doc = completion_records.document(doc_id) or {}
    if not doc or doc.get("doc_review_status") in APPROVED + ("rejected",):
        return
    attempt_id = run_reads.active_attempt_id(run_id, key)
    if not intervention.retry_due(auto_approval.approval_waits(run_id, key, doc_id, attempt_id)):
        return
    if run_reads.review_loop_active(doc_id):
        return                                  # its review works on it: the loop's end follows it
    step = fields.after_result(_kind(node), repository.values(flow_id, key))
    if step == fields.REVIEW and run_reads.submission_judged(doc_id):
        latest = next(iter(run_reads.review_loops(doc_id)), None)
        if latest is None or latest.get("stop_reason") != PASSED or not run_reads.submission_passed(doc_id) \
                or not _loop_of_attempt(latest, attempt_id) or _review_asks(flow_id, latest):
            return                              # answered (held, an older attempt's pass, its questions wait)
        with run_reads.person_hold(flow_id, run_id, key, attempt_id, "reconcile_person_approval") as owned:
            if owned:                           # the pass of this submission whose completion was lost
                auto_approval.approve(flow_id, doc_id, run_reads.run_issuer(run_row), _person_authority(node), node_key=key,
                               attempt_id=attempt_id, author=PERSON_AUTHOR)
        return
    if step not in (fields.REVIEW, fields.APPROVE):
        return
    _person_job(flow_id, run_id, key, doc_id, attempt_id)()


def _loop_of_attempt(loop: dict, attempt_id: Optional[str]) -> bool:
    """The loop's review run worked for ``attempt_id`` (the node's current attempt)."""
    return run_reads.attempt_of_ai_run(run_reads.ai_run_record(loop.get("run_id")) or {}) == attempt_id


def _review_asks(flow_id: str, loop: Optional[dict]) -> bool:
    """(review rejection P1): the review run of ``loop`` asked questions that are not all answered
    (an unreadable read counts as asking). Its pass waits for them as ``_after_review`` waits at the loop's end
    (``question_wait.hold``): the reconciliation approves and starts nothing, and records nothing — no approval wait —
    so the answers go on once (``question_wait._answered``, the review phase)."""
    if not loop or not loop.get("run_id"):
        return False
    return question_wait.open_questions(flow_id, loop["run_id"]) != []


def _reconciled_approval(flow_id: str, run_id: str, key: str, doc_id: str, issuer: str,
                         attempt_id: Optional[str]) -> None:
    """① / ② the automatic approval the lost run end would have made, judged as a person's stage is (an idle run waiting
    for the approval taken too, the run's Stop / Time Machine conditions judged again under the Stop gate's hold)."""
    with run_reads.person_hold(flow_id, run_id, key, attempt_id, "reconcile_approval") as owned:
        if owned:
            auto_approval.approve(flow_id, doc_id, issuer, auto_approval.AUTOMATION, node_key=key, attempt_id=attempt_id,
                           author=auto_approval.AUTHOR_AI)


def _reconcile_instruction(flow_id: str, run_id: str, row: dict) -> None:
    """B-3 for a node open in its instruction stage whose instruction AI run ended on its own and was never followed: the
    same rules on ``instruction_review_count`` (3.9.2, instruction stage)."""
    key = row["node_key"]
    node = _ai_card(flow_id, key)
    if node is None or _handoff_pending(flow_id, key) or run_reads.node_ai_run_active(flow_id, key):
        return
    work = run_reads.stage_ai_run(flow_id, run_id, key)
    attempt_id = run_reads.active_attempt_id(run_id, key)
    if work is None or not ended_cleanly(work) or run_reads.attempt_of_ai_run(work) != attempt_id:
        return                                  # still writing, failed (the stage's own failure), an old attempt's
    if question_reads.open_questions_of_ai_run(flow_id, work["run_id"]):
        return
    doc_id = written_instruction(flow_id, node, row)
    if doc_id is None:
        return
    issuer = work.get("issued_to") or ""
    if (completion_records.document(doc_id) or {}).get("doc_review_status") in APPROVED:
        # approved, and the node still in its instruction stage: the result stage's start after it was lost — not while
        # this attempt's latest review of it still waits for its questions (the answers go on from there)
        latest = next(iter(run_reads.review_loops(doc_id)), None)
        if latest is not None and _loop_of_attempt(latest, attempt_id) and _review_asks(flow_id, latest):
            return
        return _reconciled_result_stage(flow_id, run_id, key, node, doc_id, issuer, attempt_id, approve=False)
    if not intervention.retry_due(auto_approval.approval_waits(run_id, key, doc_id)) or run_reads.review_loop_active(doc_id):
        return                                  # T-2: as ``_reconcile_result`` (a system error is tried again)

    def unknown() -> None:
        auto_approval.record_approval_wait(flow_id, key, doc_id, auto_approval.REVIEW_RESULT_UNKNOWN, stage=fields.INSTRUCTION_STAGE)

    try:
        setting = (NO_REVIEW if fields.card_kind(node.get("node_type"), node.get("doc_type")) == fields.TEST
                   else review_setting(flow_id, key, "instruction_review_count"))
        loops = run_reads.review_loops(doc_id)
        if setting is None or (setting == NO_REVIEW and loops):
            return unknown()
        if setting == NEEDS_REVIEW and not loops:    # ③ starts it once (an idle run taken too), or records why not
            review_instruction(flow_id, node, doc_id, issuer, run_id, attempt_id,
                               hold=run_reads.person_hold(flow_id, run_id, key, attempt_id,
                                                       "reconcile_instruction_review_start"))
            return
        if setting == NEEDS_REVIEW:
            latest = loops[0]
            if latest.get("current_stage") != run_reads.STOPPED_LOOP_STAGE:
                return
            from flowgate.flow.card.settings.review import exhaustion as review_exhaustion
            if review_exhaustion.eligible(flow_id, node, latest):
                return _reconcile_exhausted(flow_id, run_id, node, doc_id, issuer, attempt_id, latest, fields.INSTRUCTION_STAGE)
            if latest.get("stop_reason") != PASSED:
                return auto_approval.record_approval_wait(flow_id, key, doc_id, not_passed(latest),
                                                   stage=fields.INSTRUCTION_STAGE)
            if not _loop_of_attempt(latest, attempt_id) or not run_reads.submission_passed(doc_id):
                return unknown()
            if _review_asks(flow_id, latest):
                return                          # its review's questions wait (``_after_review``'s hold)
    except Exception:  # noqa: BLE001
        _log.warning("card instruction reconciliation failed flow=%s node=%s", flow_id, key, exc_info=True)
        return unknown()
    _reconciled_result_stage(flow_id, run_id, key, node, doc_id, issuer, attempt_id)     # ① / ②


def _reconciled_result_stage(flow_id: str, run_id: str, key: str, node: dict, doc_id: str, issuer: str,
                             attempt_id: Optional[str], approve: bool = True, hold=None) -> None:
    """① / ② of the instruction stage: the instruction's automatic approval (``approve``; not again for one approved
    already) and the result stage's start, judged as ``_reconciled_approval`` judges — an idle run waiting for a person
    taken too, the run's Stop / Time Machine conditions and the current attempt judged again under the Stop gate's hold.
    The result stage's execution request takes an idle run back to running (``start_result_stage`` ``idle_ok``); its AI
    start runs after the hold. Once the node is in its result stage, the next read finds nothing to reconcile.
    ``hold``: the context it is judged in (0111 T-A1: after the stage's questions are answered, ``_answered_hold``), else
    ``run_reads.person_hold``."""
    jobs: list = []
    if hold is None:
        hold = run_reads.person_hold(flow_id, run_id, key, attempt_id, "reconcile_instruction_approval")
    with hold as owned:
        if not owned:
            return
        # T-2 rework: a failed automatic approval keeps the instruction stage (a system error, retried while
        # ``card_intervention.reasons.retry_due`` allows it); the record carries the attempt it was made for
        if approve and approve_instruction(flow_id, node, doc_id, issuer, attempt_id=attempt_id) is not True:
            return
        run_reads.start_result_stage(flow_id, run_id, key, doc_id, issuer, attempt_id, defer=jobs, idle_ok=True)
    for job in jobs:                            # the result stage's AI start, after the hold
        job()
