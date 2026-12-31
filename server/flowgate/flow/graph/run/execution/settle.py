"""settlement and capacity refill.

Running runs launch old requested executions first, then open candidates while
running + requested is below the Flow limit. A step can refill only its saved
command targets. Scheduling order is defined in scheduling.py. Paused runs may
launch existing requests but never open nodes. Idle/stopping never launch work;
an explicit review request may promote idle to running before its admission.

Only requested/running executions keep a run working; an active attempt awaiting
a person does not occupy a slot. With no work or command candidate left, the run
becomes idle with completed/no_targets/waiting_approval/error/blocked_rejected/step_done.
Deferred propagation remains deferred until the next explicit command.

a Stop leaves the run idle with the reason ``stopped`` (``stop``); it stays so until the next command — a run read
does not judge a stopped run's reason again. A stopping run settles nothing (``stop`` finishes it). An execution's
run-end hand-off in flight keeps a running run working (``working``), so the instruction -> result and result ->
review / approval hand-offs of its last execution find it running, not idle.

an approved result whose merge is pending or in progress keeps a running / paused run working. An idle run's
integration wakes it first (``result_merge._wake``: running under the integration hold ``idle``), and a step / full /
resume command whose waiting integrations go first holds too (``result_merge.hold_command``): while a running run
holds, it opens, refills and dispatches nothing — the hold's end decides (an idle run goes idle again, a command goes
on from the state of that moment).

the idle reason ``hold`` — no execution or integration going on, no run candidate, and a run target not done is
held and pending (``hold.blocks``: it, and every target below it, waits for its release; a held node is never a run
candidate). "No run candidate" is the whole run candidates (``frontier.run_candidates``), not the current command's: a
step that ended with a candidate outside its targets waits for the next command and is not ``hold`` (nor is a
candidate opened by it — the step's boundary stays). ``idle_reason`` judges in this order, the first that holds wins: ``completed`` (completion policy),
``no_targets`` (an empty run scope), ``waiting_approval``, ``gate_publish``, ``merge_conflict``, ``error``,
``blocked_rejected``, ``hold``, ``step_done`` (a step command that opened targets ended at its boundary), else
``no_targets``. A reason a
person must act on comes before the Hold, which a person chose; a run with a held target left is never ``completed``
(the completion policy needs every target done). ``no_targets`` means nothing was there to run: an empty run scope, a
step that opened no target, or a full command with no run candidate left.

WP-2 (revision, idle reason only): ``waiting_approval`` also covers an open card a person writes (its token
issued, no dispatch failure, not an AI card) — it was ``no_targets`` before. No new idle reason value is added.

(T-A1, idle reason only): an AI card whose writer ended asking (``question_pending``) waits for its
answers and is not ``error``. No new idle reason value is added either: the run's reason is the one it would have
without that card (as an instruction stage that ended on its own and waits for its answers), and the card tells its wait
by its question mark (``run_service.question_nodes``).

While a card of source changes no card made (an edit-mode chat's work, a pull) is still to be made, no next card opens
(``source_card.pending``): the run stays running, a worker takes the card up, and its end judges the run again. While it
waits for a card of the first line someone works on, only the card it will stand in front of is held. A card
that could not be made in many tries ends the wait: the run is idle with ``error``, and the next command tries again.

(0084, idle reason only, no new value): that question wait hid the card's stop as
``no_targets`` ("실행할 카드 없음") once its responder failed. An open card whose own AI asked a question nobody has answered
yet (``_asks``) now waits for a person (``waiting_approval``), and its card shows the question mark; a card of a
pre-feature attempt whose written instruction no AI judges any more is a person's wait too (``stage_view.waits_on_person``).

a confirm gate held by its accepted decision (its Git apply / archive job not
finished: accepted, failed, recovery_required) still owns the card and prevents completion. the earlier implementation revises the
working contract: only LIVE jobs (a writer/valid lease, or accepted queued work) keep a running/paused run working.
PARKED reservations allow idle; ``gate_publish`` means parked reservations without another human wait. Human wait
priority is unchanged. Resume uses recorded command intent, never the displayed idle reason.

(T-2, the discussion seq 9 T-2): ``waiting_approval`` is split. A confirm gate open for its decision is
``waiting_confirm`` (the only person's decision of v0.2); a general card a person must act on is ``needs_intervention`` —
a card in review that nothing completes after its automatic rework (``node_approval.intervention`` kind
``needs_intervention``: count spent, hold, stall, failure, the AI's abnormal end), an open card a person writes, an
assigned stage that waits for a person, an AI question nobody answered. ``waiting_confirm`` comes first: the confirm
intake (``gate_decisions.intake``) and the approval wake (``command``) see ``waiting_confirm`` only. A card in review
whose automatic completion path failed (kind ``system_error``) is the error family (``error``), retried by the run read's
reconciliation, never a person's wait. The order is now ``completed``, ``no_targets``, ``waiting_confirm``,
``needs_intervention``, ``gate_publish``, ``merge_conflict``, ``error``, ``blocked_recovery``, ``blocked_rejected``,
``hold``, ``step_done``, ``needs_intervention`` for an unowned open review loop, else ``no_targets``.
confirmed questions in the current attempt/stage loop suppress that card's intervention and orphan
classification. With no other wait, the existing step_done/no_targets rules apply; the card retains its Q marker.
A run that went idle before stores ``waiting_approval``; it is read as
``waiting_confirm`` when a gate of the run is open for its decision, else ``needs_intervention`` (``reason_as_read``) and
the stored value is never converted — a run read writes an idle reason only when the judged one differs from the one as
read. An intervention card stops only its own descendants (a node not done propagates nothing, an AND join waits: the
``stop_path`` way); a running run goes on opening the independent branches' candidates.

(T-2 rework, review P2): a node's explicit system error is never read as a person's wait. A card
whose automatic path failed (``node_approval.intervention`` kind ``system_error``: in review, or open in its instruction
stage with its instruction's automatic approval / review failed) is the error family even where its stage assignment
also waits (``stage_waits``: an instruction review waiting on a setting that could not be read records
``review_result_unknown``) or its pre-feature instruction is unjudged; ``needs_intervention`` takes only the waits with
no system error.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.flow.graph.model.frontier import waited_for
from flowgate.flow.graph.model.graph_model import (
    JOIN_NODE_TYPE, SOURCE_CARD_PALETTE_IDS, SUBFLOW_END_NODE_TYPE, SUBFLOW_FRAME_TYPES,
)
from flowgate.flow.graph.run import run_state as engine
from flowgate.flow.graph.run.execution import scheduling

IDLE_COMPLETED, IDLE_NO_TARGETS = "completed", "no_targets"
IDLE_BLOCKED_REJECTED, IDLE_ERROR = "blocked_rejected", "error"
IDLE_WAITING_CONFIRM = "waiting_confirm"                     # T-2: a confirm gate open for its decision
IDLE_NEEDS_INTERVENTION = "needs_intervention"               # T-2: a general card a person must act on
LEGACY_WAITING_APPROVAL = "waiting_approval"                 # stored before 0119 T-2: read by ``reason_as_read``
IDLE_WAITING_APPROVAL = LEGACY_WAITING_APPROVAL              # kept name: the stored legacy value, never written now
IDLE_STOPPED = "stopped"                                     # set by a Stop only
IDLE_MERGE_CONFLICT = "merge_conflict"                       # approved results whose merge waits (conflict / failed)
IDLE_HOLD = "hold"                                           # held targets left (open key, no migration)
IDLE_STEP_DONE = "step_done"                                 # a step that opened targets ended (open key, no migration)
IDLE_GATE_PUBLISH = "gate_publish"                           # a confirm's accepted apply work unfinished
IDLE_BLOCKED_RECOVERY = "blocked_recovery"                   # a gate waits for its round split
IDLE_REASONS = (IDLE_COMPLETED, IDLE_NO_TARGETS, IDLE_WAITING_CONFIRM, IDLE_NEEDS_INTERVENTION, IDLE_BLOCKED_REJECTED,
                IDLE_ERROR, IDLE_STOPPED, IDLE_MERGE_CONFLICT, IDLE_HOLD, IDLE_STEP_DONE, IDLE_GATE_PUBLISH,
                IDLE_BLOCKED_RECOVERY)
CONFIRM_WAITS = (IDLE_WAITING_CONFIRM, LEGACY_WAITING_APPROVAL)   # a confirm wait, as stored now or before 0119 T-2
CAUSE_COMPLETED, CAUSE_IDLE, CAUSE_WORK_RESUMED = "completed", "run_idle", "work_resumed"


_log = logging.getLogger(__name__)
COMMAND_NODE_TYPE = "exec"                              # the command card (``graph_model.COMMAND_NODE_TYPE``)


def _node_type(ctx, key: str) -> Optional[str]:
    return (ctx.node_rows.get(key) or {}).get("node_type")


def _join_card(ctx, key: str) -> bool:
    """A join card hands no work out (no token, as a gate) and waits for no person: while open its merge is
    an integration (working while pending / integrating, ``merge_conflict`` once it conflicts or fails), never a failed
    dispatch, an intervention or a confirm wait. So does a subflow's end card, and its start card does no work at all.
    A source card run again (``run.source_card.rerun``) is an integration in the same way."""
    return _node_type(ctx, key) in (JOIN_NODE_TYPE, *SUBFLOW_FRAME_TYPES) \
        or (ctx.node_rows.get(key) or {}).get("palette_item_id") in SOURCE_CARD_PALETTE_IDS


def _subflow_command_ended(ctx, state) -> bool:
    """The run's command was for the cards of one subflow only, and its end card is done."""
    scope = ctx.run.get("command_subflow")
    return scope is not None and any(
        row.get("subflow_key") == scope and row.get("node_type") == SUBFLOW_END_NODE_TYPE and state.finished(key)
        for key, row in ctx.node_rows.items())


