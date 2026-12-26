"""Review stage records of an assigned attempt: the holds and rows, the B-1 cycle reads, the chain limit, the retry
and re-request reads, the approval and the reconciliation reads.

``assigned`` imports these names and exports them again, so ``assigned.<name>`` keeps working; this module never
imports ``assigned``.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.flow.card.settings import fields, repository, test_cycle
from flowgate.flow.card.settings.review import broken as review_broken
from flowgate.flow.card.settings.review import exhaustion as review_exhaustion
from flowgate.flow.card.settings.review import judged as review_judged
from flowgate.flow.card.settings.runtime import flow_access, run_reads, run_steps, auto_approval, question_reads
from flowgate.flow.card.settings.stages import assignment as stages
from flowgate.workspace.document.repository import document_review_rounds as review_rounds

# The logger of ``assigned``: the log lines of the functions moved here keep their logger name.
_log = logging.getLogger("flowgate.flow.card.settings.review.assigned")
store = stages.store                               # reads raise ``AssignmentUnreadable`` (L-2 §2.14)
_ev = tables.graph_run_events.c
_x = tables.graph_attempt_runs.c

AUTO, HELD = "auto", "held"
TAKE_OVER_LATER, STAGE_MOVED = "take_over_later", "stage_moved"
PASSED_STOP, AUTHOR_REVISION, STOPPED = "review_passed", "awaiting_author_revision", "stopped"
APPROVED = ("approved", "wf_done")
INSTRUCTION_NOT_APPROVED, STAGE_NOT_PERSON, ASSIGNMENT_UNREADABLE = (
    "instruction_not_approved", "stage_not_person", "assignment_unreadable")


# ── holds, guards, rows ──────────────────────────────────────────────────────

def hold_of(mode: str, flow_id: str, run_id: str, key: str, attempt_id: Optional[str], operation: str):
    if mode == AUTO:
        return run_reads.attempt_hold(run_id, key, attempt_id, operation)
    return run_reads.person_hold(flow_id, run_id, key, attempt_id, operation)


def _run_jobs(jobs: list) -> None:
    while jobs:
        job = jobs.pop(0)
        try:
            job()
        except Exception:  # noqa: BLE001 — a post-commit job never fails its caller
            _log.exception("card stage post-commit job failed")


def _doc(doc_id: Optional[str]) -> Optional[dict]:
    return run_steps.document_row(doc_id)


def review_target(a: dict, row: Optional[dict]) -> Optional[str]:
    """The document a review assignment judges now: the node run's result / instruction, else its basis."""
    if row is not None:
        current = row.get("result_doc_id") if a["stage"] == stages.RESULT_REVIEW else row.get("instruction_doc_id")
        if current:
            return current
    return a.get("basis_doc_id")


def b1_stage_of(stage: str) -> str:
    """The B-1 ``stage`` of an assignment stage: the instruction's (its review included) or the result's."""
    return fields.INSTRUCTION_STAGE if stage in (stages.INSTRUCTION, stages.INSTRUCTION_REVIEW) else "result"


def _b1_stage(a: dict) -> str:
    return b1_stage_of(a["stage"])


def command_cycle(run_id: Optional[str], key: str, attempt_id: Optional[str], stage: str) -> tuple[int, int]:
    """(rework, review P1): where the recovery cycle of the attempt's review in the B-1 ``stage``
    begins — the latest explicit command re-request of it (``stages.restart_review_stage``: its ``stage_assigned`` event
    with ``rerequest_cause`` ``user_command``), as ``(that event's event_seq, the seq it opened)``; ``(0, 0)`` when no
    command requested it again (the whole attempt is one cycle, as before).

    A command's re-request is a new review of the same submission (its mark unchanged when nothing edited it), and the
    records of the cycle it ended are not this cycle's: the needs_intervention reason the command answered
    (``review_not_passed:<budget spent>``) would otherwise stop every retry of a system error that follows it
    (``review_retry_due``, ``after_verdict``), and the tries counted before it would spend this cycle's limit. The
    records and rows themselves are kept (history); only what the retries count starts again. A needs_intervention
    reason recorded *in* the cycle still stops its retries, and nothing re-requests a needs_intervention by itself — only
    the next command, which opens the next cycle."""
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415
    from flowgate.flow.graph.engine.run import events as run_events  # noqa: PLC0415

    if not run_id or not attempt_id:
        return 0, 0
    found = (0, 0)
    for row in get_store()._fetch_all(
            sa.select(_ev.event_seq, _ev.payload_json)
            .where(_ev.run_id == run_id, _ev.event_type == run_events.RUN_STATUS, _ev.cause == stages.EV_ASSIGNED)
            .order_by(_ev.event_seq)) or []:
        try:
            data = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get(stages.REREQUEST_CAUSE) != stages.USER_COMMAND:
            continue
        if data.get("node_key") != key or data.get("attempt_id") != attempt_id \
                or b1_stage_of(str(data.get("stage") or "")) != stage:
            continue
        found = (int(row["event_seq"]), int(data.get("seq") or 0))
    return found


