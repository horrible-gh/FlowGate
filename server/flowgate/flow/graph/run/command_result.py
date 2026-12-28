"""The result of one step / full command.

``GET /api/v1/runs/{run_id}/command-result[?command_seq=N]`` (``payload``): what one [Next Step] / [Run All] command did,
read from what the run already records — every existing trace stays.

- The command (``command_window``): from the run status event a person's command wrote (``user_start`` /
  ``user_command``, or ``user_resume`` of an idle run; the resume of a paused run goes on with the paused command) up to
  the next command or a Graph Time Machine operation. Inside that range only the command's own events are its: every
  event while its run works (running / paused / stopping), and while the run is idle only the events of its own cards
  (the work its commit left behind: a satisfied card's automatic approval, a person's save of a card it opened and
  waits for) — never a Hold set or released, never another card's event. The run going on from idle belongs to it only
  as ``work_resumed`` when it waits for a person (``waiting_approval`` of its own mode — ``command._waiting_command``'s
  chain) or when its own cards' work woke it; any other move (a Stop of the idle run, a wake for another card) ends it.
  ``command_seq`` is its start event's sequence; none given: the run's latest command. A command another one took over
  before its run was idle (a paused run commanded again) ended there (``superseded``). ``continues``: the latest
  command ended waiting and nothing ended it yet — a person's save or approval may still take it on (to completed or
  failed) with no new command, so a screen keeps watching it.
- Its scope: ``step`` / ``full``, the mode its start event tells.
- Its nodes: every node a node event of the command moved (the root binding's input completion is no work and not
  counted), every node its stage events or role invocation records name. Each node's outcome is judged at the command's
  end: ``done``, ``failed`` (a failure of this command and the node not done), ``waiting`` (open / in review), ``running``
  (the command has not ended), ``pending``. A card discarded now and not done is ``discarded`` whatever the command left
  it as: it is counted nowhere and its failures (the discard ends its work) fail nothing; its messages stay.
- Its role invocation records: a record is the command's by the run event its request was made at — the run's
  ``last_event_seq`` the execution ledger stored with the request (``run_event_seq``), else the stage assignment event
  of the record's attempt / stage / seq — inside the command's event range: never by a rounded time. Only a record
  with neither (a record of no Graph execution) falls back to its time, given to exactly one command (the latest one
  started at or before it, and not after that command's end); such a message says so (``attribution: "time"``).
- Its failures (the errors this command made, D revision §3.14-1): an AI start or call that failed (a role invocation record
  ``admission_refused`` / ``start_failed`` / ``call_failed`` with no later success of the same node and role), a failed
  stage (``stage_failed``), an AI that cannot run (a ``wait_unavailable`` stage assignment), an automatic approval not
  made (B-1 ``auto_approval_skipped``: a review not passed / exhausted, a refusal, …; a person's work plan result waiting
  for its person is no failure), a rejected node, a failed dispatch, and — for the run's latest command, the node as the
  command left it — the run's own error family (``settle._failed``). One failing branch fails the command even while
  another waits.
- Its state: ``running`` (not ended), ``failed``, ``completed`` (the run completed, no failure), ``stopped`` (a Stop),
  ``superseded``, else ``waiting`` (a step boundary, a manual write wait, a branch waiting). AI calls are never counted
  for it: a Flow of manual cards that ends is ``completed`` with no AI call.
- Its messages (§3.10 records and node events of the command): each role invocation record with its role, card, the
  model requested and the model confirmed (told apart), its time, its body and its full error — the launch's own output
  (``ai_role_invocation_outputs``, ``body_source: "launch"``); for a launch with none stored (a record made before that
  store) only the AI run's last launch shows the run's final output (``"run"``), any other launch says its output was not
  preserved (``"not_preserved"``) and never shows another launch's output or error. Each node event and each failure is
  a short event message. Nothing is cut.
- Its blocking: only the run's latest command that ended idle waiting for a
  person (``PERSON_WAIT_REASONS``) and was not cut lists the cards that wait on a person's intervention — the current
  node runs whose ``engine.intervention`` is a dict (a gate, a manual write wait and a Hold are none) — each with the
  intervention's own ``reason`` (never translated) and a ``release`` code the server judges from the stage assignment
  rows (``_release_of``): ``new_submission`` (a person's document), ``issuer_permission``, ``memo_rereview``, or None
  (a system error, or a card the next command requests again). Every other command: ``[]``. ``nodes`` / ``counts`` /
  ``state`` keep their meaning. A read only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from flowgate.flow.graph.model.graph_model import SUBFLOW_FRAME_TYPES
from flowgate.flow.graph.run import run_state as engine

# Moved out of this module; re-exported so ``command_result.<name>`` keeps working for callers.
from flowgate.flow.graph.run.command_result_events import (
    APPROVAL_SKIPPED, BODY_LAUNCH, BODY_NONE, BODY_NOT_PRESERVED, BODY_RUN, COMMAND_CAUSES, COMPLETED_REASON,
    FAILED_IDLE_REASONS, FAILED_RESULTS, HOLD_CAUSES, ISSUER_LACKS_APPROVE, PERSON_APPROVAL_WAITS,
    PERSON_WAIT_REASONS, QA_HANDED_TO_PERSON, QA_RESPONSE, RELEASE_ISSUER, RELEASE_MEMO, RELEASE_NEW_SUBMISSION,
    ROLE_OF_INVOCATION, ROLE_OF_STAGE, ROOT_BOUND_CAUSE, STAGE_ASSIGNED, STAGE_FAILED, STATE_COMPLETED,
    STATE_FAILED, STATE_RUNNING, STATE_STOPPED, STATE_SUPERSEDED, STATE_WAITING, STOPPED_REASON, TIME_MACHINE_CAUSE,
    WAITING_APPROVAL, WAIT_OF_ACTOR, WORK_RESUMED, Window, _Titles, _assignment_refusal_cause, _handed_to_person,
    _idle_reason_at, _invocation_failure, _is_command_start, _is_run_status, _moves_run, _ms, _node_of, _payload_of,
    _refused_ai, _stage_failed_detail, _start_refusal_cause, command_starts, command_window, duplicate_starts,
)
from flowgate.flow.graph.run.command_result_outcome import (
    CardOutcomes, Verdict, find_blocking, judge_cards, judge_idle_reason, judge_state,
)
from flowgate.flow.graph.run.command_result_records import read_records
from flowgate.flow.graph.run.command_result_trace import CommandTrace, read_events


class CommandNotFound(LookupError):
    """No command of the run has the asked start sequence (or the run has no command at all)."""


def _attachment_requests(run_id: str, flow_id: Optional[str]) -> Optional[dict]:
    """AI attachment upload requests still waiting for a person —
    those this run's card workers made, and the Flow's total. Read live (not from the run's
    events): a request outlives its run and is decided whenever a person gets to it. None when
    it cannot be read, so the completion window simply shows nothing for it."""
    try:
        from flowgate.workspace.document.attachments.repository import attachment_upload_requests as requests_db

        return {"pending": requests_db.count_pending_for_graph_run(run_id),
                "flow_pending": requests_db.count_pending_for_flow(flow_id) if flow_id else 0}
    except Exception:
        return None


def payload(run_id: str, command_seq: Optional[int] = None) -> dict:
    """``{"command_result": …}`` of the run's command starting at ``command_seq`` (none: its latest). Raises
    ``CommandNotFound`` when there is no such command. A read only."""
    trace = _find_command(run_id, command_seq)
    _read_card_states(trace)
    read_events(trace)
    read_records(trace)
    idle_reason = judge_idle_reason(trace)
    cards = judge_cards(trace)
    verdict = judge_state(trace, idle_reason, cards)
    blocking = find_blocking(trace, verdict.idle_reason)
    return _response(trace, cards, verdict, blocking)


def _find_command(run_id: str, command_seq: Optional[int]) -> CommandTrace:
    """The command asked for, with its events and nothing collected yet."""
    run = engine.run_by_id(run_id)
    if run is None:
        raise CommandNotFound(run_id)
    events = engine.run_events(run_id)
    starts = command_starts(events)
    if command_seq is None:
        chosen = len(starts) - 1 if starts else None
    else:
        chosen = next((n for n, i in enumerate(starts) if int(events[i]["event_seq"]) == int(command_seq)), None)
    if chosen is None:
        raise CommandNotFound(run_id)
    windows = [command_window(events, i) for i in starts]
    win = windows[chosen]
    latest = chosen == len(starts) - 1
    end = win.end
    last = win.last
    head, head_payload = events[win.start], _payload_of(events[win.start])
    window = [events[i] for i in win.included]
    ctx = engine.load_context(run, None, None)
    titles = _Titles(run["group_id"], ctx.node_rows)
    return CommandTrace(run_id=run_id, run=run, events=events, chosen=chosen, windows=windows, win=win, latest=latest,
                        end=end, last=last, head=head, head_payload=head_payload, window=window, ctx=ctx, titles=titles)


def _read_card_states(trace: CommandTrace) -> None:
    # Node status as the command left it (every node event of the run up to its last event).
    for event in trace.events[:trace.last + 1]:
        if event.get("event_type") == engine.NODE_STATE_EVENT and event.get("node_key"):
            trace.status_at[event["node_key"]] = event.get("to_status")
    trace.rows = {r["node_key"]: r for r in engine.node_runs(trace.run_id)}


def _response(trace: CommandTrace, cards: CardOutcomes, verdict: Verdict, blocking: list[dict]) -> dict:
    trace.messages.sort(key=lambda m: (m.get("at") or ""))
    return {"command_result": {
        "run_id": trace.run_id, "flow_id": trace.run["group_id"], "command_seq": int(trace.head["event_seq"]),
        "end_seq": int(trace.events[trace.last]["event_seq"]) if trace.end is not None else None,
        "latest": trace.latest,
        "scope": trace.head_payload.get("mode") or trace.run.get("run_mode") or engine.MODE_FULL,
        "cause": trace.head.get("cause"), "started_at": trace.head.get("created_at"),
        "ended_at": trace.events[trace.last].get("created_at") if trace.end is not None else None,
        "ended": trace.end is not None,
        "continues": verdict.continues,
        "state": verdict.state, "run_status": trace.run.get("status"), "idle_reason": verdict.idle_reason,
        "next_state": verdict.idle_reason if trace.end is not None else trace.run.get("status"),
        # a subflow that ended is told in ``nodes`` but is no card's work: only the cards inside count as done
        "counts": {"done": len([n for n in cards.nodes if n["outcome"] == "done"
                                and trace.titles.node_type(n["node_key"]) not in SUBFLOW_FRAME_TYPES]),
                   "failed": len(cards.counted),
                   "waiting": len([n for n in cards.nodes if n["outcome"] == "waiting"])},
        "nodes": cards.nodes, "failure": verdict.first_failure if verdict.state == STATE_FAILED else None,
        "failures": cards.failures, "blocking": blocking, "roles": trace.roles,
        "message_count": len(trace.messages), "messages": trace.messages,
        "attachment_requests": _attachment_requests(trace.run_id, trace.run.get("group_id")),
    }}