def _gate_reserved(ctx) -> dict:
    """``{gate node key: decision}`` of the run's gates held by an accepted decision (apply work unfinished)."""
    from flowgate.delivery.gate.decisions import repository as gate_decisions
    return gate_decisions.reservations_of_run(ctx.run_id)


def _recovery_reset(ctx, rows: list[dict]) -> bool:
    """a pending gate of the run whose recovery was abandoned and waits for its Time Machine round split."""
    from flowgate.delivery.gate.decisions import repository as gate_decisions
    return any(r["status"] == "pending" and _node_type(ctx, r["node_key"]) == engine.GATE_NODE_TYPE
               and gate_decisions.reset_required(ctx.flow_id, r["node_key"]) is not None for r in rows)


def opening_held(flow_id: str) -> frozenset:
    """(``graph_execution_hooks`` ``opening_held``): the gates of the Flow that wait for a round split after an
    abandoned recovery - no command, resume or refill opens them (their successors wait behind them)."""
    from flowgate.flow.graph.time_machine import rejection_store
    waiting = rejection_store.waiting(flow_id)
    from flowgate.delivery.gate.decisions import repository as gate_decisions
    if not gate_decisions.available():
        return waiting
    from flowgate.infra.db.connection import get_store
    rows = get_store()._fetch_all("SELECT DISTINCT node_key FROM gate_decisions WHERE group_id = ? "
                                  "AND recovery_reset_required = 1", [flow_id]) or []
    return waiting | frozenset(dict(r)["node_key"] for r in rows)


