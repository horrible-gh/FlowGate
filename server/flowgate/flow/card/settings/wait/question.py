"""The card's question wait: a Graph card whose AI asked questions goes on once they are answered.

A Graph card's AI run that registers questions (Q&A items, ``asker_ai_run_id``) and ends leaves the step that would
follow it until every question it asked has an answer (``finalize.open_questions_raised_by_run``):

- hold (``review_stage``): its instruction stage (the instruction's approval and the result stage), its result (the
  card's review or approval), its passed review loop (the approval) and its result writer that ended with no result
  (the next write) do not go on. Each question goes first to the card's review AI, then an independent enabled
  default AI, one at a time (``q_answer_invoke_service.dispatch_answer_run``, the [Request AI answer] run). Every candidate
  must differ from the question run's actual provider, including instruction/work runs and startup fallbacks.
  Without an independent responder (or known asker provider), ``mark_responder_failed`` leaves it open for a
  person's answer; no unchecked default dispatch occurs. A responder answers from documents and source and
  hands human decisions to a person through its escalate signal. A question
  has one claimed responder run; startup failures walk its independent enabled candidates once each (0111 T-A3),
  bounded by the active chain length. Unclaimed run_in_progress refusals retry after capacity frees.
  An exhausted, otherwise failed or handed-on question waits for a person's
  answer in the Q&A panel. The card of the document a question is on shows the [Q] mark (``run_service.question_nodes``).
- resume: once that run's questions are all answered — a person's answer (``on_question_answered``) or the responder
  run's end (``follow``) — the step it left goes on as it would have at the run's end. An idle Graph run is woken
  first (``question_reads.wake_graph_run``); a paused, stopping or stopped one is not, and its card waits for a person.

a chat AI's answer (the chat-only Q entry, ``card_document_edit.chat_questions``) is an AI answer
the person-answer hook skips, and the chat run is never the item's responder. It is followed at the chat run's end
instead (``follow``: the askers of the answers the run wrote, ``askers_answered_as_author``), once it released the Flow's
lease; ``chat_answer_outlook`` tells the chat what to expect without starting anything.

Nothing is stored for it: what waits is read from the questions' asker run and the node's state, so a restart loses
nothing. A responder is never started while the Flow's AI is busy (the group lease, a Graph execution: the admission
would refuse it); every run end of the Flow looks again (``follow``).

(T-A1, NR the earlier change A-1): a run that registered questions and ended before its
document was (fully) submitted ends ``exited`` with the stop code ``question_pending`` (``ended_asking``). That is a
question wait, not a failure: its instruction / work step waits as a clean end does (``_waiting``), its result writer is
one that ended with no result (``ended_without_result``), and once the questions are answered an instruction stage goes
on through ``review_stage.continue_instruction_after_answers`` (a written instruction: its approval and the result stage;
none, or the asking end: the instruction stage again on the same attempt) instead of judging the ended run again. Only
the run whose execution is still the attempt's latest waits so (``question_reads.instruction_continuation_due``): an earlier run
of the stage whose answers are told again after a later one was requested goes on with nothing.

(T-A2, NR the earlier change A-2): the wake commits the run running and leaves its guard, so a
settle in between (a run read's) may judge it idle before the step (0084 seq 8~11: the result stage refused ``run_idle``).
Every phase's step is therefore judged under ``run_reads.person_hold`` with ``idle_ok`` — the instruction stage's
(``continue_instruction_after_answers``, the earlier implementation), a passed review's approval and a result writer's review or approval
(``review_stage._after_review`` / ``_after_work`` ``answered``), a writer with no result written again
(``_retry_result``) — whose own request takes an idle run back to running. The wake still decides whether the run goes on
(a paused, stopping or stopped run is not woken). A result writer's step goes on once: only while the writer's execution is
still its attempt's latest (``question_reads.result_continuation_due``, judged here and again under the step's hold) — the same
answers told again after its review was requested (a person's and the responder's, or late after that review ended
without passing) request no second review.

0071 T6: a new_attempt answer automatically tries the existing fenced replacement,
bounded by the card's restart setting. If unavailable or exhausted, the normal
review/approval path continues; paused/stopped runs stay paused/stopped.

a loop that ended without passing (``review_count_exhausted``, …) while its questions were open
had ``assigned_review.consume_loop_verdict`` hold the verdict for the answers. Such a loop is a waiting ``review`` step
(``_verdict_held_for_answers``: its assignment still current, an AI's, no verdict), so its questions go to a responder
and the answers let the verdict be consumed — kept as the last safety net for a loop that ended so. The asking role of
a loop's question is the role of the invocation whose actual AI asked (``_asking_role``), not the loop's last hop.

(A1): the 0032 rule "the loop does not wait" is gone. A Graph loop whose AI asked stops at
the hop boundary before its next hop (``question_loop_wait.park``) and returns its run and lease; its step is the
``loop_wait`` phase here (``_waiting``: the parked wait, even though the loop row stays unstopped and the card locked),
its questions go to the card's responder through the same ``_dispatch``, and once all are answered — a person's, the
responder's or a chat AI's answer, or the run read's ``reconcile`` after a lost event / restart — ``_answered`` wakes
the run (never a paused, stopping or stopped one; a new-attempt answer may replace the attempt instead, ``action_guard``) and
``question_loop_wait.resume`` requests the loop's next execution exactly once. That middle-of-the-loop resume never
consumes the loop's verdict (the ``review`` phase is not taken for a parked run). An answer that comes between the
park and the run's own end (its execution not ended yet) never cancels the wait: ``resume`` leaves it ``waiting`` and
the run's end takes it again (``follow_parked_end``).

F57 ⓪ (0057 0001-R 4.3.1): the flow is Work → Q → Answer → Work → Review. Rule 1: once a result writer's questions are
answered, the writer works again with the answers before its review (the ``work`` phase starts the review loop with a
rework hop, ``fields.answer_rework``); a review loop's rework AI that asked reworks again on resume
(``question_loop_wait.resume``). Neither is a review round. Rule 2: an AI-side responder failure (start or answer) is no
person's wait: it goes to a responder again, another candidate first (``question_turn.retry_due`` / ``rotate``,
fast retries, then one per interval for as long as it is unanswered — never a person's by failing,
``question_turn.retry_waiting`` / ``schedule_retry``). Only "no AI other than the asker" (and
the card's unreadable set-up) goes to a person at once, with its reason (``mark_question_responder_failed``).
"""
from __future__ import annotations

