"""Building blocks of the card's review stage: the run-end handoff, the instruction and result reads, the approvals
and review starts, the review setting and the reads of the reconciliation.

``stage`` imports these names and exports them again, so ``stage.<name>`` keeps working; this module never imports
``stage``.
"""
from __future__ import annotations

import contextlib
import logging
import threading
import time
from typing import Optional

from flowgate.flow.card.completion import instruction as card_instruction
from flowgate.flow.card.completion import run_records as completion_records
from flowgate.flow.card.documents import lines as card_lines
from flowgate.flow.card.settings import fields
from flowgate.flow.card.settings.runtime import flow_access, run_reads, run_steps, auto_approval, question_reads
from flowgate.flow.card.settings.wait import question as question_wait
from flowgate.flow.card.settings import repository, settings

# The logger of ``stage``: the log lines of the functions moved here keep their logger name.
_log = logging.getLogger("flowgate.flow.card.settings.review.stage")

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
            instant = time.monotonic()          # marks past their time go here: a read drops none
            for left in [key for key, (_owner, deadline) in _handoffs.items() if deadline <= instant]:
                del _handoffs[left]
            _handoffs[(flow_id, node_key)] = (run["run_id"], instant + STAGE_HANDOFF_TTL_SEC)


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
    """A read only: a mark past its time counts for nothing and stays where it is."""
    with _handoff_lock:
        mark = _handoffs.get((flow_id, node_key))
        return mark is not None and mark[1] > time.monotonic()


def handoff_owned_by(run_id: str) -> bool:
    """Read ownership without consuming a stage hand-off; an expired mark owns nothing and stays where it is."""
    with _handoff_lock:
        instant = time.monotonic()
        return any(owner == run_id and deadline > instant for owner, deadline in _handoffs.values())


def _clear_handoffs(run_id: Optional[str]) -> bool:
    with _handoff_lock:
        keys = [k for k, (owner, _deadline) in _handoffs.items() if owner == run_id]
        for key in keys:
            _handoffs.pop(key, None)
    return bool(keys)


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
    retries it. ``expected_revision`` (the revision an assigned review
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
    """``run_reads.person_hold`` with the result writer's answered step judged
    again under it (``question_reads.result_continuation_due``: the writer's execution still its attempt's latest, nothing
    requested since) — so the same answers told twice, or told again after the review it started ended without passing,
    start no second review and approve nothing. A writer no longer the attempt's latest is no refusal and records
    nothing."""
    with run_reads.person_hold(flow_id, run_id, key, attempt_id, operation) as owned:
        yield bool(owned) and question_reads.result_continuation_due(run_id, key, asker_ai_run_id)


def run_not_clean(run: dict) -> str:
    """B-1 ``run_not_clean:<stop code, else end reason>`` of an AI run that did not end on its own."""
    return auto_approval.RUN_NOT_CLEAN + str(run.get("stop_code") or run.get("end_reason") or "unknown")


def _start_result_review(flow_id: str, run_id: str, node: dict, doc_id: str, stored: dict, issuer: str,
                         provider_id: Optional[str], attempt_id: Optional[str], hold=None, rework_only: bool = False,
                         writer_first: bool = False) -> None:
    """The card's review loop of its AI result, for ``attempt_id``. With no reviewer or rework AI, or a refused start,
    nothing reviews it and ``review_not_started`` is recorded (B-1). ``hold``: the context the start is judged in (the
    B-3 reconciliation's), else ``attempt_owns``. ``rework_only``: a card with no review — the writer's answer
    rework loop (``fields.answer_rework_loop``), no review hop; the reviewer column falls back to the writer.
    ``writer_first`` (after answers): the rework AI is ``provider_id`` — the AI the asking run actually ran
    on — before the card's ``run_ai`` / assignee, so the AI that asked is the one that reworks with the answers."""
    key = node["node_key"]
    project_id = run_reads.project_of(flow_id)
    reviewer = stored.get("review_ai") or auto_approval.default_reviewer(project_id)
    if writer_first:
        # after answers the AI that asked reworks — the provider its run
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
            with run_reads.explicit_request():     # An idle run (waiting for the approval) takes it back to running
                started = start()
    if started is None:
        auto_approval.record_approval_wait(flow_id, key, doc_id, auto_approval.REVIEW_NOT_STARTED, attempt_id=attempt_id)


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


def _kind(node: dict) -> Optional[str]:
    return fields.card_kind(node.get("node_type"), node.get("doc_type"))


def _person_authority(node: dict) -> Optional[str]:
    """(P1): the authority a person's result is completed under — a run / test card the server's automatic
    authority (``auto_approval.AUTOMATION``), as its assigned attempt's (``assigned_review.approve_for``). Never the author's."""
    return auto_approval.AUTOMATION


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
        with run_reads.explicit_request():         # An idle run takes it and goes back to running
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
            with run_reads.explicit_request():     # An idle run (waiting for a person) takes it back to running
                started = start()
    if started is None:
        auto_approval.record_approval_wait(flow_id, node["node_key"], doc_id, auto_approval.REVIEW_NOT_STARTED,
                                    stage=fields.INSTRUCTION_STAGE)
    return True


# ── a lost run-end stage (B-3, NR the earlier change) ──────────

NO_REVIEW, NEEDS_REVIEW = "none", "review"


def review_setting(flow_id: str, node_key: str, field: str = "review_count") -> Optional[str]:
    """The card's review setting as stored, not as ``fields.after_result`` reads it (that one takes a value it cannot
    read for 'none'): ``NO_REVIEW`` (no row, or the integer 0), ``NEEDS_REVIEW`` (a non-zero stored count,
    ``flow_access.stored_repeat_choices``: -1, 1..30, whatever the max repeat count is today), else
    None — unknown (a row that does not parse, a string, any other number)."""
    value = repository.stored(flow_id, node_key, field)
    if value is repository.ABSENT:
        return NO_REVIEW
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    if value == 0:
        return NO_REVIEW
    return NEEDS_REVIEW if value in flow_access.stored_repeat_choices() else None


def _ai_card(flow_id: str, node_key: str) -> Optional[dict]:
    node = run_reads.node_of_key(flow_id, node_key)
    if node is None or not settings.uses_ai(flow_id, node):
        return None
    return node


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
