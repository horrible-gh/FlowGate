"""What a command came to: its idle reason, each card's outcome, its state and the cards that wait for a person."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.flow.graph.run import run_state as engine
from flowgate.flow.graph.run.command_result_events import (
    COMPLETED_REASON, FAILED_IDLE_REASONS, ISSUER_LACKS_APPROVE, PERSON_WAIT_REASONS, RELEASE_ISSUER, RELEASE_MEMO,
    RELEASE_NEW_SUBMISSION, STATE_COMPLETED, STATE_FAILED, STATE_RUNNING, STATE_STOPPED, STATE_SUPERSEDED,
    STATE_WAITING, STOPPED_REASON, _idle_reason_at, _payload_of,
)
from flowgate.flow.graph.run.command_result_trace import CommandTrace

# The logger of ``command_result.py``, where this code lived: log records keep their logger name.
log = logging.getLogger("flowgate.flow.graph.run.command_result")


@dataclass
class CardOutcomes:
    """Each card's outcome; ``failures`` leaves out those of the discarded cards (``of_discarded``)."""
    nodes: list[dict]
    counted: list[dict]
    discarded: set[str]
    of_discarded: list[dict]
    failures: list[dict]


@dataclass
class Verdict:
    """The state of the whole command, with the idle reason it was judged by."""
    state: str
    idle_reason: Optional[str]
    first_failure: Optional[dict]
    continues: bool