import logging
import threading
from typing import Optional

from flowgate.flow.card.settings.wait import action_guard
from flowgate.flow.card.settings.runtime import run_reads, run_steps, auto_approval, question_reads
from flowgate.flow.card.settings.wait import question_loop as question_loop_wait
from flowgate.flow.card.settings.wait import question_turn
from flowgate.flow.card.settings import fields, repository

_log = logging.getLogger(__name__)

PASSED = "review_passed"
EXITED = "exited"
QUESTION_PENDING = "question_pending"
LOOP_WAIT = question_loop_wait.PHASE              # v02test.0051 the earlier implementation: a review loop parked at its hop boundary
SOURCE_REVIEW_AI = "card_review_ai"
CHAT_SCOPE = "chat"

# what a chat AI's answer means for the card that asked (``chat_answer_outlook``).
OUTLOOK_AFTER_CHAT_RUN = "resumes_after_chat_run"
OUTLOOK_OTHER_QUESTIONS = "waiting_other_questions"
OUTLOOK_RUN_NOT_RESUMABLE = "run_not_resumable"
OUTLOOK_NOT_WAITING = "not_waiting"
OUTLOOK_NOT_GRAPH = "not_graph"
OUTLOOK_UNKNOWN = "unknown"
OUTLOOK_ACTION_REQUIRED = "action_required"     # v02gui.0015 T3: answered, but the action they require was not taken