def _waits_confirm(ctx, row: dict, reserved: Optional[dict] = None) -> bool:
    """T-2 ``waiting_confirm``: a gate open for its decision (not one a decision already holds)."""
    return (row["status"] == "open" and _node_type(ctx, row["node_key"]) == engine.GATE_NODE_TYPE
            and row["node_key"] not in (reserved or {}))


def _intervention_kind(ctx, row: dict) -> Optional[str]:
    """T-2: ``needs_intervention`` / ``system_error`` of a general card in review that nothing completes, else
    None (``node_approval.intervention``: not in review with a result, AI still working, its integration waiting).
    T-2 rework: a card open in its instruction stage whose instruction's automatic path failed: ``system_error``."""
    if row["status"] not in ("review", "open") or _node_type(ctx, row["node_key"]) == COMMAND_NODE_TYPE:
        return None                                                       # a command card has no writer to wait on
    if _join_card(ctx, row["node_key"]):
        return None
    found = engine.intervention(ctx.flow_id, row, _node_type(ctx, row["node_key"]))
    return found.get("kind") if found else None


def _system_error(ctx, row: dict) -> bool:
    """T-2: a card in review whose automatic completion path failed — the run's error family, retried by the run
    read's reconciliation (``card_settings_ports.reconcile_stage``), never a person's wait."""
    return _intervention_kind(ctx, row) == engine.SYSTEM_ERROR


def _needs_intervention(ctx, row: dict) -> bool:
    """T-2 ``needs_intervention`` (a general card a person must act on): a card in review that nothing completes
    after its automatic rework, an assigned stage in review that waits for a person; an open card a person writes (0083
    WP-2 / the earlier implementation revision), an assigned stage that waits for a person, an AI question nobody answered."""
    node_type = _node_type(ctx, row["node_key"])
    if node_type == COMMAND_NODE_TYPE:
        return False                                    # a command card: the server runs it, or it failed (``_failed``)
    if node_type == engine.GATE_NODE_TYPE:
        return False
    if _join_card(ctx, row["node_key"]):
        return False
    from flowgate.flow.card.intervention.judge import question_pending
    if question_pending(ctx.flow_id, row):
        return False  # the loop waits on Q, not its previous failure or assignment
    kind = _intervention_kind(ctx, row)
    if kind == engine.SYSTEM_ERROR:
        return False                                                      # T-2 rework: its error family first
    if row["status"] == "open":
        if kind == engine.NEEDS_INTERVENTION:
            return True                                                   # answered, the action not taken
        from flowgate.flow.graph.ports import card_settings_ports
        judged = card_settings_ports.stage_waits(ctx.flow_id, row)       # an assigned attempt's stage
        if judged == card_settings_ports.STAGE_UNREADABLE:
            return False                                                  # its error family (``_failed``)
        if _asks(ctx, row):                                               # its AI's question
            return bool(row.get("dispatch_token_issued")) and not _failed(ctx, row)
        if judged is not None:
            return bool(row.get("dispatch_token_issued")) and not _failed(ctx, row) and bool(judged)
        return (bool(row.get("dispatch_token_issued")) and not _failed(ctx, row)
                and not card_settings_ports.uses_ai(ctx.flow_id, ctx.node_rows.get(row["node_key"]) or {}))
    if row["status"] == "review":
        from flowgate.flow.graph.ports import card_settings_ports
        if card_settings_ports.stage_waits(ctx.flow_id, row) is True:
            return True                                                   # a review assignment waits (L-2 §2.12)
    return kind == engine.NEEDS_INTERVENTION