def _cycle_waits(run_id: str, key: str, attempt_id: Optional[str], stage: str) -> list[dict]:
    """The node's B-1 payloads (``auto_approval.approval_wait_rows``, oldest first) recorded in the current recovery cycle of
    the attempt's review in ``stage`` (``command_cycle``: after its latest command re-request; all when none)."""
    floor, _seq = command_cycle(run_id, key, attempt_id, stage)
    rows = auto_approval.approval_wait_rows(run_id, key, attempt_id)
    return rows if not floor else [row for row in rows if int(row.get("event_seq") or 0) > floor]


def approval_waits_for(run_id: str, key: str, attempt_id: Optional[str], submission: Optional[dict],
                       stage: str, reason: Optional[str] = None) -> bool:
    """A B-1 of this submission (its mark) is recorded (L-2 §2.7.2: a mark-less B-1 is a pre-feature record) — in the
    current recovery cycle (``command_cycle``; the earlier implementation rework: a command's re-request records its own failures)."""
    if not submission:
        return False
    for row in _cycle_waits(run_id, key, attempt_id, stage):
        if row.get("submission_mark") == submission and row.get("stage", "result") == stage \
                and (reason is None or row.get("reason") == reason):
            return True
    return False


def review_loop_active(a: Optional[dict]) -> bool:
    """The assignment's review loop is requested or still working (L-2 ``review_loop_active``)."""
    if not a or a["actor"] != stages.AI or a["stage_state"] != stages.ACTIVE:
        return False
    loop = run_steps.loop_of_assignment(a["attempt_id"], a["stage"], a["seq"])
    return loop is None or loop.get("current_stage") != STOPPED


def _claim(flow_id: str, a: dict, verdict: str, on_claim=None) -> bool:
    """Inside a new guard: the verdict recorded once (``done``); False when another consumer did it first."""
    def body() -> bool:
        cur = store.read(a["attempt_id"], a["stage"], a["seq"])
        latest = stages.current_review_assignment(a["attempt_id"], a["stage"])
        if latest is None or int(latest["seq"]) != int(a["seq"]):
            return False                         # a late callback cannot decide a newer command's stage
        if cur is None or cur.get("verdict") or cur["stage_state"] not in (stages.ACTIVE, stages.WAITING):
            return False
        claimed = store.update_state(cur["attempt_id"], cur["stage"], cur["seq"], cur["stage_state"], stages.DONE,
                                     verdict=verdict)
        if claimed and on_claim is not None:
            on_claim()
        return claimed
    return bool(flow_access.with_flow_guard(flow_id, body))


def _context(flow_id: str, run_id: str, key: str):
    run_row = run_steps.run_by_id(run_id)
    node = run_steps.run_node_row(flow_id, run_row, key) if run_row else None
    return run_row, node


# ── the review assignment and its intent (L-2 §2.2.2) ─────────────────────────

def review_loop_request(flow_id: str, a: dict) -> dict:
    """L-2 §2.8.3: the card's loop with the assignment's reviewer, rounds and rework AI (None: no rework)."""
    try:
        stored = repository.values(flow_id, a["node_key"])
    except Exception:  # noqa: BLE001 — the loop's other values take their defaults
        stored = {}
    return fields.review_loop({**stored, "review_count": a["review_rounds"]}, reviewer=a["provider_id"],
                              reworker=a.get("rework_provider_id"))


# ── review assignments the server chained by itself, bounded ──
#
# A review assignment opened after the stage's previous one of the attempt (``cur``: ended, the document read as a new
# submission, ``stages.needs_new_submission``) gets the full review count again. Every path that opens one goes through
# ``open_review_stage_locked`` — the take-over after a loop's verdict (``take_over_submission``) and the run read's
# reconciliation (RC-3 / RC-5 / RC-6) alike. The loop's own rework is not a new submission; this
# is the safety net for what that judgement misses: such an assignment is chained by the server itself unless the
# submission it links — the document read inside the same Flow guard — is proven a person's save (``written_by``);
# chained ones (their ``stage_assigned`` event carries ``chain_cause`` ``server_chained``) are at most ``CHAIN_LIMIT`` per
# attempt and stage. At the limit no next one is opened and ``REVIEW_CHAIN_LIMIT`` is recorded for that submission once,
# its check and its write in that same guard. Not counted: the stage's first assignment, one a person's explicit step /
# full command requested again (``stages.restart_review_stage``, which never comes here; the count starts again after the
# latest one, ``command_cycle``), one whose submission ``written_by`` proves a person's, a system error's retry
# (``retry_review_stage``, bounded on its own).

CHAIN_LIMIT = 3
REVIEW_CHAIN_LIMIT = "review_chain_limit"          # intervention.reasons.REVIEW_CHAIN_LIMIT
CHAIN_LIMITED = "chain_limited"                    # ``open_review_stage_locked``: the limit refused the next assignment


def chained_rounds(run_id: Optional[str], key: str, attempt_id: Optional[str], stage: str) -> int:
    """How many review assignments of the attempt's ``stage`` the server chained by itself (their ``stage_assigned``
    event's ``chain_cause`` ``server_chained``) after the latest command re-request of that review (``command_cycle``)."""
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415
    from flowgate.flow.graph.engine.run import events as run_events  # noqa: PLC0415

    if not run_id or not attempt_id:
        return 0
    _floor, first = command_cycle(run_id, key, attempt_id, b1_stage_of(stage))
    seqs = set()
    for row in get_store()._fetch_all(
            sa.select(_ev.payload_json)
            .where(_ev.run_id == run_id, _ev.event_type == run_events.RUN_STATUS, _ev.cause == stages.EV_ASSIGNED)
            .order_by(_ev.event_seq)) or []:
        try:
            data = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get(stages.CHAIN_CAUSE) != stages.SERVER_CHAINED:
            continue
        if data.get("node_key") != key or data.get("attempt_id") != attempt_id or data.get("stage") != stage:
            continue
        if int(data.get("seq") or 0) > first:
            seqs.add(int(data["seq"]))
    return len(seqs)