_lock = threading.RLock()


def ended_cleanly(run: dict) -> bool:
    return run.get("end_reason") == EXITED and not run.get("stop_code")


def ended_asking(run: dict) -> bool:
    """T-A1: the run exited with questions it asked still open and its document not (fully) submitted (the stop
    code ``question_pending``): a question wait, never a failure."""
    return run.get("end_reason") == EXITED and run.get("stop_code") == QUESTION_PENDING


def ended_waiting(run: dict) -> bool:
    """The run's end leaves its step to wait for its questions: a clean end, or the asking end (0111 T-A1)."""
    return ended_cleanly(run) or ended_asking(run)


def ended_without_result(run: dict) -> bool:
    """The result writer exited on its own (``write_failure`` ``no_result`` / ``question_pending`` reads the same
    end)."""
    return run.get("end_reason") == EXITED and run.get("stop_code") in (None, "", "no_output_exhausted",
                                                                         QUESTION_PENDING)


def open_questions(flow_id: str, ai_run_id: Optional[str]) -> Optional[list[dict]]:
    """The questions ``ai_run_id`` asked in the Flow that are still unanswered, oldest first; None when unreadable."""
    try:
        return question_reads.open_questions_of_ai_run(flow_id, ai_run_id)
    except Exception:  # noqa: BLE001 — unreadable: the card does not go on, nothing is dispatched
        _log.warning("card question read failed flow=%s run=%s", flow_id, ai_run_id, exc_info=True)
        return None


def hold(flow_id: str, run: dict, node: Optional[dict], *, asked_by_instruction: bool = False) -> bool:
    """At ``run``'s end: True when it asked questions still unanswered — the caller's step does not go on, and the
    first question is put to the card's responder."""
    items = open_questions(flow_id, run.get("run_id"))
    if items == []:
        return False
    _log.info("card step waits for answers flow=%s node=%s run=%s open=%s", flow_id, (node or {}).get("node_key"),
              run.get("run_id"), "unreadable" if items is None else len(items))
    if items and node is not None:
        with _lock:
            _dispatch(flow_id, node, run, items, asked_by_instruction)
    return True


def hold_without_result(flow_id: str, run: dict) -> None:
    """At the end of a node's result writer that registered no result of its own: its questions still unanswered go to
    the card's responder (the node stays open, its writer is run again once they are answered)."""
    if not ended_without_result(run):
        return
    nodes = run_reads.nodes_of_ai_run(flow_id, run.get("run_id"))
    if len(nodes) == 1:
        hold(flow_id, run, nodes[0])


def _responder(flow_id: str, node: dict, asked_by_instruction: bool,
               asker_provider_id: Optional[str] = None) -> tuple[Optional[str], str]:
    """Review AI, then independent enabled defaults, for questions from every card stage.

    An instruction/run/assignee provider is eligible only as an enabled default that
    differs from the actual asker. Instruction-stage presence never overrides review AI.
    """
    stored = repository.values(flow_id, node["node_key"])
    project_id = run_reads.project_of(flow_id)
    return question_reads.independent_question_responder(project_id, asker_provider_id, [
        (stored.get("review_ai"), SOURCE_REVIEW_AI),
        (auto_approval.default_reviewer(project_id), "default"),
    ])


def _responder_pending(item: dict) -> bool:
    """An unstarted question, including admission losing a race to another run.

    A run_in_progress refusal happens before the responder claims the item. It is
    capacity contention, not an attempted answer or a human decision. Preserve its
    diagnostic state until the next dispatch claims it; never reset a claimed run,
    retry provider exhaustion, or override an explicit hand-off to a person.
    """
    if int(item.get("answer_count") or 0):
        return False
    if not item.get("responder_state"):
        return True
    # F57 ⓪ rule 2 (0001-R 4.3.1): an AI-side responder failure (its start or its answer) goes to a responder again
    # with another candidate first (``question_turn.retry_due``: fast, then once per interval); never a person's wait.
    return question_turn.unclaimed_refusal(item) or question_turn.retry_due(item)