def _waits_on_person(ctx, row: dict, reserved: Optional[dict] = None) -> bool:
    """A person must act on the node: its confirm (``waiting_confirm``) or the card's intervention
    (``needs_intervention``). Kept for its readers; the idle reason tells the two apart (0119 T-2)."""
    return _waits_confirm(ctx, row, reserved) or _needs_intervention(ctx, row)


def reason_as_read(ctx, rows: Optional[list[dict]] = None) -> Optional[str]:
    """T-2: the run's idle reason as read. A stored ``waiting_approval`` (a run idle before T-2) is
    ``waiting_confirm`` when a gate of the run is open for its decision, else ``needs_intervention``; the stored value is
    not converted. Any other value as stored."""
    stored = ctx.run.get("idle_reason")
    if stored != LEGACY_WAITING_APPROVAL:
        return stored
    reserved = _gate_reserved(ctx)
    rows = engine.node_runs(ctx.run_id) if rows is None else rows
    return IDLE_WAITING_CONFIRM if any(_waits_confirm(ctx, r, reserved) for r in rows) else IDLE_NEEDS_INTERVENTION


def read_idle_reason(run: Optional[dict]) -> Optional[str]:
    """``graph_execution_hooks`` ``idle_reason_read`` (the run read's wire): ``reason_as_read`` of the run row ``run``."""
    if not run or run.get("idle_reason") != LEGACY_WAITING_APPROVAL:
        return (run or {}).get("idle_reason")
    return reason_as_read(engine.load_context(run, None, None))


def _asks(ctx, row: dict) -> bool:
    """(0084: an idle run ``no_targets`` whose card's AI asked a question its responder
    failed to answer): an open card whose own AI asked a question nobody has answered yet waits for that answer — a
    person's, or its responder's — so the run waits for a person (``needs_intervention`` since 0119 T-2, before it
    ``waiting_approval``), never "nothing to run". The
    card tells it by its question mark (``run_service.question_nodes``). A failed read: not asking."""
    from flowgate.flow.graph.engine.run import service as run_service
    try:
        return run_service.node_asks(ctx.flow_id, row)
    except Exception:  # noqa: BLE001 — the judgement goes on as before
        return False


def _failed(ctx, row: dict) -> bool:
    """An open card that failed. A command card has failed when its commands stopped on a failure (its open row
    carries an error code); any other card is judged by ``_writer_failed``."""
    if _node_type(ctx, row["node_key"]) == COMMAND_NODE_TYPE:
        return row["status"] == "open" and bool(row.get("dispatch_error_code"))
    return _writer_failed(ctx, row)


def _writer_failed(ctx, row: dict) -> bool:
    """An open non-gate with a failed dispatch or a finished writer missing its result. the earlier implementation (T-A1): a writer that
    ended asking and waits for its answers (``write_failure`` ``question_pending``) has not failed: no ``error``."""
    from flowgate.flow.graph.run.execution.service import QUESTION_PENDING, write_failure
    return row["status"] == "open" and _node_type(ctx, row["node_key"]) != engine.GATE_NODE_TYPE \
        and not _join_card(ctx, row["node_key"]) and (
        row.get("dispatch_token_issued") is None or bool(row.get("dispatch_error_code"))
        or write_failure(row) not in (None, "", QUESTION_PENDING) or _assignment_unreadable(ctx, row))


def _assignment_unreadable(ctx, row: dict) -> bool:
    """(L-2, T): the open node's stage assignment could not be read — the node is in the error
    family (idle reason ``error``), never a person's wait nor a node with nothing to do."""
    from flowgate.flow.graph.ports import card_settings_ports
    return card_settings_ports.stage_waits(ctx.flow_id, row) == card_settings_ports.STAGE_UNREADABLE


