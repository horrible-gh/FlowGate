"""The role invocation records of a command's result: which records are the command's and what each one tells."""
from __future__ import annotations

import json
from typing import Optional

from flowgate.ai.roles import record_store
from flowgate.flow.graph.run import run_state as engine
from flowgate.flow.graph.run.command_result_events import (
    BODY_LAUNCH, BODY_NONE, BODY_NOT_PRESERVED, BODY_RUN, ROLE_OF_INVOCATION, STAGE_ASSIGNED, Window,
    _handed_to_person, _invocation_failure, _is_run_status, _ms, _payload_of, duplicate_starts,
)
from flowgate.flow.graph.run.command_result_trace import CommandTrace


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


def read_records(trace: CommandTrace) -> None:
    """Add what the command's role invocation records tell, after its events."""
    # The §3.10 role invocation records of the command: attributed by the run event their request was made at.
    all_records = record_store.for_graph_run(trace.run_id) if record_store.available() else []
    owner = _attribute(trace.run_id, all_records, trace.events, trace.windows)
    duplicates = duplicate_starts(all_records)          # stored before the earlier implementation, no work of it
    records = _one_refusal_each(
        [r for r in all_records if owner.get(r["inv_id"], (None,))[0] == trace.chosen
         and r["inv_id"] not in duplicates])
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
        trace.touch(key)
        ai_run_id = record.get("ai_run_id")
        requested, confirmed = _models(record)
        if record.get("actual_ai_id") or record.get("requested_ai_id"):
            trace.role_used(role, {"kind": "ai", "ai_id": record.get("actual_ai_id") or record.get("requested_ai_id"),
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
        refusal = _record_refusal(record, trace.failures)
        if refusal and error:
            error = _with_reason(error, refusal["reason"])
        at = record.get("started_at") or record.get("created_at")
        trace.messages.append({"kind": "invocation", "inv_id": record["inv_id"], "ai_run_id": ai_run_id,
                               "launch_no": record.get("launch_no"), "role": record.get("inv_role"),
                               "purpose": record.get("purpose"), "node_key": key, **trace.titles.of(key),
                               "stage": record.get("target_stage"), "round_no": record.get("round_no"),
                               "requested": requested, "confirmed": confirmed, "at": at, "ended_at": record.get("ended_at"),
                               "result": record.get("result"), "result_detail": record.get("result_detail"),
                               "body": body, "body_source": source, "attribution": owner[record["inv_id"]][1],
                               "error_text": error, "error": error is not None, **({"cause": refusal} if refusal else {})})
        if (_invocation_failure(record) and succeeded_after.get((key, role), -1) < i
                and not _handed_to_person(record)):                                       # (W6)
            trace.fail(key, record["result"], record.get("result_detail"), at, role, message=False)