def responder_pending(item: dict) -> bool:
    """F57 ⓪ (0001-R 4.3.2): ``_responder_pending`` for the run's own judgement (``run_service.qa_responding_nodes``):
    an unanswered question no responder has claimed yet, or an AI-side failure due again (rule 2), which the next
    dispatch (``_dispatch`` / ``_dispatch_waiting``) puts to an AI, or one whose fast retries are spent and whose next
    try waits for its interval (``question_turn.retry_waiting``). It is the AI's turn, not a person's wait."""
    return _responder_pending(item) or question_turn.retry_waiting(item)


def _schedule_retries(flow_id: str, items: list[dict]) -> None:
    """F57 ⓪ rule 2: each spent AI-side failure of ``items`` — waiting for its interval, or already due but not put
    out yet (``question_turn.interval_phase``) — gets its interval retry timer (``question_turn.schedule_retry``), so a
    dispatch this event cannot make (the Flow's AI busy, a refused start) is tried again without another event; the
    dispatch itself goes on as before (it skips what is not due)."""
    for item in items:
        if question_turn.interval_phase(item):
            question_turn.schedule_retry(flow_id, item)


def _dispatch(flow_id: str, node: dict, run: dict, items: list[dict], asked_by_instruction: bool) -> bool:
    """Start the earliest unclaimed question's bounded independent responder chain.

    The answer service owns startup reassignment under the same item claim/lease.
    Exhaustion is marked failed on the question, never a Graph dispatch failure;
    this card stays in the T-A1 question wait and repeated follow-ups dispatch nothing.
    """
    target = next((item for item in items if _responder_pending(item)), None)
    if target is None or not target.get("anchor_doc_id") or question_reads.flow_ai_busy(flow_id):
        return False
    from flowgate.ai.roles import qa_adapter
    picks, reason, default_tail, card_class = qa_adapter.candidates(
        flow_id, node, target.get("asker_actual_provider_id") or run.get("provider_id"),
        _asking_role(run, target, asked_by_instruction))
    retry = question_turn.retry_due(target)
    if retry and picks:
        # F57 ⓪ rule 2: every independent enabled AI is a candidate, the one that failed last goes behind the others
        # (with one candidate the same AI tries again)
        from flowgate.ai.invoke.engine import review as v01_review  # noqa: PLC0415
        asker = target.get("asker_actual_provider_id") or run.get("provider_id")
        widened = v01_review.question_responder_candidates(run_reads.project_of(flow_id), asker, list(picks)) or picks
        picks = question_turn.rotate(widened, target.get("responder_requested_provider_id"))
    provider, source = picks[0] if picks else (None, None)
    try:
        if provider is None:
            question_reads.mark_question_responder_failed(target["id"], run.get("issued_to"), reason)
            return False
        if retry:
            question_turn.note_retry(target)
            _log.info("card question responder retried flow=%s node=%s item=%s after %s (attempts=%s)", flow_id,
                      node.get("node_key"), target.get("id"), target.get("responder_error_code"),
                      target.get("responder_attempts"))
        started = question_reads.ask_responder(target["anchor_doc_id"], target["id"], run.get("issued_to") or "",
                                       provider, source, default_tail=default_tail,
                                       responder_candidates=picks[1:],
                                       invocation_origin=qa_adapter.origin(flow_id, node, target, run, source,
                                                                           card_class, provider))
    except Exception:  # noqa: BLE001 — a refusal is on the item (dispatch_answer_run); a person answers it
        _log.warning("card question responder not started flow=%s node=%s item=%s", flow_id, node.get("node_key"),
                     target.get("id"), exc_info=True)
        return False
    if started is None:
        return False
    _log.info("card question responder started flow=%s node=%s item=%s responder=%s (%s) run=%s", flow_id,
              node.get("node_key"), target.get("id"), provider, source, started.get("run_id"))
    return True