def working(ctx, rows: list[dict]) -> bool:
    """Only requested/running AI executions count; a person's approval wait does not. So does an execution's
    run-end hand-off in flight on a running / paused run (``execution_store.handing_off``) — between an execution's
    ledger end and the stage that follows it (the result stage after its instruction, the result's review or approval)
    the run is not idle. It never wakes an idle run. Neither is a running / paused run with an approved result
    whose merge is pending or in progress (``result_merge.in_progress``). An idle run is woken by its integration
    itself (``result_merge._wake``), never by a settlement. Nor is a running / paused run whose TEST card's code Cases
    the server runs (``card_settings_ports.code_run_working``): from the result stage's opening to the code run's end
    handing the card on (its report taken, or the AI asked for the Cases left) the run is worked on, so it does not go
    idle (or complete) between them. A stopped run is not woken by it: a Stop leaves the code run's end to nothing.
    Nor is it by a command card's commands: only the next command starts a stopped run again."""
    from flowgate.flow.graph.run.execution import store as execution_store
    from flowgate.flow.graph.run.result import merge as result_merge
    from flowgate.delivery.gate.decisions.intake.run_hold import gate_live
    from flowgate.flow.card.merge import auto_resolve
    if (ctx.run.get("status") == engine.IDLE
            and ctx.run.get("idle_reason") == IDLE_MERGE_CONFLICT
            and auto_resolve.working(ctx.run_id)):
        return True
    if execution_store.working(ctx.run_id):
        return True
    if ctx.run.get("idle_reason") != IDLE_STOPPED:
        from flowgate.card_commands import engine as command_cards
        if command_cards.working(ctx.run_id):
            return True                                 # a command card's commands still run
        if any(r["status"] == "open" and not r.get("dispatch_error_code")
               and _node_type(ctx, r["node_key"]) == COMMAND_NODE_TYPE for r in rows):
            return True                                 # an open command card: its commands are about to run or end
    from flowgate.flow.graph.ports import card_settings_ports
    return ctx.run.get("status") in (engine.RUNNING, engine.PAUSED) and (
        execution_store.handing_off(ctx.run_id) or result_merge.in_progress(ctx.run_id) or gate_live(ctx.run_id)
        or card_settings_ports.code_run_working(ctx.run_id)
        or _qa_held(ctx, rows) or _qa_held_past(ctx, rows))


def _qa_held(ctx, rows: list[dict]) -> bool:
    """an open card of the run whose own AI asked a question an AI holds now — its
    responder answers it, or no responder claimed it yet and the next dispatch puts it to an AI
    (``run_service.qa_responding_nodes``, bounded). The question is part of the run: a running run stays running (the
    band tells "Answering Q", Next Step / Run All are refused as for any running run, Pause / Stop are offered, and no
    "the command ended" notice is shown) instead of going idle as a person's wait. Only for a running / paused run, as
    the other hand-offs above: it never wakes an idle run. Only the open ``rows`` the caller read are judged (none: no
    read); a question handed to a person, failed, answered, or a failed read is not held — the run goes idle as before."""
    open_rows = [r for r in rows or () if r.get("status") == "open" and r.get("node_key")]
    if not open_rows or not getattr(ctx, "flow_id", None):
        return False
    from flowgate.flow.graph.engine.run import service as run_service
    try:
        return bool(run_service.qa_responding_nodes(ctx.run_id, ctx.flow_id, open_rows))
    except Exception:  # noqa: BLE001 — the judgement goes on as before
        _log.warning("graph qa held read failed run=%s", ctx.run_id, exc_info=True)
        return False


def _qa_held_past(ctx, rows: list[dict]) -> bool:
    """a card past its step (no longer open) whose own AI's question an AI still holds
    keeps a running / paused run working, as ``_qa_held`` does for an open card: the run does not end with it."""
    past = [r for r in rows or () if r.get("status") != "open" and r.get("node_key")]
    blocked = question_blocked(ctx, past) if past else frozenset()      # one Flow-wide read first
    if blocked is QUESTIONS_UNREAD:
        # the questions could not be read: whether one still blocks is unknown, so the run keeps working (it opens
        # nothing and does not complete, ``_candidates`` / ``idle_reason``) until a later settlement reads them
        return True
    if not blocked:
        return False
    from flowgate.flow.graph.engine.run import service as run_service
    try:
        return bool(run_service.qa_responding_nodes(ctx.run_id, ctx.flow_id,
                                                    [r for r in past if r["node_key"] in blocked], any_status=True))
    except Exception:  # noqa: BLE001 — the judgement goes on as before
        _log.warning("graph qa held (past cards) read failed run=%s", ctx.run_id, exc_info=True)
        return False