def chained_by_server(cur: Optional[dict], doc: Optional[dict]) -> bool:
    """Inside the Flow guard that opens the next review assignment after ``cur``: is it one the server chains by itself?
    Yes unless the submission it links (``doc``, read in this guard) is proven a person's save — ``written_by`` of that
    very revision, never an author read before the guard. The stage's first assignment (no ``cur``) is none."""
    if cur is None or not doc:
        return False
    return run_steps.written_by(doc["doc_id"]).get("author") != "person"


def _record_chain_limit_locked(flow_id: str, run_id: str, key: str, attempt_id: str, stage: str, doc: dict,
                               ctx=None) -> None:
    """Inside the Flow guard that refused the next assignment: ``REVIEW_CHAIN_LIMIT`` of the submission ``doc`` recorded
    once. Its check and its write are this one critical section, so two refusals of the same submission at once (a
    take-over and a reconciliation) record it once. ``ctx`` (the caller's guarded step, when it has one) is kept
    current, as ``start_stage``'s own event."""
    from flowgate.flow.card.settings.runtime.auto_approval import APPROVAL_WAIT_CAUSE  # noqa: PLC0415

    run_steps.require_guard(flow_id)
    _log.warning("review chain limit reached flow=%s node=%s attempt=%s stage=%s limit=%s", flow_id, key, attempt_id,
                 stage, CHAIN_LIMIT)
    submission, b1 = stages.mark(doc), b1_stage_of(stage)
    if not submission or approval_waits_for(run_id, key, attempt_id, submission, b1, REVIEW_CHAIN_LIMIT):
        return
    run_steps.append_run_event(run_id, APPROVAL_WAIT_CAUSE, REVIEW_CHAIN_LIMIT,
                               {"node_key": key, "doc_id": doc["doc_id"], "attempt_id": attempt_id, "stage": b1,
                                "submission_mark": dict(submission)}, ctx)


# ── a review start that failed: a system error, retried ──

REVIEW_RETRY = "review_retry"


def _setting_unreadable(a: dict) -> bool:
    return a["actor"] == stages.WAIT_SETUP and a.get("actor_reason") == stages.SETTING_UNREADABLE


def _retryable(a: Optional[dict]) -> bool:
    """A review assignment whose automatic review did not start: an AI review whose start failed, or a wait on its
    setting that could not be read (still waiting)."""
    if not a or a["stage"] not in stages.REVIEW_STAGES:
        return False
    if a["actor"] == stages.AI:
        return a["stage_state"] == stages.FAILED
    return _setting_unreadable(a) and a["stage_state"] == stages.WAITING


def review_start_tries(a: dict) -> int:
    """How many times the automatic review of ``a``'s submission (its basis) was tried in its stage and did not start:
    its review assignments that failed and those that waited on a setting that could not be read. Each try is an
    assignment of its own (a retry opens the next ``seq``), so the count is the rows themselves, apart from the B-1
    records (``record_once`` keeps one per submission and reason, which counts no try). the earlier change the earlier implementation rework:
    only the rows of the current recovery cycle — from the ``seq`` the latest command re-request opened
    (``command_cycle``) — count."""
    basis = stages.basis_of(a)
    _floor, first = command_cycle(a["run_id"], a["node_key"], a["attempt_id"], _b1_stage(a))
    return sum(1 for r in store.for_node(a["run_id"], a["node_key"], a["attempt_id"])
               if r["stage"] == a["stage"] and int(r["seq"]) >= first and stages.basis_of(r) == basis
               and (r["stage_state"] == stages.FAILED or _setting_unreadable(r)))


def _stage_holds(a: dict, row: Optional[dict], doc: Optional[dict]) -> bool:
    """The node still waits on ``a``'s submission: in review with it as its result (an instruction: open in its
    instruction stage with it as its instruction), not approved."""
    if row is None or not doc or doc["doc_id"] != a.get("basis_doc_id") or doc.get("doc_review_status") in APPROVED:
        return False
    if a["stage"] == stages.RESULT_REVIEW:
        return row["status"] == "review" and row.get("result_doc_id") == doc["doc_id"]
    return (row["status"] == "open" and row.get("stage") == stages.INSTRUCTION
            and row.get("instruction_doc_id") == doc["doc_id"])


def _start_errors(a: dict) -> tuple:
    """The node's dispatch errors a failed instruction review start recorded (``_review_not_started``,
    ``stage_assignment.start_failed``)."""
    cause = str(a.get("fail_cause") or "refused")
    return ("review_not_started:" + cause, "ai_unavailable:" + cause)