def _asking_role(run: dict, target: dict, asked_by_instruction: bool) -> Optional[str]:
    """The card role that asked ``target``. the earlier change: a review loop runs its review and rework hops as one
    AI run, so the run's latest invocation (usually the last review) does not tell who asked — a rework AI's question
    would exclude the review AI, the card's natural responder. The invocation whose actual AI is the question's asker
    tells it when that names exactly one role; otherwise ``qa_adapter.asking_role`` as before."""
    from flowgate.ai.roles import qa_adapter, record_store  # noqa: PLC0415

    role = qa_adapter.asking_role(run, asked_by_instruction)
    asker = target.get("asker_actual_provider_id")
    if not run.get("document_review_loop") or not asker or not run.get("run_id"):
        return role
    try:
        records = run.get("invocations") or (record_store.by_run(run["run_id"]) if record_store.available() else [])
    except Exception:  # noqa: BLE001 — unreadable provenance: the run's own role as before
        _log.warning("card question asker role read failed run=%s", run.get("run_id"), exc_info=True)
        return role
    roles = {r.get("inv_role") for r in records
             if r.get("actual_ai_id") == asker and r.get("inv_role") in ("execution", "review")}
    return roles.pop() if len(roles) == 1 else role


def _verdict_held_for_answers(run: dict) -> bool:
    """an assigned review loop that stopped WITHOUT passing (``review_count_exhausted``, stalled,
    hold, …) still waits on its questions when ``assigned_review.consume_loop_verdict`` held its verdict for them: the
    loop's assignment is still the attempt's current review assignment, an AI's, with no verdict. Only a passed loop
    was a waiting step before, so a rework AI's question asked inside a loop that then ran out of reviews was never put
    to a responder (``_dispatch_waiting``) and a person's answer moved nothing (``_answered``): the card stopped with an
    active review assignment and no verdict (0029 Q #628)."""
    from flowgate.flow.card.settings.stages import assignment as sa  # noqa: PLC0415 — stage_assignment imports widely

    ref = run_steps.assignment_of_exec(run.get("graph_exec_id"))
    if ref is None or ref[1] not in (sa.RESULT_REVIEW, sa.INSTRUCTION_REVIEW) or sa.is_legacy_attempt(ref[0]):
        return False                            # a pre-feature loop's end never waits on questions unless it passed
    attempt_id, stage, seq = ref
    try:
        a = sa.store.read(attempt_id, stage, seq)
        latest = sa.current_review_assignment(attempt_id, stage)
    except sa.AssignmentUnreadable:
        return False
    return a is not None and latest is not None and int(latest["seq"]) == int(seq) and a["actor"] == sa.AI \
        and not a.get("verdict")


def _waiting(flow_id: str, run: dict) -> Optional[tuple[str, dict, Optional[dict]]]:
    """(phase, node, node run) of the card step ``run`` left at its end and that has not gone on since; else None."""
    run_id = run["run_id"]
    loop = run.get("document_review_loop")
    if loop:
        instruction = run_reads.instruction_node_of_document(flow_id, run.get("doc_ref"))
        node = instruction[0] if instruction else run_reads.node_of_result(flow_id, run.get("doc_ref"))
        parked, waiting = question_loop_wait.waiting_phase(flow_id, run, node)
        if parked:
            return waiting                      # v02test.0051 the earlier implementation: parked mid-loop — never the loop-end review step
        if node is None or run_reads.review_loop_active(run.get("doc_ref")):
            return None
        if loop.get("stop_reason") != PASSED and not _verdict_held_for_answers(run):
            return None
        return "review", node, None
    stage = run_reads.instruction_node_of_ai_run(flow_id, run_id)
    if stage is not None:
        if not ended_waiting(run) or run_reads.node_ai_run_active(flow_id, stage[0]["node_key"]):
            return None
        if not question_reads.instruction_continuation_due(stage[1]["run_id"], stage[0]["node_key"], run_id, answered=False):
            return None                         # T-A1: an earlier run of the stage, a later one requested since
        return "instruction", stage[0], stage[1]
    found = run_reads.node_of_ai_run(flow_id, run_id)
    if found is not None:
        node, doc_id = found
        if not ended_waiting(run) or run_reads.review_loop_active(doc_id) \
                or run_reads.node_ai_run_active(flow_id, node["node_key"]):
            return None
        run_row_id = run_reads.active_run_id(flow_id)
        if run_row_id is None or not question_reads.result_continuation_due(run_row_id, node["node_key"], run_id):
            return None                         # its review requested since (ended or not), or written again
        return "work", node, None
    found = run_reads.no_result_node_of_ai_run(flow_id, run_id)
    if found is not None and ended_without_result(run):
        return "no_result", found[0], found[1]
    return None