class _QuestionsUnread(frozenset):
    """``question_blocked``'s answer when the questions could not be read: not "nothing blocks" — truthy, and told
    apart by identity (``is QUESTIONS_UNREAD``)."""

    def __bool__(self) -> bool:
        return True

    def __repr__(self) -> str:
        return "QUESTIONS_UNREAD"


QUESTIONS_UNREAD = _QuestionsUnread()


def question_blocked(ctx, rows: list[dict]) -> frozenset:
    """the run's nodes whose own AI's question is still the AI's turn
    (``question_turn.blocking_nodes``) — their successors are not opened and the run does not complete while one is
    left. A question handed to a person (rule 3, no other AI, or stopped by a person) never blocks; an AI-side failure
    blocks however many retries it took (rule 2). A failed read is ``QUESTIONS_UNREAD`` — never "nothing blocks": no
    successor is opened and the run does not complete until a later read tells (``_candidates``, ``idle_reason``,
    ``_qa_held_past``)."""
    if not getattr(ctx, "flow_id", None) or not rows:
        return frozenset()
    from flowgate.flow.card.settings.wait import question_turn
    try:
        return question_turn.blocking_nodes(ctx.flow_id, ctx.run_id, rows)
    except Exception:  # noqa: BLE001
        _log.warning("graph question block read failed run=%s: openings and completion held", ctx.run_id,
                     exc_info=True)
        return QUESTIONS_UNREAD


def _completion(ctx, state) -> tuple[bool, Optional[str]]:
    """The run's completion policy judgement ``(complete, reason)``; not complete when it cannot judge."""
    try:
        policy = engine.completion_policy(ctx.run_id)
        evaluate = getattr(policy, "evaluate", None)
        if evaluate is None:
            return bool(policy.is_complete(ctx.revision, state)), None
        judged = evaluate(ctx.revision, state)
        return bool(judged.complete), judged.reason
    except (engine.PolicyUndecided, engine.PolicySnapshotUnavailable):
        return False, None


def _orphaned_review_loop(ctx, row: dict) -> bool:
    """Check for an unowned open loop on a general review card, ignoring sweep grace.

    An ownership lookup failure leaves the existing idle classification in effect.
    """
    doc_id = row.get("result_doc_id")
    node_key = row["node_key"]
    if row["status"] != "review" or not doc_id or _node_type(ctx, node_key) == engine.GATE_NODE_TYPE:
        return False

    from flowgate.flow.card.intervention.judge import question_pending
    if question_pending(ctx.flow_id, row):
        return False  # even a stopped/parked question loop is not an orphan

    from flowgate.flow.card.settings.runtime import run_reads
    from flowgate.flow.card.settings.review import stage as review_stage
    from flowgate.flow.graph.run.result import merge as result_merge
    from flowgate.ai.invoke.engine import admission

    try:
        loop = run_reads.running_review_loop(ctx.flow_id, node_key, doc_id)
        if (not loop or loop.get("group_id") != ctx.flow_id
                or loop.get("current_stage") not in ("review", "rework") or loop.get("stop_reason")):
            return False
        if (result_merge.integration_waiting(ctx.run_id, node_key)
                or review_stage._handoff_pending(ctx.flow_id, node_key)
                or run_reads.node_ai_run_active(ctx.flow_id, node_key)):
            return False
        return admission.review_loop_owner(loop, include_recent=False) is None
    except Exception:  # An unreadable owner must not be treated as absent.
        _log.warning("could not judge review-loop ownership for %s", doc_id, exc_info=True)
        return False