# ── an explicit command's re-request of a review that spent its budget ──
#
# a card in ``needs_intervention`` whose result review loop spent its budget (its reason
# ``review_not_passed:`` retry_exhausted / review_count_exhausted / total_timeout) was moved by nothing a v0.2 screen
# sends — a step / full command was accepted and opened nothing. An explicit command now requests that review again as
# the assignment's next ``seq``, on the conditions of §5.1.2 (all of them, judged here inside the command's Flow guard);
# every other card is left as it is. The ended ``seq`` (its state, verdict and intent) is only read; nothing retries it
# automatically — only the next command requests it again.
#
# Recovery cycle (rework, review P1): the re-request begins a new recovery cycle of the card's review (``command_cycle``).
# A system error after it — ``seq + 1``'s start refused (``review_not_started``), its pass's automatic approval refused
# (``approval_refused``, ...) — is retried by the existing bounded paths (``retry_review_stage`` / ``after_verdict``, up
# to ``SYSTEM_ERROR_RETRY_LIMIT`` of this cycle): the ``review_not_passed`` record the command answered belongs to the
# cycle it ended and no longer stops them. The earlier ``seq`` rows and B-1 records stay as they are.
#
# Lock order (NR, decided here): the command already holds its Flow guard (``run_service.start_run`` /
# ``_guarded_run``), and ``retry_review_stage`` takes the node's hold (the Stop gate's shared hold, ``hold_of``) *before*
# the guard. Taking that hold here would invert the order against a Stop / Time Machine rewind that holds the gate
# exclusively and waits for the guard (a deadlock), so no hold is taken: the re-request is a compare-and-set inside the
# guard only — the latest ``seq`` read in the guard, ``restart_review_stage``'s insert-if-absent of ``seq + 1`` (a loser
# requests nothing), the ledger request in the same transaction (``ensure_intent_locked`` ->
# ``execution.request_loop_locked``, which requires the guard). Every writer of a review assignment and of a Stop writes
# inside the same Flow guard, so none interleaves. The loop's start after the commit (``_start_loop``) is fenced by the
# engine again (``execution._request_document``: ``fencing.require`` / ``fencing.guarded``, gate before guard); a
# refusal there is the existing E-42 path (``seq + 1`` failed ``start_refused:<code>`` / ``start_failed``).

REREQUEST_SAVEPOINT = "fg_command_rerequest"


def _chain_limited_after_pass(cur: dict, doc: dict, stage: str) -> bool:
    """``cur`` passed (or was approved automatically) an earlier submission, a newer one followed and the chain
    limit refused that newer one its review (``REVIEW_CHAIN_LIMIT`` recorded for the document's current submission). The
    pass answers nothing of the current submission, so an explicit command requests its review as any other wait —
    never a repair of the earlier pass's completion (``_passed_completion_due`` keeps refusing that reason)."""
    if not stages.needs_new_submission(cur, doc):
        return False                             # the pass is the current submission's: repaired, never rerun
    return approval_waits_for(cur["run_id"], cur["node_key"], cur["attempt_id"], stages.mark(doc), b1_stage_of(stage),
                              REVIEW_CHAIN_LIMIT)


def rerequest_due(flow_id: str, run_row: dict, row: dict, attempt_id: Optional[str], *,
                  idle_ok: bool = False) -> Optional[tuple]:
    """explicit reentry: (node, previous assignment, live document), or None.

    Result and instruction review waits use current settings only after an explicit command.
    Body/approval, active work, card Hold, attempt and reason guards precede a new seq.
    A lost stopped-loop callback is consumed before its replacement; a passed review is repaired,
    never rerun. Q544's unchanged revised revision guard remains in force.
    """
    from flowgate.flow.card.intervention import reasons as intervention  # noqa: PLC0415
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415

    key = row["node_key"]
    if run_row.get("status") != "running" and not (
            idle_ok and run_row.get("status") == "idle" and run_reads.person_stage_open(flow_id, run_row)):
        return None
    if row.get("status") == "review":
        stage, doc_id = stages.RESULT_REVIEW, row.get("result_doc_id")
    elif row.get("status") == "open" and row.get("stage") == stages.INSTRUCTION:
        stage, doc_id = stages.INSTRUCTION_REVIEW, row.get("instruction_doc_id")
    else:
        return None
    node = run_steps.run_node_row(flow_id, run_row, key)
    if not doc_id or node is None or node.get("node_type") == "gate" or key in run_steps.held_nodes(flow_id):
        return None
    attempt_id = attempt_id or run_reads.active_attempt_id(run_row["run_id"], key)
    if not attempt_id or stages.is_legacy_attempt(attempt_id):
        return None
    doc = _doc(doc_id)
    if not doc or not stages.card_lines.has_body(doc) or doc.get("doc_review_status") in APPROVED:
        return None                              # completion reconciliation and body gates precede any AI
    if stage == stages.RESULT_REVIEW and stages.report_rerun_due(node, row, attempt_id):
        return None      # A rejected server report is never reviewed again as it is; its test is run again
    if review_stage.ai_working(flow_id, key, doc_id) or _attempt_executing(attempt_id) or run_reads.node_running(flow_id, key):
        return None
    from flowgate.flow.card.intervention.judge import question_pending  # noqa: PLC0415
    if question_pending(flow_id, row):
        return None  # a stopped loop still owns its unanswered questions
    reason = auto_approval.approval_wait_reason(flow_id, row)
    if not intervention.command_reentry_due(reason or intervention.COMPLETION_MISSING):
        return None
    cur = stages.current_review_assignment(attempt_id, stage)
    if cur is None:
        writer = store.read(attempt_id, stages.INSTRUCTION if stage == stages.INSTRUCTION_REVIEW else stages.RESULT, 0)
        if writer is None:
            return None
        # The writer's attribution stays historical; only the next review's effective tuple is resolved.
        author = run_steps.written_by(doc_id)
        cur = {**writer, "stage": stage, "seq": 0, "author": author.get("author") or "unknown",
               "author_provider_id": author.get("provider_id"), "basis_doc_id": doc_id}
    elif cur["stage_state"] == stages.ACTIVE:
        loop = run_steps.loop_of_assignment(cur["attempt_id"], cur["stage"], cur["seq"])
        if not loop or loop.get("current_stage") != STOPPED or loop.get("stop_reason") == PASSED_STOP:
            return None                         # reconciliation consumes a durable stopped verdict first
    elif cur["stage_state"] not in (stages.DONE, stages.FAILED, stages.WAITING):
        return None
    elif cur.get("verdict") in (stages.PASSED, stages.AUTO_APPROVED) and not _chain_limited_after_pass(cur, doc, stage):
        return None                              # a passed review repairs approval/completion, never reruns AI
    if cur.get("basis_doc_id") != doc_id:
        return None
    # An unchanged command never asks/judges the same revised revision twice.
    # A known settings change is new explicit intent. Pre-the earlier implementation events have no version;
    # unknown is not version zero and must retain the original per-revision guard.
    version = stages.assigned_settings_version(cur) if cur.get("seq") else None
    if (stage == stages.RESULT_REVIEW and reason == EXHAUSTED_REASON and doc.get("doc_review_status") == REVISED
            and (version is None or repository.settings_version(flow_id, key) == version)
            and (store.asked_for_revision(stage, doc_id, int(doc.get("revision_no") or 0))
                 or run_reads.revision_reviewed(doc_id, review_rounds.round_revision(doc)))):
        return None
    return node, cur, doc