def _intervention_of(flow_id: str, row: dict, node_type) -> Optional[dict]:
    """``{"kind", "reason"}`` of the node run's card in intervention, else None. A failed read tells none (as the run
    read does, ``run_service.intervention``): the card is left out and the read goes on."""
    try:
        return engine.intervention(flow_id, row, node_type)
    except Exception:  # noqa: BLE001 — not told
        log.warning("command result intervention read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return None


def _release_of(run_id: str, key: str, found: dict) -> Optional[str]:
    """(D4): how the blocking card ``found`` is released, judged from the stage assignment rows,
    never from the reason text. A system error: None (the automatic retry takes it). ``issuer_lacks_approve``:
    ``issuer_permission`` (before the author, 0083). A person's document (the latest result review's ``author`` is the
    person, an assigned attempt): ``new_submission``. A spent budget of an AI's document with its reviewer and rework AI:
    None (the next command requests it again). Any other: ``memo_rereview``. A failed read: None. A read only."""
    from flowgate.flow.card.intervention import reasons  # noqa: PLC0415
    from flowgate.flow.card.settings.runtime import run_reads  # noqa: PLC0415
    from flowgate.flow.card.settings.stages import assignment as sa  # noqa: PLC0415

    try:
        reason = found.get("reason")
        if found.get("kind") == reasons.SYSTEM_ERROR:
            return None
        if reason == ISSUER_LACKS_APPROVE:
            return RELEASE_ISSUER
        attempt_id = run_reads.active_attempt_id(run_id, key)
        cur = None if sa.is_legacy_attempt(attempt_id) else sa.current_review_assignment(attempt_id, sa.RESULT_REVIEW)
        if cur is not None and cur.get("author") == sa.PERSON:
            return RELEASE_NEW_SUBMISSION
        if reasons.command_reentry_due(reason) and not sa.is_legacy_attempt(attempt_id):
            return None                          # explicit reentry judges the current settings
        return RELEASE_MEMO
    except Exception:  # noqa: BLE001 — not told: no release line
        log.warning("command result release read failed run=%s node=%s", run_id, key, exc_info=True)
        return None


def judge_idle_reason(trace: CommandTrace) -> Optional[str]:
    """The run's idle reason as the command left it; adds the failures only the cards themselves tell."""
    # The run's idle reason as the command left it. The latest command still holding the run reads it now (a read may
    # settle it with no event) unless something else happened after it (a Hold that made it ``hold``) — a completion
    # stays; one a later command took over, the reason the next command's start told of the idle run, else its events.
    idle_reason = None
    if trace.win.ended_by == "idle":
        event_reason = _idle_reason_at(trace.window)
        idle_reason = event_reason
        if (trace.latest and not trace.win.cut and trace.run.get("status") == engine.IDLE
                and trace.run.get("idle_reason")):
            if trace.win.last == len(trace.events) - 1 or trace.run["idle_reason"] == COMPLETED_REASON:
                idle_reason = trace.run["idle_reason"]
        elif trace.win.cut and trace.win.cut_index is not None:
            boundary = trace.events[trace.win.cut_index]
            told = _payload_of(boundary).get("idle_reason")
            if boundary.get("from_status") == engine.IDLE and told:
                idle_reason = told

    # The node as the latest command left it: the run's own error family (a writer that ended missing its result, …).
    if trace.latest and trace.end is not None and not trace.win.cut:
        from flowgate.flow.graph.run.execution import settle
        failed_keys = {f["node_key"] for f in trace.failures}
        for key in trace.touched:
            row = trace.rows.get(key)
            if row and key not in failed_keys and row.get("status") == "open" == trace.status_at.get(key):
                try:
                    if settle._failed(trace.ctx, row):
                        trace.fail(key, "node_failed", row.get("dispatch_error_code"),
                                   trace.events[trace.last].get("created_at"))
                except Exception:  # noqa: BLE001 — not told: no failure added
                    pass
    return idle_reason


def judge_cards(trace: CommandTrace) -> CardOutcomes:
    """The outcome of every card the command touched."""
    failed_keys = {f["node_key"] for f in trace.failures if f["node_key"]}
    discarded = {key for key in graph_execution_hooks.call("discarded_nodes", trace.run["group_id"]) or ()
                 if "done" not in (trace.status_at.get(key), (trace.rows.get(key) or {}).get("status"))}
    nodes = []
    for key in trace.touched:
        status = trace.status_at.get(key) or (trace.rows.get(key) or {}).get("status")
        if key in discarded:
            outcome = "discarded"
        elif status == "done":
            outcome = "done"
        elif key in failed_keys or status == "rejected":
            outcome = "failed"
        elif trace.end is None:
            outcome = "running"
        elif status in ("open", "review"):
            outcome = "waiting"
        else:
            outcome = status or "pending"
        node_failures = [f for f in trace.failures if f["node_key"] == key]
        reason = detail = None
        if outcome == "failed" and node_failures:
            reason, detail = node_failures[0]["code"], node_failures[0]["detail"]
        elif outcome == "failed":
            reason = "review_rejected"
        elif outcome == "waiting":
            reason = "review_hold" if key in trace.review_holds else trace.stage_waits.get(key) or (
                "review" if status == "review" else None)
            detail = trace.review_holds.get(key)
        nodes.append({"node_key": key, **trace.titles.of(key), "status": status, "outcome": outcome,
                      "stage": (trace.rows.get(key) or {}).get("stage"),
                      "done_in_command": key in trace.done_in_command, "reason": reason, "detail": detail})

    counted = [n for n in nodes if n["outcome"] == "failed"]
    of_discarded = [f for f in trace.failures if f["node_key"] in discarded]
    failures = [f for f in trace.failures if f["node_key"] not in discarded]
    return CardOutcomes(nodes, counted, discarded, of_discarded, failures)


def judge_state(trace: CommandTrace, idle_reason: Optional[str], cards: CardOutcomes) -> Verdict:
    """The command's state and its first failure, judged without the discarded cards."""
    run_failed = idle_reason in FAILED_IDLE_REASONS
    if run_failed and cards.discarded:
        # The reason told at the command's end may be the discarded cards' own. An idle run is judged again without
        # them; what an earlier command's run was told is the failure of its cards when it is one of these two reasons.
        if trace.latest and not trace.win.cut and trace.run.get("status") == engine.IDLE:
            idle_reason = trace.run.get("idle_reason")
            run_failed = idle_reason in FAILED_IDLE_REASONS
        elif cards.of_discarded and not cards.failures:
            run_failed = idle_reason not in ("error", "blocked_rejected")
    if trace.end is None:
        state = STATE_RUNNING
    elif trace.win.ended_by == "superseded":
        state = STATE_SUPERSEDED
    elif cards.counted or run_failed:
        state = STATE_FAILED
    elif idle_reason == COMPLETED_REASON:
        state = STATE_COMPLETED
    elif idle_reason == STOPPED_REASON:
        state = STATE_STOPPED
    else:
        state = STATE_WAITING
    first_failure = next((f for f in cards.failures if f["node_key"] in {n["node_key"] for n in cards.counted}), None) \
        or (cards.failures[0] if cards.failures else None)
    if first_failure is not None and not first_failure.get("cause"):
        # The card's refused-AI cause told by another failure of the same card (its stage_failed)
        told = next((f["cause"] for f in cards.failures
                     if f.get("cause") and f["node_key"] == first_failure["node_key"]), None)
        if told:
            first_failure = {**first_failure, "cause": told}
    if state == STATE_FAILED and first_failure is None:
        first_failure = {"node_key": None, "title": None, "doc_type": None, "code": "run_" + str(idle_reason),
                         "detail": None, "at": trace.events[trace.last].get("created_at"), "role": None}
    continues = (state == STATE_WAITING and trace.latest and not trace.win.cut
                 and trace.run.get("status") == engine.IDLE and trace.run.get("idle_reason") != STOPPED_REASON)
    return Verdict(state, idle_reason, first_failure, continues)


def find_blocking(trace: CommandTrace, idle_reason: Optional[str]) -> list[dict]:
    """The cards a person has to release before the run goes on."""
    # (D1, D2, D6): the cards waiting on a person's intervention, only for the latest command that
    # ended waiting for a person and was not cut — the cards it touched first, then the others in node order.
    blocking: list[dict] = []
    if trace.latest and trace.end is not None and not trace.win.cut and idle_reason in PERSON_WAIT_REASONS:
        for key in trace.touched + [k for k in trace.rows if k not in trace.touched]:
            row = trace.rows.get(key)
            found = _intervention_of(trace.run["group_id"], row,
                                     (trace.ctx.node_rows.get(key) or {}).get("node_type")) if row else None
            if found:
                blocking.append({"node_key": key, **trace.titles.of(key), "kind": found.get("kind"),
                                 "reason": found.get("reason"), "release": _release_of(trace.run_id, key, found)})
    return blocking