def idle_reason(ctx, rows: list[dict], state) -> str:
    """Why a run with no work going on and nothing its command may open is idle (the order: module docstring).
    IDLE_GATE_PUBLISH means a parked reservation with no other human wait; priority stays unchanged.
    A discarded card's row waits for nothing and blocks nothing: it is left out."""
    gone = getattr(state, "discarded", frozenset())
    if gone:
        rows = [r for r in rows if r.get("node_key") not in gone]
    complete, reason = _completion(ctx, state)
    blocked = question_blocked(ctx, rows) if complete else frozenset()
    if blocked is QUESTIONS_UNREAD:
        # whether a question is still the AI's is unknown — never "completed" on a failed read; the
        # error family until a later settlement reads the questions (an idle run's reason is judged again then). An
        # idle run keeps the reason it has: a failed read changes nothing that was judged with the questions read.
        _log.info("graph run not completed run=%s: its questions could not be read", ctx.run_id)
        run = getattr(ctx, "run", None) or {}
        return (run.get("idle_reason") if run.get("status") == engine.IDLE else None) or IDLE_ERROR
    if blocked:
        # never "completed" with a question still the AI's (no AI holds it now: nothing claimed it in
        # time) — a person sees the card and its Q (``question_state``) instead of a run that ended without its answer
        _log.info("graph run not completed run=%s: a card's question is still the AI's turn", ctx.run_id)
        return IDLE_NEEDS_INTERVENTION
    if complete:
        return IDLE_COMPLETED
    if reason == IDLE_NO_TARGETS:
        return IDLE_NO_TARGETS
    reserved = _gate_reserved(ctx)
    if any(_waits_confirm(ctx, r, reserved) for r in rows):
        return IDLE_WAITING_CONFIRM                          # T-2: the confirm intake sees this one only
    if any(_needs_intervention(ctx, r) for r in rows):
        return IDLE_NEEDS_INTERVENTION                       # T-2: a general card a person must act on
    if reserved:
        return IDLE_GATE_PUBLISH                             # a confirm's apply work is unfinished
    from flowgate.flow.graph.run.result import merge as result_merge
    if result_merge.waiting(ctx.run_id):
        return IDLE_MERGE_CONFLICT                           # conflict / failed merges left
    if any(_failed(ctx, r) or _system_error(ctx, r) for r in rows):
        return IDLE_ERROR                                    # T-2: a failed automatic completion path too
    from flowgate.flow.graph.run.source_card import pending
    if pending.given_up(ctx.flow_id):
        return IDLE_ERROR                                    # a card of source changes that could not be made
    if _recovery_reset(ctx, rows):
        return IDLE_BLOCKED_RECOVERY                         # an abandoned recovery waits for its round split
    if any(r["status"] == "rejected" for r in rows):
        return IDLE_BLOCKED_REJECTED
    from flowgate.flow.graph.run import hold
    if hold.blocks(ctx, state):
        return IDLE_HOLD                                     # 
    if ctx.run.get("run_mode") == engine.MODE_STEP and ctx.run.get("step_node_keys"):
        return IDLE_STEP_DONE                                # the step's targets were opened and it ended normally
    if _subflow_command_ended(ctx, state):
        return IDLE_STEP_DONE                                # the subflow it was for is done; the rest waits
    if any(_orphaned_review_loop(ctx, row) for row in rows):
        return IDLE_NEEDS_INTERVENTION
    return IDLE_NO_TARGETS


def _candidates(ctx, state) -> list[str]:
    """The run candidates the command may open now. One behind a propagation that waits keeps waiting with it: only a
    command drains what waits (``frontier.drain_pending``)."""
    # Match the final opening veto, or settlement would keep proposing a blocked
    # stale candidate and recurse through apply_decision without making progress.
    found = scheduling.confirmed_inputs_ready(ctx, engine.command_candidates(ctx.revision, state), state)
    waiting = {p.node_key for p in state.pending}
    if found:
        # the next card waits for the answer its predecessor's AI asked for
        blocked = question_blocked(ctx, engine.node_runs(ctx.run_id))
        if blocked is QUESTIONS_UNREAD:
            return []                                        # unknown which one waits: none is opened until read
        waiting |= set(blocked)
    if not waiting or not found:
        return found
    edges = [(e.source, e.target) for e in ctx.revision.live_edges()]
    direct = waited_for(edges, (), found)
    behind = waited_for(edges, state.discarded, found)       # past the discarded cards too
    return [key for key in found if not ((direct[key] | behind[key]) & waiting)]


def settle_plan(ctx) -> Optional[tuple[str, object]]:
    """What ``settle_run`` would do now (nothing written): ``("open", keys)``, ``("source_cards", None)`` when those
    wait for a card of source changes, ``("idle", reason)``, ``("running", None)`` for an idle run whose existing work
    goes on again, ``("reason", reason)`` for an idle run whose reason changed, or None."""
    status = ctx.run.get("status")
    if status not in (engine.RUNNING, engine.PAUSED, engine.IDLE):
        return None
    rows = engine.node_runs(ctx.run_id)
    if status == engine.RUNNING:
        from flowgate.flow.graph.run.result import merge as result_merge
        if result_merge.holding(ctx.run_id):
            return None                                      # the waiting integrations go first
    if status in (engine.RUNNING, engine.PAUSED):
        if scheduling.requests(ctx.run_id) and scheduling.available(ctx.run_id, ctx.flow_id):
            return ("refill", None)
        if status == engine.PAUSED:
            return None
    elif ctx.run.get("idle_reason") == IDLE_STOPPED and not working(ctx, rows):
        return None                                          # stopped until the next command
    state = engine.read_run_state(ctx)
    if status == engine.RUNNING:
        more = _candidates(ctx, state)
        if more and scheduling.can_open(ctx):
            from flowgate.flow.graph.run.source_card import pending
            held = pending.held(ctx.flow_id)
            free = held.free(more)                           # as the final veto (``scheduling.opening``) leaves them
            if free:
                return ("open", free)
            if held.every and not pending.given_up(ctx.flow_id):
                return ("source_cards", None)
        if working(ctx, rows):
            return None
        return ("idle", idle_reason(ctx, rows, state))
    if working(ctx, rows):
        return ("running", None)
    reason = idle_reason(ctx, rows, state)
    return ("reason", reason) if reason != reason_as_read(ctx, rows) else None      # T-2: legacy not converted