def _server_decision(a: dict, source) -> Optional[dict]:
    """The approval decision of the server recorded for ``a`` by ``source`` (``review_exhaustion``: its review count
    spent; ``review_judged``: every case judged, the verdict missing), or None."""
    return source.decision(a["run_id"], a["node_key"], a["attempt_id"], a["stage"], a["seq"])


def _auto_approval_matches(a: dict, doc: dict) -> bool:
    decision = _server_decision(a, review_exhaustion) or _server_decision(a, review_judged)
    if decision:
        return decision["doc_id"] == doc["doc_id"] and decision["revision_no"] == int(doc.get("revision_no") or 0) \
            and _same_round(review_exhaustion.round_of(decision), doc)
    return stages.basis_of(a) == stages.mark(doc)


def _same_round(reviewed_round: Optional[int], doc: dict) -> bool:
    """``doc`` is still in the review round ``reviewed_round`` (``document_review_rounds.round_revision``); None (no round
    was recorded: a decision written before rounds were) pins nothing beyond the revision."""
    return reviewed_round is None or int(reviewed_round) == review_rounds.round_revision(doc)


def _passed_completion_due(ctx, row: dict) -> Optional[dict]:
    """Explicit completion repair after bounded approval retries; a valid pass calls no AI again."""
    from flowgate.flow.card.intervention import reasons
    key = row["node_key"]
    if key in run_steps.held_nodes(ctx.flow_id) or run_reads.node_running(ctx.flow_id, key):
        return None
    stage = stages.RESULT_REVIEW if row.get("status") == "review" else stages.INSTRUCTION_REVIEW
    if row.get("status") not in ("open", "review") or (
            row["status"] == "open" and row.get("stage") != stages.INSTRUCTION):
        return None
    attempt = run_reads.active_attempt_id(ctx.run_id, key)
    if not attempt or stages.is_legacy_attempt(attempt) or _attempt_executing(attempt):
        return None
    a = stages.current_review_assignment(attempt, stage)
    if not a or a.get("verdict") not in (stages.PASSED, stages.AUTO_APPROVED):
        return None
    reason = auto_approval.approval_wait_reason(ctx.flow_id, row)
    if reason not in (None, reasons.COMPLETION_MISSING, reasons.APPROVAL_REFUSED, reasons.ISSUER_MISSING):
        return None
    doc = _doc(review_target(a, row))
    if not doc or not stages.card_lines.has_body(doc) or doc.get("doc_review_status") in APPROVED:
        return None
    if a["verdict"] == stages.PASSED:
        return a if run_reads.submission_passed(doc["doc_id"]) else None
    return a if _auto_approval_matches(a, doc) else None


def _repair_passed_completion(flow_id: str, a: dict) -> None:
    jobs: list = []
    with hold_of(HELD, flow_id, a["run_id"], a["node_key"], a["attempt_id"], "command_completion") as owned:
        if not owned:
            return
        latest = stages.current_review_assignment(a["attempt_id"], a["stage"])
        row = run_reads.node_run(a["run_id"], a["node_key"])
        if latest is None or int(latest["seq"]) != int(a["seq"]) or row is None or row.get("status") == "done":
            return
        doc = _doc(review_target(a, row))
        if not doc or not stages.card_lines.has_body(doc):
            return
        if doc.get("doc_review_status") not in APPROVED:
            passed = run_reads.passed_round(doc["doc_id"]) if a["verdict"] == stages.PASSED else None
            if a["verdict"] == stages.PASSED and passed is None:
                return
            if a["verdict"] == stages.AUTO_APPROVED and not _auto_approval_matches(a, doc):
                return
            # Explicit intent retries only the approval, under the same body/test/RBAC gates.
            if approve_for(flow_id, a, doc, HELD, int(doc.get("revision_no") or 0), passed) == MOVED:
                return
        after_approved(flow_id, a, _doc(doc["doc_id"]), HELD, jobs)
    _run_jobs(jobs)


