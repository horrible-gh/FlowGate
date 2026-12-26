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

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from flowgate.ai.roles import record_store
from flowgate.flow.graph.model.graph_model import SUBFLOW_FRAME_TYPES, SUBFLOW_START_NODE_TYPE
from flowgate.flow.graph.ports import graph_execution_hooks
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

log = logging.getLogger(__name__)


class CommandNotFound(LookupError):
    """No command of the run has the asked start sequence (or the run has no command at all)."""


def _record_lines(record: dict) -> list[str]:
    """What the record itself tells of its end (its own columns only)."""
    lines = [f"result: {record.get('result')}" + (f" ({record['result_detail']})" if record.get("result_detail") else "")]
    for label, value in (("exit_code", record.get("exit_code")), ("timeout", record.get("timeout_kind")),
                         ("model_call_failure", record.get("model_call_failure_kind")),
                         ("http_status", record.get("model_http_status")),
                         ("run_end_reason", record.get("run_end_reason")), ("run_stop_code", record.get("run_stop_code"))):
        if value not in (None, ""):
            lines.append(f"{label}: {value}")
    return lines


def _errors_text(errors) -> Optional[str]:
    if not errors:
        return None
    if isinstance(errors, str):
        return errors
    return json.dumps(errors, ensure_ascii=False)


def _error_text(record: dict, source: str, output: Optional[dict], ai_run: Optional[dict]) -> Optional[str]:
    """The full error of a record that did not succeed: its own end, then the output of that launch only — the launch's
    stored output (``launch``), the AI run's final output for its last launch (``run``, labelled so), or a line saying
    the launch's output was not preserved."""
    if record.get("result") in ("succeeded", "running"):
        return None
    lines = _record_lines(record)
    if source == BODY_LAUNCH and output:
        if output.get("detail"):
            lines.append(f"detail: {output['detail']}")
        errors = output.get("register_errors_json")
        if errors:
            lines.append(f"register_errors: {errors}")
        for label in ("stderr_tail", "stdout_tail"):
            if output.get(label):
                lines.append(f"{label}:\n{output[label]}")
                break
    elif source == BODY_RUN and ai_run:
        for label in ("end_reason", "stop_code", "stop_reason"):
            if ai_run.get(label) and str(ai_run[label]) not in "\n".join(lines):
                lines.append(f"ai_run.{label}: {ai_run[label]}")
        errors = _errors_text(ai_run.get("register_errors"))
        if errors:
            lines.append(f"ai_run.register_errors: {errors}")
        for label in ("stderr_tail", "stdout_tail"):
            if ai_run.get(label):
                lines.append(f"ai_run.{label}:\n{ai_run[label]}")
                break
    elif source == BODY_NOT_PRESERVED:
        lines.append("launch_output: not_preserved")
    return "\n".join(lines)


def _refusal_key(record: dict) -> Optional[tuple]:
    if record.get("result") != "admission_refused" or record.get("ai_run_id"):
        return None
    return (record.get("target_node_key"), record.get("inv_role"), record.get("result_detail"),
            record.get("requested_ai_id"))


def _one_refusal_each(records: list[dict]) -> list[dict]:
    """a command's refused start of the same card, role and AI for the same code is one "Execute" message --
    a second record of the same refusal is left out of the result (message and count); the records stay stored."""
    seen: set[tuple] = set()
    kept = []
    for record in records:
        key = _refusal_key(record)
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        kept.append(record)
    return kept


def _record_refusal(record: dict, failures: list[dict]) -> Optional[dict]:
    """The refused card AI's cause of an ``admission_refused`` record -- told by the same card's failure
    of the command (its start refusal), for the same AI when the record names one. None otherwise."""
    if record.get("result") != "admission_refused":
        return None
    asked = record.get("requested_ai_id")
    return next((f["cause"] for f in failures
                 if f.get("cause") and f["node_key"] == record.get("target_node_key")
                 and (not asked or not f["cause"].get("provider_id") or f["cause"]["provider_id"] == asked)), None)


def _with_reason(error: str, reason: str) -> str:
    """The record's full error with its real reason (``reason: <code>``) after its result line, in place of the
    admission's generic ``detail:`` line (the screen adds the reason's own sentence)."""
    lines = error.split("\n")
    kept = [line for line in lines[1:] if not line.startswith("detail: ")]
    return "\n".join([lines[0], f"reason: {reason}", *kept])