def _assert_one(affected: int, what: str) -> None:
    if affected != 1:
        raise AssertionError(f"graph run write missed its row: {what}")


def _end_cleanup(ctx) -> None:
    """a completed run of a Flow with gate decisions gets its end cleanup - a ``gate_cleanup``
    job written in this completion's transaction and run by the job runner outside every guard, under the Git locks
    (``gate_decisions.cleanup``).

    C: a confirm of the run with archive ON also queues the Flow archive for after this commit
    (``gate_decisions.auto_archive``: the manual archive's path, outside every guard)."""
    from flowgate.delivery.gate.decisions.publish import auto_archive, cleanup
    cleanup.request(ctx)
    auto_archive.request(ctx)
    _line_cleanup(ctx)


def _line_cleanup(ctx) -> None:
    """After the completion's commit, outside every guard, the run's line branches are settled
    (``lines.end_of_run``): a line the Flow branch holds is closed, an unmerged one keeps its branch for the branch
    merge and loses its worktree. Never raises into the completion."""
    jobs = getattr(ctx, "jobs", None)
    if jobs is None:
        return
    flow_id, project_id = getattr(ctx, "flow_id", None), getattr(ctx, "project_id", None)
    if not flow_id:
        return

    def job() -> None:
        from flowgate.flow.graph.run.execution import lines
        from flowgate.workspace.project.repository import groups as db_groups
        try:
            lines.end_of_run(project_id or (db_groups.get_by_id(flow_id) or {}).get("project_id"), flow_id)
        except Exception:  # noqa: BLE001 -- a job after the commit never fails the completion it follows
            _log.exception("line cleanup after the completion of %s failed", flow_id)
    jobs.append(job)


def settle_run(ctx) -> None:
    """``run_state_ports.settle``, inside the step's Flow guard after its decision."""
    from flowgate.delivery.gate.decisions.intake import automatic
    automatic.schedule(ctx)
    plan = settle_plan(ctx)
    if plan is None:
        return
    action, value = plan
    if action == "refill":
        scheduling.queue_requests(ctx)
        if ctx.run["status"] == engine.RUNNING and scheduling.can_open(ctx):
            more = _candidates(ctx, engine.read_run_state(ctx))
            if more:
                engine.apply_decision(ctx, engine.Decision(open=more), settle=False)
    elif action == "open":
        engine.apply_decision(ctx, engine.Decision(open=list(value)))
    elif action == "source_cards":
        from flowgate.flow.graph.run.source_card import job as source_card_job
        ctx.jobs.append(lambda: source_card_job.wake(ctx.flow_id))
    elif action == "idle":
        _assert_one(engine.set_run_status(ctx.run_id, engine.RUNNING, engine.IDLE, str(value)), "idle")
        ctx.run["idle_reason"] = str(value)
        engine.emit_run_status(ctx, engine.RUNNING, engine.IDLE,
                               CAUSE_COMPLETED if value == IDLE_COMPLETED else CAUSE_IDLE)
        if value == IDLE_COMPLETED:
            _end_cleanup(ctx)
        _tell_stopped(ctx, str(value))
    elif action == "running":
        _assert_one(engine.set_run_status(ctx.run_id, engine.IDLE, engine.RUNNING), "work resumed")
        ctx.run["idle_reason"] = None
        engine.emit_run_status(ctx, engine.IDLE, engine.RUNNING, CAUSE_WORK_RESUMED)
    else:
        before = ctx.run.get("idle_reason")
        if engine.set_idle_reason(ctx.run_id, str(value)) == 1:
            ctx.run["idle_reason"] = str(value)
            if value == IDLE_COMPLETED:
                _end_cleanup(ctx)
            if before == IDLE_GATE_PUBLISH:
                _tell_stopped(ctx, str(value))                   # the apply work it waited on is over


# a stop the chat that started the run wakes up for. ``gate_publish`` is the apply work of a confirm still going
# on (its end settles the run again); a Stop never comes here (``stopped`` is set by the Stop itself).
_NO_WAKE = (IDLE_GATE_PUBLISH, IDLE_STOPPED)


def _tell_stopped(ctx, reason: str) -> None:
    if reason in _NO_WAKE:
        return
    from flowgate.flow.graph.ports import run_stop_hooks
    run_stop_hooks.stopped(ctx.flow_id, ctx.run_id, reason)