def _attempt_executing(attempt_id: str) -> bool:
    """An execution of the attempt is requested or running (``graph_attempt_runs``, the ledger's own judgement)."""
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415

    return bool(get_store()._fetch_one(
        sa.select(_x.attempt_id).where(_x.attempt_id == attempt_id, _x.status.in_(("requested", "running"))).limit(1)))


# ── a spent review asked again by the person's step / full command ──
#
# Beside the earlier change the earlier implementation re-request above (the same command, inside its Flow guard, so it runs first): when
# that one opened ``seq + 1`` for the card, the latest result review is no longer the spent one and nothing is asked
# here; this asks what it does not admit (e.g. a spent assignment without its rework AI recorded, or a command held by
# its integrations). Lock order: this runs as a job after the command's guard and fence, and takes the node's hold
# before the Flow guard, as ``retry_review_stage`` does — never a hold inside the guard.

COMMAND_REVIEW = "command_review"
EXHAUSTED = "review_count_exhausted"
EXHAUSTED_VERDICT = stages.NOT_PASSED + EXHAUSTED                # the spent assignment's verdict (``consume_loop_verdict``)
EXHAUSTED_REASON = auto_approval.REVIEW_NOT_PASSED + EXHAUSTED      # its B-1 (``review_stage.not_passed``)
REVISED = "revised"


def _assigned_in_command(run_id: str, key: str) -> bool:
    """The command's guarded selection and post-commit recovery share one durable request boundary."""
    from flowgate.infra.db.connection import get_store
    db = get_store()
    command = db._fetch_one(
        sa.select(_ev.event_seq)
        .where(_ev.run_id == run_id, _ev.cause.in_(("user_start", "user_command", "user_resume")))
        .order_by(_ev.event_seq.desc()).limit(1))
    if not command:
        return True
    rows = db._fetch_all(
        sa.select(_ev.payload_json)
        .where(_ev.run_id == run_id, _ev.cause == stages.EV_ASSIGNED, _ev.event_seq > command["event_seq"])) or []
    return any(json.loads(r["payload_json"]).get("node_key") == key for r in rows)


MOVED = "submission_moved"                         # the reviewed submission is no longer the document's current one


def _withdraw_judged(flow_id: str, a: dict, decided: dict, stop: Optional[str] = None) -> None:
    """The server's decision ``decided`` no longer holds (a case or the source changed since): in one Flow guard the
    review ends as one that left cases to judge does — not passed, its B-1 recorded (``stop``, else what it ended on) —
    so no retry approves on the old decision and an explicit command asks the review AI again."""
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415

    loop = {"stop_reason": stop or decided.get("stop_reason") or "unknown"}

    def body() -> None:
        latest = stages.current_review_assignment(a["attempt_id"], a["stage"])
        if latest is None or int(latest["seq"]) != int(a["seq"]) or latest.get("verdict") != stages.AUTO_APPROVED:
            return                               # another consumer withdrew it, or a newer review took the stage
        if not store.update_state(a["attempt_id"], a["stage"], a["seq"], stages.DONE, stages.DONE,
                                  verdict=stages.NOT_PASSED + loop["stop_reason"]):
            return
        review_judged.withdraw(a, decided)
        run_steps.append_run_event(a["run_id"], auto_approval.APPROVAL_WAIT_CAUSE, review_stage.not_passed(loop), {
            "node_key": a["node_key"], "doc_id": decided["doc_id"], "attempt_id": a["attempt_id"],
            "stage": _b1_stage(a), "submission_mark": stages.basis_of(a)})
    flow_access.with_flow_guard(flow_id, body)


def _broken_stop(doc: dict) -> Optional[str]:
    """What a withdrawn decision leaves the card stopped on when a case of ``doc`` is broken by now, else None."""
    try:
        return review_broken.STOP if test_cycle.broken_cases(doc) else None
    except Exception:  # noqa: BLE001 — not read: the review ends on what it ended on
        _log.warning("broken cases not read doc=%s", doc.get("doc_id"), exc_info=True)
        return None


def _judged_still(flow_id: str, a: dict, doc: dict, decided: dict) -> object:
    """Right before the approval on the decision ``decided``, a retry's included: every case is still judged on the
    source as it is now and none is broken (True). Else the decision is withdrawn (``MOVED``). A source or a case
    that cannot be read approves nothing and withdraws nothing (False): its B-1 is a system error, retried. A card that
    stopped on its broken cases is approved only while every case passed."""
    try:
        if decided.get("stop_reason") == review_broken.STOP:
            if test_cycle.every_case_passed(doc):
                return True
            broken = False                       # its decision names its stop already
        else:
            broken = bool(test_cycle.broken_cases(doc))
            if not broken and test_cycle.every_case_judged(doc):
                return True
    except Exception:  # noqa: BLE001 — not measured: neither approved nor withdrawn
        _log.warning("card cases not judged again flow=%s node=%s", flow_id, a["node_key"], exc_info=True)
        auto_approval.record_approval_wait(flow_id, a["node_key"], doc["doc_id"], auto_approval.APPROVAL_REFUSED,
                                           attempt_id=a["attempt_id"], mark=stages.mark(doc))
        return False
    _withdraw_judged(flow_id, a, decided, review_broken.STOP if broken else None)
    return MOVED