def _answered(flow_id: str, asker_run_id: str) -> None:
    """``asker_run_id`` got an answer: the next of its questions goes to the responder, or — all answered — the step
    it left goes on."""
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415 — review_stage imports this module

    run = run_reads.ai_run_record(asker_run_id)
    if run is None or run.get("group_id") != flow_id:
        return
    waiting = _waiting(flow_id, run)
    if waiting is None:
        return
    phase, node, row = waiting
    items = open_questions(flow_id, asker_run_id)
    if items is None:
        return
    if items:
        _schedule_retries(flow_id, items)          # F57 ⓪ rule 2: spent retries wait for their interval
        # One claimed run at a time: an attempted response that is working, or was handed to a person, stops the
        # sequence until it is answered (v0.1 responder boundaries 4 / 5). F57 ⓪ rule 2: an AI-side failure does not.
        if all(_responder_pending(item) for item in items):
            _dispatch(flow_id, node, run, items, phase == "instruction")
        return
    if action_guard.blocks(flow_id, run, node["node_key"], phase):
        # 0071 T6: replacement consumed the old step, or the run is not resumable.
        run_reads.settle_graph_run(flow_id)
        return
    if not question_reads.wake_graph_run(flow_id):
        _log.info("card step not resumed flow=%s node=%s run=%s: the Graph run does not go on", flow_id,
                  node["node_key"], asker_run_id)
        return
    _log.info("card step resumed after answers flow=%s node=%s run=%s phase=%s", flow_id, node["node_key"],
              asker_run_id, phase)
    try:
        # (T-A2): every phase's step under ``run_reads.person_hold`` with ``idle_ok`` — a run judged idle since the
        # wake (a run read's settle) takes it too, and its request takes the run back to running
        if phase == LOOP_WAIT:
            # v02test.0051 the earlier implementation: the loop goes on from its stored stage, once (``question_loop_wait.resume``)
            question_loop_wait.resume(flow_id, row)
        elif phase == "review":
            review_stage._after_review(flow_id, run, answered=True)
        elif phase == "instruction":
            # T-A1: never the ended run judged again (an asking end would fail the stage): the step goes on
            review_stage.continue_instruction_after_answers(flow_id, run, node, row)
        elif phase == "work":
            # F57 ⓪ rule 1 (0001-R 4.3.1): the result writer that asked goes back to work with the answers — the
            # card's review loop starts with a rework hop by the card's run AI (the writer), then reviews; that rework
            # is no review round (``fields.answer_rework``)
            with fields.answer_rework():
                review_stage._after_work(flow_id, run, answered=True)
        else:
            _retry_result(flow_id, run, node, row)
    finally:
        run_reads.settle_graph_run(flow_id)