def _models(record: dict) -> tuple[dict, dict]:
    requested = {"ai_id": record.get("requested_ai_id"), "state": record.get("requested_model_state"),
                 "model": record.get("requested_model_value"), "reason": record.get("requested_model_reason")}
    try:
        values = json.loads(record.get("confirmed_model_values_json") or "[]")
    except (TypeError, ValueError):
        values = []
    confirmed = {"ai_id": record.get("actual_ai_id"), "ai_name": record.get("actual_ai_name"),
                 "state": record.get("confirmed_model_state"),
                 "models": [str(v) for v in values] if isinstance(values, list) else [],
                 "reason": record.get("unverifiable_reason")}
    return requested, confirmed


def _assignment_events(events: list[dict]) -> dict:
    """``{(attempt_id, stage, seq): event_seq}`` of the run's stage assignment events (the first of each)."""
    found: dict = {}
    for event in events:
        if _is_run_status(event) and event.get("cause") == STAGE_ASSIGNED:
            data = _payload_of(event)
            if data.get("attempt_id") and data.get("stage") is not None:
                seq = data.get("seq")
                found.setdefault((data["attempt_id"], data["stage"], None if seq is None else int(seq)),
                                 int(event["event_seq"]))
    return found


def _attribute(run_id: str, records: list[dict], events: list[dict], windows: list[Window]) -> dict:
    """``{inv_id: (window index, attribution)}`` — each record of the run to at most one command (module doc)."""
    anchors = engine.execution_anchors(run_id) if records else {}
    assigned = _assignment_events(events)
    seqs = [int(e["event_seq"]) for e in events]

    def anchor(record: dict) -> Optional[int]:
        seq = anchors.get(record.get("graph_exec_id") or "")
        if seq is None and record.get("target_attempt_id"):
            target_seq = record.get("target_seq")
            seq = assigned.get((record["target_attempt_id"], record.get("target_stage"),
                                None if target_seq is None else int(target_seq)))
        return seq

    # An AI run's launches are one request's: the run's first anchored launch tells them all.
    run_anchor: dict[str, int] = {}
    for record in records:
        if record.get("ai_run_id") and record["ai_run_id"] not in run_anchor:
            seq = anchor(record)
            if seq is not None:
                run_anchor[record["ai_run_id"]] = seq

    bounds = []
    for index, window in enumerate(windows):
        low = seqs[window.start]
        if window.ended_by:
            high = seqs[window.last]
        elif index + 1 < len(windows):
            high = seqs[windows[index + 1].start] - 1
        else:
            high = None
        bounds.append((low, high, _ms(events[window.start].get("created_at")),
                       _ms(events[window.last].get("created_at")) if window.ended_by else None))

    out: dict = {}
    for record in records:
        seq = run_anchor.get(record.get("ai_run_id") or "") if record.get("ai_run_id") else None
        if seq is None:
            seq = anchor(record)
        if seq is not None:
            for index, (low, high, _l, _h) in enumerate(bounds):
                if low <= seq and (high is None or seq <= high):
                    out[record["inv_id"]] = (index, "event")
                    break
            continue
        at = _ms(record.get("created_at"))
        if at is None:
            continue
        chosen = None
        for index, (_low, _high, start_ms, _end_ms) in enumerate(bounds):
            if start_ms is not None and start_ms <= at:
                chosen = index
        if chosen is not None and (bounds[chosen][3] is None or at <= bounds[chosen][3]):
            out[record["inv_id"]] = (chosen, "time")
    return out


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

    # Node status as the command left it (every node event of the run up to its last event).
    status_at: dict[str, str] = {}
    for event in events[:last + 1]:
        if event.get("event_type") == engine.NODE_STATE_EVENT and event.get("node_key"):
            status_at[event["node_key"]] = event.get("to_status")
    rows = {r["node_key"]: r for r in engine.node_runs(run_id)}

    touched: list[str] = []
    done_in_command: set[str] = set()
    failures: list[dict] = []
    stage_waits: dict[str, str] = {}
    review_holds: dict[str, str] = {}
    roles: dict[str, list[dict]] = {"instruction": [], "execution": [], "review": []}
    messages: list[dict] = []

    def touch(key: Optional[str]) -> None:
        if key and key not in touched:
            touched.append(key)

    def role_used(role: Optional[str], entry: dict) -> None:
        """One entry per (kind, AI) of a role; a name told by any record of it is kept."""
        if role not in roles:
            return
        same = next((e for e in roles[role] if (e["kind"], e["ai_id"]) == (entry["kind"], entry["ai_id"])), None)
        if same is None:
            roles[role].append(dict(entry))
        elif not same.get("ai_name") and entry.get("ai_name"):
            same["ai_name"] = entry["ai_name"]

    def fail(key: Optional[str], code: str, detail: Optional[str], at: Optional[str], role: Optional[str] = None,
             message: bool = True, cause: Optional[dict] = None) -> None:
        # ``cause`` (a refused card AI's reason and names, ``_start_refusal_cause``) only when there is one
        told = {"cause": cause} if cause else {}
        failures.append({"node_key": key, **titles.of(key), "code": code, "detail": detail, "at": at, "role": role,
                         **told})
        if message:
            messages.append({"kind": "event", "event": "failure", "code": code, "detail": detail, "node_key": key,
                             **titles.of(key), "role": role, "at": at, "error": True, **told})

    for event in window:
        data = _payload_of(event)
        at = event.get("created_at")
        if event.get("event_type") == engine.NODE_STATE_EVENT:
            key = event.get("node_key")
            if event.get("cause") == ROOT_BOUND_CAUSE:
                continue
            # A subflow's start card is done as soon as the run enters it and bears the subflow's name: telling it
            # would tell the subflow done while its cards still work. The end card tells the subflow's own end.
            if titles.node_type(key) == SUBFLOW_START_NODE_TYPE:
                continue
            touch(key)
            if event.get("to_status") == "done":
                done_in_command.add(key)
            messages.append({"kind": "event", "event": "node_state", "code": event.get("cause"), "node_key": key,
                             **titles.of(key), "from": event.get("from_status"), "to": event.get("to_status"),
                             "detail": None, "role": None, "at": at, "error": False})
            if event.get("to_status") == "rejected":
                fail(key, "review_rejected", event.get("reason"), at)
            dispatch = data.get("dispatch") if isinstance(data.get("dispatch"), dict) else {}
            if dispatch.get("error_code") and not str(dispatch["error_code"]).startswith("ai_unavailable"):
                fail(key, "dispatch_failed", str(dispatch["error_code"]), at)
            continue
        cause = event.get("cause")
        key = data.get("node_key")
        if cause == STAGE_ASSIGNED:
            touch(key)
            role = ROLE_OF_STAGE.get(data.get("stage"))
            actor = data.get("actor") or event.get("reason")
            entry = ({"kind": "ai", "ai_id": data.get("provider_id"), "ai_name": data.get("provider_name")}
                     if actor == "ai" else {"kind": actor, "ai_id": data.get("provider_id"),
                                            "ai_name": data.get("provider_name")})
            role_used(role, entry)
            if actor in WAIT_OF_ACTOR and key:
                stage_waits[key] = WAIT_OF_ACTOR[actor]
            if actor == "wait_unavailable":
                # The reason code (``ai_disabled`` ...) instead of the bare assignment cause, and the
                # cause box's names
                refusal = _assignment_refusal_cause(data)
                fail(key, "ai_unavailable", refusal["reason"] if refusal else data.get("cause_code"), at, role,
                     cause=refusal)
        elif cause == STAGE_FAILED:
            touch(key)
            fail(key, "stage_failed", _stage_failed_detail(data, event), at, ROLE_OF_STAGE.get(data.get("stage")),
                 cause=_start_refusal_cause(data))
        elif cause == APPROVAL_SKIPPED and event.get("reason") not in PERSON_APPROVAL_WAITS:
            touch(key)
            reason = event.get("reason")
            if reason in ("review_verdict_hold", "review_not_passed:review_verdict_hold") and key:
                review_holds[key] = reason
                messages.append({"kind": "event", "event": "review_hold", "code": reason,
                                 "node_key": key, **titles.of(key), "at": at, "error": False})
            else:
                fail(key, "auto_approval_failed", reason, at)

    # The §3.10 role invocation records of the command: attributed by the run event their request was made at.
    all_records = record_store.for_graph_run(run_id) if record_store.available() else []
    owner = _attribute(run_id, all_records, events, windows)
    duplicates = duplicate_starts(all_records)          # stored before the earlier implementation, no work of it
    records = _one_refusal_each(
        [r for r in all_records if owner.get(r["inv_id"], (None,))[0] == chosen and r["inv_id"] not in duplicates])
    last_launch: dict[str, int] = {}
    for record in all_records:
        if record.get("ai_run_id") and record.get("launch_no") is not None:
            last_launch[record["ai_run_id"]] = max(last_launch.get(record["ai_run_id"], 0), int(record["launch_no"]))
    outputs = record_store.outputs_for([r["inv_id"] for r in records]) if records else {}
    succeeded_after: dict[tuple, int] = {}
    for i, record in enumerate(records):
        if record.get("result") == "succeeded":
            succeeded_after[(record.get("target_node_key"), ROLE_OF_INVOCATION.get(record.get("inv_role")))] = i
    ai_runs: dict[str, Optional[dict]] = {}
    for i, record in enumerate(records):
        key, role = record.get("target_node_key"), ROLE_OF_INVOCATION.get(record.get("inv_role"))
        touch(key)
        ai_run_id = record.get("ai_run_id")
        requested, confirmed = _models(record)
        if record.get("actual_ai_id") or record.get("requested_ai_id"):
            role_used(role, {"kind": "ai", "ai_id": record.get("actual_ai_id") or record.get("requested_ai_id"),
                             "ai_name": record.get("actual_ai_name")})
        output = outputs.get(record["inv_id"])
        ai_run = None
        if output is not None:
            source, body = BODY_LAUNCH, output.get("body") or ""
        elif not ai_run_id or record.get("result") == "running":
            source, body = BODY_NONE, ""
        elif record.get("launch_no") is not None and int(record["launch_no"]) == last_launch.get(ai_run_id):
            if ai_run_id not in ai_runs:
                ai_runs[ai_run_id] = engine.ai_run_row(ai_run_id)
            ai_run = ai_runs[ai_run_id]
            source, body = (BODY_RUN, (ai_run or {}).get("last_message") or "") if ai_run else (BODY_NOT_PRESERVED, "")
        else:
            source, body = BODY_NOT_PRESERVED, ""
        error = _error_text(record, source, output, ai_run)
        refusal = _record_refusal(record, failures)
        if refusal and error:
            error = _with_reason(error, refusal["reason"])
        at = record.get("started_at") or record.get("created_at")
        messages.append({"kind": "invocation", "inv_id": record["inv_id"], "ai_run_id": ai_run_id,
                         "launch_no": record.get("launch_no"), "role": record.get("inv_role"),
                         "purpose": record.get("purpose"), "node_key": key, **titles.of(key),
                         "stage": record.get("target_stage"), "round_no": record.get("round_no"),
                         "requested": requested, "confirmed": confirmed, "at": at, "ended_at": record.get("ended_at"),
                         "result": record.get("result"), "result_detail": record.get("result_detail"),
                         "body": body, "body_source": source, "attribution": owner[record["inv_id"]][1],
                         "error_text": error, "error": error is not None, **({"cause": refusal} if refusal else {})})
        if (_invocation_failure(record) and succeeded_after.get((key, role), -1) < i
                and not _handed_to_person(record)):                                       # (W6)
            fail(key, record["result"], record.get("result_detail"), at, role, message=False)

    # The run's idle reason as the command left it. The latest command still holding the run reads it now (a read may
    # settle it with no event) unless something else happened after it (a Hold that made it ``hold``) — a completion
    # stays; one a later command took over, the reason the next command's start told of the idle run, else its events.
    idle_reason = None
    if win.ended_by == "idle":
        event_reason = _idle_reason_at(window)
        idle_reason = event_reason
        if latest and not win.cut and run.get("status") == engine.IDLE and run.get("idle_reason"):
            if win.last == len(events) - 1 or run["idle_reason"] == COMPLETED_REASON:
                idle_reason = run["idle_reason"]
        elif win.cut and win.cut_index is not None:
            boundary = events[win.cut_index]
            told = _payload_of(boundary).get("idle_reason")
            if boundary.get("from_status") == engine.IDLE and told:
                idle_reason = told

    # The node as the latest command left it: the run's own error family (a writer that ended missing its result, …).
    if latest and end is not None and not win.cut:
        from flowgate.flow.graph.run.execution import settle
        failed_keys = {f["node_key"] for f in failures}
        for key in touched:
            row = rows.get(key)
            if row and key not in failed_keys and row.get("status") == "open" == status_at.get(key):
                try:
                    if settle._failed(ctx, row):
                        fail(key, "node_failed", row.get("dispatch_error_code"), events[last].get("created_at"))
                except Exception:  # noqa: BLE001 — not told: no failure added
                    pass

    failed_keys = {f["node_key"] for f in failures if f["node_key"]}
    discarded = {key for key in graph_execution_hooks.call("discarded_nodes", run["group_id"]) or ()
                 if "done" not in (status_at.get(key), (rows.get(key) or {}).get("status"))}
    nodes = []
    for key in touched:
        status = status_at.get(key) or (rows.get(key) or {}).get("status")
        if key in discarded:
            outcome = "discarded"
        elif status == "done":
            outcome = "done"
        elif key in failed_keys or status == "rejected":
            outcome = "failed"
        elif end is None:
            outcome = "running"
        elif status in ("open", "review"):
            outcome = "waiting"
        else:
            outcome = status or "pending"
        node_failures = [f for f in failures if f["node_key"] == key]
        reason = detail = None
        if outcome == "failed" and node_failures:
            reason, detail = node_failures[0]["code"], node_failures[0]["detail"]
        elif outcome == "failed":
            reason = "review_rejected"
        elif outcome == "waiting":
            reason = "review_hold" if key in review_holds else stage_waits.get(key) or ("review" if status == "review" else None)
            detail = review_holds.get(key)
        nodes.append({"node_key": key, **titles.of(key), "status": status, "outcome": outcome,
                      "stage": (rows.get(key) or {}).get("stage"), "done_in_command": key in done_in_command,
                      "reason": reason, "detail": detail})

    counted = [n for n in nodes if n["outcome"] == "failed"]
    of_discarded = [f for f in failures if f["node_key"] in discarded]
    failures = [f for f in failures if f["node_key"] not in discarded]
    run_failed = idle_reason in FAILED_IDLE_REASONS
    if run_failed and discarded:
        # The reason told at the command's end may be the discarded cards' own. An idle run is judged again without
        # them; what an earlier command's run was told is the failure of its cards when it is one of these two reasons.
        if latest and not win.cut and run.get("status") == engine.IDLE:
            idle_reason = run.get("idle_reason")
            run_failed = idle_reason in FAILED_IDLE_REASONS
        elif of_discarded and not failures:
            run_failed = idle_reason not in ("error", "blocked_rejected")
    if end is None:
        state = STATE_RUNNING
    elif win.ended_by == "superseded":
        state = STATE_SUPERSEDED
    elif counted or run_failed:
        state = STATE_FAILED
    elif idle_reason == COMPLETED_REASON:
        state = STATE_COMPLETED
    elif idle_reason == STOPPED_REASON:
        state = STATE_STOPPED
    else:
        state = STATE_WAITING
    first_failure = next((f for f in failures if f["node_key"] in {n["node_key"] for n in counted}), None) \
        or (failures[0] if failures else None)
    if first_failure is not None and not first_failure.get("cause"):
        # The card's refused-AI cause told by another failure of the same card (its stage_failed)
        told = next((f["cause"] for f in failures
                     if f.get("cause") and f["node_key"] == first_failure["node_key"]), None)
        if told:
            first_failure = {**first_failure, "cause": told}
    if state == STATE_FAILED and first_failure is None:
        first_failure = {"node_key": None, "title": None, "doc_type": None, "code": "run_" + str(idle_reason),
                         "detail": None, "at": events[last].get("created_at"), "role": None}
    continues = (state == STATE_WAITING and latest and not win.cut and run.get("status") == engine.IDLE
                 and run.get("idle_reason") != STOPPED_REASON)
    # (D1, D2, D6): the cards waiting on a person's intervention, only for the latest command that
    # ended waiting for a person and was not cut — the cards it touched first, then the others in node order.
    blocking: list[dict] = []
    if latest and end is not None and not win.cut and idle_reason in PERSON_WAIT_REASONS:
        for key in touched + [k for k in rows if k not in touched]:
            row = rows.get(key)
            found = _intervention_of(run["group_id"], row, (ctx.node_rows.get(key) or {}).get("node_type")) if row else None
            if found:
                blocking.append({"node_key": key, **titles.of(key), "kind": found.get("kind"),
                                 "reason": found.get("reason"), "release": _release_of(run_id, key, found)})
    messages.sort(key=lambda m: (m.get("at") or ""))
    return {"command_result": {
        "run_id": run_id, "flow_id": run["group_id"], "command_seq": int(head["event_seq"]),
        "end_seq": int(events[last]["event_seq"]) if end is not None else None, "latest": latest,
        "scope": head_payload.get("mode") or run.get("run_mode") or engine.MODE_FULL,
        "cause": head.get("cause"), "started_at": head.get("created_at"),
        "ended_at": events[last].get("created_at") if end is not None else None, "ended": end is not None,
        "continues": continues,
        "state": state, "run_status": run.get("status"), "idle_reason": idle_reason,
        "next_state": idle_reason if end is not None else run.get("status"),
        # a subflow that ended is told in ``nodes`` but is no card's work: only the cards inside count as done
        "counts": {"done": len([n for n in nodes if n["outcome"] == "done"
                                and titles.node_type(n["node_key"]) not in SUBFLOW_FRAME_TYPES]), "failed": len(counted),
                   "waiting": len([n for n in nodes if n["outcome"] == "waiting"])},
        "nodes": nodes, "failure": first_failure if state == STATE_FAILED else None,
        "failures": failures, "blocking": blocking, "roles": roles, "message_count": len(messages), "messages": messages,
        "attachment_requests": _attachment_requests(run_id, run.get("group_id")),
    }}