def approve_for(flow_id: str, a: dict, doc: Optional[dict], mode: str, reviewed: Optional[int] = None,
                reviewed_round: Optional[int] = None):
    """The system's automatic approval of the reviewed document (result: ``auto_approval.approve`` AUTOMATION; instruction:
    ``review_stage.approve_instruction``), under ``hold_of(mode)``; a refusal is its B-1 (this submission's mark).

    K-6 / L-2 §2.8.4: only the reviewed submission is approved. ``reviewed`` (the revision the verdict answered; the
    assignment's basis when None) is judged again under the hold and handed to the approval as its expected revision,
    which the approval's own transaction checks before and after its write. A document changed since (a person's
    edit, a resubmission) is not approved: ``MOVED`` — the caller hands the newer submission to its own review.

    The review round is pinned with the revision (``document_review_rounds.round_revision``): the round the exhaustion
    decision recorded (``review_exhaustion.remember``: the round of the loop's last verdict row), the round whose cases
    were all judged (``review_judged.remember``), or ``reviewed_round``, the round of the pass row the caller read
    (``run_reads.passed_round``). It is never read again from the document
    here: a test card's scenario anchor keeps its revision while its scenario changes, so a scenario changed after the
    verdict was read is ``MOVED`` too. Without either (an approval on the assignment's basis alone) only the revision
    is pinned. Every other document's round is its revision: nothing more is pinned.

    The source is no part of a round, so an approval on the judged cases measures them again here, each time it is
    tried (``_judged_still``); a decision that no longer holds is withdrawn (``MOVED``). An approval on a recorded
    decision is the server's whoever wrote the document: its cause is ``no_review_submitted``, never the writer's own
    submission."""
    from flowgate.flow.card.completion import completion  # noqa: PLC0415
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415

    if not doc:
        return False
    if doc.get("doc_review_status") in APPROVED and a["stage"] == stages.INSTRUCTION_REVIEW:
        return True
    run_row, node = _context(flow_id, a["run_id"], a["node_key"])
    if run_row is None or node is None:
        return False
    issuer = stages.issued_to_of(node, run_row)
    basis = stages.basis_of(a) or {}
    exhaustion = _server_decision(a, review_exhaustion)
    judged = None if exhaustion else _server_decision(a, review_judged)
    decided = exhaustion or judged
    if decided:
        if decided["doc_id"] != doc["doc_id"]:
            return MOVED
        reviewed = decided["revision_no"]
        reviewed_round = review_exhaustion.round_of(decided)
    expected = int(reviewed if reviewed is not None else basis.get("revision_no", doc.get("revision_no") or 0))
    with hold_of(mode, flow_id, a["run_id"], a["node_key"], a["attempt_id"],
                 "instruction_approval" if a["stage"] == stages.INSTRUCTION_REVIEW else "result_approval") as owned:
        if not owned:
            return False
        current = _doc(doc["doc_id"])
        if current is None:
            return MOVED
        if current.get("doc_review_status") in APPROVED and a["stage"] == stages.INSTRUCTION_REVIEW:
            return True
        # (T-1): a result approved before (T the earlier implementation A-4, a report taken already approved) is no
        # node completion by itself — this attempt's pass completes it — and is judged as any other result first: the
        # reviewed revision must still be the document's and the submission the one the assignment reviewed.
        if int(current.get("revision_no") or 0) != expected or not _same_round(reviewed_round, current) \
                or (a.get("author") != stages.AI and stages.needs_new_submission(a, current)):
            if judged:
                _withdraw_judged(flow_id, a, judged, _broken_stop(current))
            return MOVED
        if judged:
            still = _judged_still(flow_id, a, current, judged)
            if still is not True:
                return still
        submission = stages.mark(current)
        if a["stage"] == stages.INSTRUCTION_REVIEW:
            done = review_stage.approve_instruction(flow_id, node, current["doc_id"], issuer, mark=submission,
                                                    attempt_id=a["attempt_id"], expected_revision=expected)
        else:
            # ``issuer`` (the token recipient: a person card's assignee) is the authority's principal only; the record's
            # requested_by is the run's started_by and its author kind the assignment's (L-2: ``author``).
            done = auto_approval.approve(flow_id, current["doc_id"], issuer, auto_approval.AUTOMATION, node_key=a["node_key"],
                                  attempt_id=a["attempt_id"], mark=submission, expected_revision=expected,
                                  author=a.get("author"), expected_round=reviewed_round,
                                  cause=completion.NO_REVIEW_SUBMITTED if decided else None)
        if done is True and exhaustion:
            review_exhaustion.approved(flow_id, a["run_id"], exhaustion)
        return MOVED if done == auto_approval.REVISION_MOVED else done