def _retry_result(flow_id: str, run: dict, node: dict, row: dict) -> None:
    """(T-A2): the result writer that ended with no result writes again once its questions are answered, judged
    under ``run_reads.person_hold`` (``retry_result_stage`` ``idle_ok``); its AI start runs after the hold."""
    attempt_id, key = run_reads.attempt_of_ai_run(run), node["node_key"]
    jobs: list = []
    with run_reads.person_hold(flow_id, row["run_id"], key, attempt_id, "result_retry") as owned:
        if not owned:
            return
        question_reads.retry_result_stage(flow_id, row["run_id"], key, run.get("issued_to") or "", attempt_id, idle_ok=True,
                                  defer=jobs)
    for job in jobs:
        job()


def _dispatch_waiting(flow_id: str) -> None:
    """Every card step still waiting on questions no AI was asked yet (its responder could not start while the
    Flow's AI was busy): the earliest such question goes to its card's responder."""
    if question_reads.flow_ai_busy(flow_id) or run_reads.active_run_id(flow_id) is None:
        return
    askers: dict[str, list[dict]] = {}
    for item in open_questions_in_flow(flow_id):
        askers.setdefault(item["asker_ai_run_id"], []).append(item)
    for asker_run_id, items in askers.items():
        _schedule_retries(flow_id, items)
        if not all(_responder_pending(item) for item in items):
            continue                                    # under way, or a person's now (as in ``_answered``)
        run = run_reads.ai_run_record(asker_run_id)
        waiting = _waiting(flow_id, run) if run is not None and run.get("group_id") == flow_id else None
        if waiting is not None and _dispatch(flow_id, waiting[1], run, items, waiting[0] == "instruction"):
            return


def reconcile(flow_id: str) -> None:
    """Recover unstarted responders on normal stage reconciliation / Resume.

    Do not reset human hand-offs, real failures or claimed responders. A stopped
    or paused command never starts work merely because its state was read.
    """
    try:
        state = question_reads.graph_run_state(flow_id)
        if state is None or state[0] not in ("running", "idle") or state[1] == "stopped":
            return
        with _lock:
            _dispatch_waiting(flow_id)
            question_loop_wait.resume_answered(flow_id)     # v02test.0051 the earlier implementation: a lost answer event / restart
    except Exception:
        _log.warning("question recovery failed flow=%s", flow_id, exc_info=True)


def open_questions_in_flow(flow_id: str) -> list[dict]:
    """Every unanswered AI-asked question of the Flow, oldest first; none on a failed read."""
    try:
        return question_reads.open_ai_questions(flow_id)
    except Exception:  # noqa: BLE001 — nothing is dispatched on a failed read
        _log.warning("card question list failed flow=%s", flow_id, exc_info=True)
        return []


def follow(run: dict) -> None:
    """After any AI run of a Graph Flow ended (``review_stage.on_run_ended``): a question responder's end lets the
    card it answered for go on (or its next question go out), then questions still waiting for a responder go out."""
    flow_id = run.get("group_id")
    if not flow_id or not run.get("run_id"):
        return
    try:
        askers = set(question_reads.askers_answered_by(run["run_id"]) or ())
        if run.get("action_scope") == CHAT_SCOPE:
            # a chat AI's answers (its run is the answer row's author, never the item's
            # responder) are followed here, after the chat run released the Flow's lease, as a responder's are.
            askers |= set(question_reads.askers_answered_as_author(run["run_id"]) or ())
        with _lock:
            for asker_run_id in sorted(askers):
                _answered(flow_id, asker_run_id)
            _dispatch_waiting(flow_id)
    except Exception:  # noqa: BLE001 — the run's own end is not failed by it
        _log.warning("card question follow-up failed flow=%s run=%s", flow_id, run.get("run_id"), exc_info=True)
        return
    if askers:
        # F57 ⓪ (4.3.2 / rule 4): a responder's end may end the run's "Answering Q" — its run is judged again now, not
        # only at the next read (a card already done keeps nothing waiting that would settle it)
        try:
            run_reads.settle_graph_run(flow_id)
        except Exception:  # noqa: BLE001
            _log.warning("card question follow-up settle failed flow=%s", flow_id, exc_info=True)


def follow_parked_end(run: dict) -> None:
    """v02test.0051 the earlier implementation: a review loop run that parked for its questions has ended (``review_stage.on_run_ended``,
    after its execution's end and lease release). Answers that came while it was still finishing found its execution
    not ended and left the wait ``waiting`` (``question_loop_wait.resume``); once every question is answered the loop
    goes on now, exactly as an answer event takes it (``_answered``; the wait's CAS keeps it to once)."""
    flow_id, run_id = run.get("group_id"), run.get("run_id")
    if not flow_id or not run_id:
        return
    try:
        if not question_loop_wait.parked(run):
            return
        with _lock:
            if open_questions(flow_id, run_id) == []:
                _answered(flow_id, run_id)
    except Exception:  # noqa: BLE001 — the run's own end is not failed by it; the run read reconciles it later
        _log.warning("parked loop end follow-up failed flow=%s run=%s", flow_id, run_id, exc_info=True)


def chat_answer_outlook(flow_id: Optional[str], asker_run_id: Optional[str]) -> dict:
    """read only — what a chat AI's answer to a question ``asker_run_id`` asked means for its card.

    The card itself goes on at the chat run's end (``follow``), never here: the chat run may hold the Flow's lease now.
    ``state``: ``resumes_after_chat_run`` (all its questions answered, the run may go on), ``waiting_other_questions``
    (``open_questions`` left), ``run_not_resumable`` (the Flow's run is paused / stopping / stopped or absent: the card
    waits for a person), ``not_waiting`` (no card step waits on it: a person's question, a run still working, a step
    gone on), ``not_graph`` (not a Graph Flow) or ``unknown`` (unreadable).
    A new-attempt answer follows the same automatic continuation at chat end."""
    if not flow_id or not asker_run_id:
        return {"state": OUTLOOK_NOT_WAITING}
    try:
        if not repository.available() or not run_reads.graph_owned(flow_id):
            return {"state": OUTLOOK_NOT_GRAPH}
        run = run_reads.ai_run_record(asker_run_id)
        waiting = _waiting(flow_id, run) if run is not None and run.get("group_id") == flow_id else None
        if waiting is None:
            return {"state": OUTLOOK_NOT_WAITING}
        items = open_questions(flow_id, asker_run_id)
        if items is None:
            return {"state": OUTLOOK_UNKNOWN}
        if items:
            return {"state": OUTLOOK_OTHER_QUESTIONS, "open_questions": len(items)}
        found = question_reads.graph_run_state(flow_id)
        if found is None:
            return {"state": OUTLOOK_RUN_NOT_RESUMABLE, "run_status": None}
        status, idle_reason = found
        if status == "running" or (status == "idle" and idle_reason != "stopped"):
            return {"state": OUTLOOK_AFTER_CHAT_RUN, "run_status": status}
        return {"state": OUTLOOK_RUN_NOT_RESUMABLE, "run_status": status, "idle_reason": idle_reason}
    except Exception:  # noqa: BLE001 — the answer itself is committed; the outlook is only told
        _log.warning("chat answer outlook failed flow=%s asker=%s", flow_id, asker_run_id, exc_info=True)
        return {"state": OUTLOOK_UNKNOWN}


def on_question_answered(answer: dict) -> None:
    """``ai_run_end_hooks.on_question_answered`` handler: a person answered an AI-asked question of a Graph Flow. The
    responder AI's own answer is followed at its run's end instead (``follow``), once it released the Flow's lease."""
    flow_id, asker_run_id = answer.get("group_id"), answer.get("asker_ai_run_id")
    if answer.get("author_kind") != "human" or not flow_id or not asker_run_id:
        return
    if not repository.available() or not run_reads.graph_owned(flow_id):
        return
    try:
        with _lock:
            _answered(flow_id, asker_run_id)
    except Exception:  # noqa: BLE001 — the answer itself is committed
        _log.warning("card question resume failed flow=%s run=%s", flow_id, asker_run_id, exc_info=True)