def after_approved(flow_id: str, a: dict, doc: Optional[dict], mode: str, jobs: list) -> None:
    """An approved instruction's next step: the result stage (a repeated call does nothing). A result's approval moves
    the node through the binder's contact — the earlier implementation the earlier implementation A-4: a report approved before the attempt took it makes no new
    approval (no contact), so once this attempt's review passed it the binder's reconciliation moves the node."""
    if a["stage"] == stages.RESULT_REVIEW and doc and doc.get("doc_review_status") in APPROVED \
            and run_steps.taken_judged(a["run_id"], a["node_key"], a["attempt_id"], doc["doc_id"]):
        jobs.append(lambda: run_steps.reconcile_results(flow_id))
        return
    if a["stage"] != stages.INSTRUCTION_REVIEW or not doc:
        return
    if doc.get("doc_review_status") not in APPROVED:
        return              # T-2 rework: its automatic approval failed — a system error, retried (``after_verdict``)
    row = run_reads.node_run(a["run_id"], a["node_key"])
    if row is None or row["status"] != "open" or row.get("stage") != stages.INSTRUCTION:
        return
    run_row, node = _context(flow_id, a["run_id"], a["node_key"])
    if run_row is None or node is None:
        return
    with hold_of(mode, flow_id, a["run_id"], a["node_key"], a["attempt_id"], "instruction_result_stage") as owned:
        if not owned:
            return
        run_reads.start_result_stage(flow_id, a["run_id"], a["node_key"], doc["doc_id"], stages.issued_to_of(node, run_row),
                                  a["attempt_id"], defer=jobs, idle_ok=(mode == HELD))


def instruction_failed(flow_id: str, attempt_id: Optional[str], cause: str = stages.INVOKE_FAILED) -> None:
    """The instruction stage's AI failed: its assignment failed (the node's dispatch error stays the current one)."""
    if not attempt_id or stages.is_legacy_attempt(attempt_id):
        return
    ia = store.read(attempt_id, stages.INSTRUCTION, 0)
    if ia is not None and ia["actor"] == stages.AI:
        flow_access.with_flow_guard(flow_id, lambda: stages.fail(store.read(attempt_id, stages.INSTRUCTION, 0) or ia, cause))


def taken_review_pending(flow_id: str, run_id: str, key: str, doc_id: str) -> bool:
    """``card_settings_ports.result_review_pending`` (the binder, inside its guard): the node's result ``doc_id`` is a
    report approved before the node's current attempt took it (``run_steps.taken_judged``) and this attempt's result
    review of it has not passed nor approved it automatically yet — its old approval completes nothing. Anything
    that cannot be read is pending (the node waits; never completed on a judgement that is not this attempt's)."""
    try:
        from flowgate.flow.card.completion import human
        if human.result_approved(flow_id, run_id, key, doc_id):
            return False  # Explicit override; old review/assignment rows remain intact.
        attempt_id = run_reads.active_attempt_id(run_id, key)
        if not attempt_id or stages.is_legacy_attempt(attempt_id) or not run_steps.taken_judged(run_id, key, attempt_id,
                                                                                                  doc_id):
            return False
        rr = stages.current_review_assignment(attempt_id, stages.RESULT_REVIEW)
        return not (rr is not None and rr.get("basis_doc_id") == doc_id
                    and not stages.needs_new_submission(rr, _doc(doc_id))
                    and rr.get("verdict") in (stages.PASSED, stages.AUTO_APPROVED))
    except Exception:  # noqa: BLE001 — not known: the old approval completes nothing
        _log.warning("taken result review not read flow=%s node=%s", flow_id, key, exc_info=True)
        return True


def _reconcile_lost_instruction_end(flow_id: str, run_row: dict, row: dict, attempt_id: str) -> None:
    from flowgate.flow.card.settings.stages import manual as manual_stage
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415

    run_id, key = run_row["run_id"], row["node_key"]
    work = run_reads.stage_ai_run(flow_id, run_id, key)
    if work is None or not review_stage.ended_cleanly(work) or run_reads.attempt_of_ai_run(work) != attempt_id:
        return
    if question_reads.open_questions_of_ai_run(flow_id, work["run_id"]):
        return
    node = run_steps.run_node_row(flow_id, run_row, key)
    if node is None:
        return
    doc_id = review_stage.written_instruction(flow_id, node, row)
    if doc_id is None:
        return
    manual_stage.proceed_written_instruction(flow_id, run_id, key, attempt_id, doc_id, _ai_author(work, doc_id), HELD,
                                             trigger=manual_stage.RECONCILE)


def _ai_author(work: dict, doc_id: str) -> dict:
    """L-2 §2.4.3 / T §4.2: who wrote the document's current revision at an AI stage's end. The ended AI run is evidence
    only through the current revision's own write record — its (or its loop's rework) token consumed for that revision,
    with nothing written after it (``written_by``). Without a write uniquely tied to the current revision (a missing
    record, a failed read, a person's later edit, an order that cannot be told) the author is not the run's AI:
    ``unknown`` (one round, no rework) or the person the record proves."""
    found = run_steps.written_by(doc_id)
    if found.get("author") == "ai" and work.get("provider_id") and found.get("provider_id") != work.get("provider_id"):
        _log.info("written by another AI than the ended run doc=%s run=%s", doc_id, work.get("run_id"))
    return found
