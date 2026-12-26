"""The event reads of a command's result: its constants, its event range and the causes it reads from records.

Split out of ``command_result.py`` (see its docstring for what one command's result tells): the state, reason and
body constants, the run event reads (``_is_run_status``, ``_is_command_start``), the command's event range
(``command_window``, ``Window``), the refusal causes of a stage or an AI start, the node titles and the duplicate
starts of a command. ``command_result`` re-exports every name here.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from flowgate.flow.graph.model.graph_model import SUBFLOW_FRAME_TYPES
from flowgate.flow.graph.run import run_state as engine

# The logger of ``command_result.py``, where this code lived: log records keep their logger name.
log = logging.getLogger("flowgate.flow.graph.run.command_result")


COMMAND_CAUSES = ("user_start", "user_command", "user_resume")
STATE_RUNNING, STATE_COMPLETED, STATE_FAILED, STATE_WAITING = "running", "completed", "failed", "waiting"
STATE_STOPPED, STATE_SUPERSEDED = "stopped", "superseded"
FAILED_IDLE_REASONS = ("error", "blocked_rejected", "merge_conflict", "blocked_recovery")
FAILED_RESULTS = ("admission_refused", "start_failed", "call_failed")
ROOT_BOUND_CAUSE = "root_bound_start"
TIME_MACHINE_CAUSE = "graph_time_machine"
WORK_RESUMED = "work_resumed"
WAITING_APPROVAL, STOPPED_REASON, COMPLETED_REASON = "waiting_approval", "stopped", "completed"
# (T-2): a person's wait is a confirm (``waiting_confirm``) or a card's intervention
# (``needs_intervention``); ``waiting_approval`` is the value stored before T-2, read the same way.
PERSON_WAIT_REASONS = ("waiting_confirm", "needs_intervention", WAITING_APPROVAL)
HOLD_CAUSES = ("hold_set", "hold_released")             # a person's Hold setting: a refresh signal, no work
STAGE_ASSIGNED, STAGE_FAILED, APPROVAL_SKIPPED = "stage_assigned", "stage_failed", "auto_approval_skipped"
ISSUER_LACKS_APPROVE = "issuer_lacks_approve"
CASES_LEFT_BROKEN = "review_not_passed:cases_left_broken"
# a person's work plan result waits for its person (0083 WP-4); so does a test card that ended with broken cases left
PERSON_APPROVAL_WAITS = (ISSUER_LACKS_APPROVE, CASES_LEFT_BROKEN)
# (NR): how a blocking card is released (``blocking[].release``; None: no line).
RELEASE_NEW_SUBMISSION, RELEASE_ISSUER, RELEASE_MEMO = "new_submission", "issuer_permission", "memo_rereview"
ROLE_OF_STAGE = {"instruction": "instruction", "result": "execution", "result_review": "review",
                 "instruction_review": "review"}
ROLE_OF_INVOCATION = {"instruction": "instruction", "execution": "execution", "review": "review",
                      "instruction_review": "review", "rework": "execution"}
WAIT_OF_ACTOR = {"person": "manual_write_wait", "wait_setup": "ai_setup_required", "wait_unavailable": "ai_unavailable"}
BODY_LAUNCH, BODY_RUN, BODY_NOT_PRESERVED, BODY_NONE = "launch", "run", "not_preserved", "none"
# (W6): an automatic Q&A responder's launch (``ai_roles.qa_adapter``) and the states of its item
# once its question went to a person (``failed`` / ``user_decision``) or was answered since (by that person).
QA_RESPONSE = "qa_response"
QA_HANDED_TO_PERSON = ("failed", "user_decision", "answered")


def _ms(iso: Optional[str]) -> Optional[int]:
    if not iso:
        return None
    try:
        at = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return int(at.timestamp() * 1000 + 0.5)


def _payload_of(event: dict) -> dict:
    try:
        data = json.loads(event.get("payload_json") or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _stage_failed_detail(data: dict, event: dict) -> Optional[str]:
    """A ``stage_failed`` failure's detail: its ``fail_cause`` and, when its safe ``fail_detail``
    names a code the cause does not already carry, that code too -- ``review_not_started: document_not_submitted``
    (the bare ``review_not_started`` told no one why)."""
    cause = data.get("fail_cause") or event.get("reason")
    extra = data.get("fail_detail") if isinstance(data.get("fail_detail"), dict) else {}
    code = extra.get("code")
    shown = cause
    if cause and isinstance(code, str) and code and code not in str(cause):
        shown = f"{cause}: {code}"
    # a refused card AI's own reason (``owner_no_project_access``, ...) follows, so the [Details] full text tells it
    reason = extra.get("reason")
    if shown and isinstance(reason, str) and reason and reason not in str(shown):
        shown = f"{shown}: {reason}"
    return shown


def _start_refusal_cause(data: dict) -> Optional[dict]:
    """A ``stage_failed`` start refusal's cause when its safe ``fail_detail`` kept a ``reason`` -- the reason
    code, the refused AI (``provider_id``, ``provider_name``) and, for a personal AI, its owner's name (``owner_name``;
    None for a system AI or a lookup that failed). None when no reason was kept (another failure, a record made
    before F138). The run result window words the reason; the names are the server's (another user's personal AI is
    in no viewer's AI list)."""
    extra = data.get("fail_detail") if isinstance(data.get("fail_detail"), dict) else {}
    reason = extra.get("reason")
    if not isinstance(reason, str) or not reason:
        return None
    provider_id = extra.get("requested_provider_id") or data.get("provider_id")
    same = provider_id == data.get("provider_id")
    return _refused_ai(reason, provider_id, data.get("provider_name") if same else None)


def _assignment_refusal_cause(data: dict) -> Optional[dict]:
    """a ``stage_assigned`` wait on an unusable card AI (``wait_unavailable``) as the same cause a
    start refusal tells -- its assignment cause (``inactive``, ``deleted`` ...) as the reason code (``ai_disabled``,
    ``ai_deleted`` ...) with the AI and its owner. None for a cause with no reason code."""
    from flowgate.ai.roles import availability
    provider_id = data.get("provider_id")
    reason = availability.assignment_refusal_reason(data.get("cause_code"), provider_id)
    return _refused_ai(reason, provider_id, data.get("provider_name")) if reason else None


def _refused_ai(reason: str, provider_id, provider_name: Optional[str]) -> dict:
    """A refused card AI's cause: the reason code, the AI (``provider_id``, ``provider_name``) and, for a personal AI,
    its owner's name (``owner_name``; None for a system AI or a lookup that failed)."""
    cause = {"reason": reason, "provider_id": provider_id, "provider_name": provider_name, "owner_name": None}
    if not isinstance(provider_id, str) or not provider_id:
        return cause
    try:
        from flowgate.account.identity.repository import users as db_users
        from flowgate.ai.providers.repository import ai_providers
        row = ai_providers.get_public_row(provider_id)
        if row:
            cause["provider_name"] = row.get("name") or cause["provider_name"]
            owner = row.get("owner_user_id") if row.get("owner_scope") != "system" else None
            if owner:
                cause["owner_name"] = db_users.usernames_by_ids([owner]).get(owner)
    except Exception:  # noqa: BLE001 -- the names are a courtesy; the reason is told without them
        log.warning("command result: refused AI names unreadable provider=%s", provider_id, exc_info=True)
    return cause


def _is_run_status(event: dict) -> bool:
    return event.get("event_type") == engine.RUN_STATUS_EVENT


def _moves_run(event: dict) -> bool:
    """A run status event that changes the run's status (not a stage / approval record of an unchanged run)."""
    return _is_run_status(event) and (event.get("from_status") or "") != (event.get("to_status") or "")


def _is_command_start(event: dict) -> bool:
    return (_is_run_status(event) and event.get("cause") in COMMAND_CAUSES
            and not (event.get("cause") == "user_resume" and event.get("from_status") == engine.PAUSED))


def _node_of(event: dict) -> Optional[str]:
    return event.get("node_key") or _payload_of(event).get("node_key")


def command_starts(events: list[dict]) -> list[int]:
    """The indexes of the run's command start events, oldest first."""
    return [i for i, e in enumerate(events) if _is_command_start(e)]


@dataclass
class Window:
    """One command's events: ``included`` (indexes into the run's events, the start first), how it ended, and the
    run's status after its last event."""
    start: int
    included: list[int] = field(default_factory=list)
    cut: bool = False                  # the next command / a Time Machine / another move of the idle run ended it
    cut_index: Optional[int] = None    # the event that ended it (None: nothing yet)
    status: Optional[str] = None
    ended_by: Optional[str] = None     # "idle" / "superseded" / None (still going)

    @property
    def end(self) -> Optional[int]:
        return self.included[-1] if self.ended_by else None

    @property
    def last(self) -> int:
        return self.included[-1]


def command_window(events: list[dict], start: int) -> Window:
    """The command starting at ``events[start]`` (see the module doc)."""
    head = events[start]
    mode = _payload_of(head).get("mode")
    window = Window(start, [start], status=head.get("to_status"))
    nodes: set[str] = set()
    person_wait = False   # its run waits for a person of this command (waiting_approval of its own mode)
    linked = False        # since its run went idle, an event of its own cards was its
    stopped = False       # a Stop settled it: nothing more is its
    for i in range(start + 1, len(events)):
        event = events[i]
        if _is_command_start(event) or event.get("cause") == TIME_MACHINE_CAUSE:
            window.cut, window.cut_index = True, i
            break
        key = _node_of(event)
        if _moves_run(event):
            if window.status == engine.IDLE and (
                    stopped or event.get("cause") != WORK_RESUMED or not (person_wait or linked)):
                window.cut, window.cut_index = True, i          # the idle run moved for something else
                break
            window.included.append(i)
            window.status = event.get("to_status")
            if window.status == engine.IDLE:
                data = _payload_of(event)
                person_wait = data.get("idle_reason") in PERSON_WAIT_REASONS and data.get("mode") == mode
                stopped = data.get("idle_reason") == STOPPED_REASON
                linked = False
            continue
        if event.get("cause") in HOLD_CAUSES:
            continue
        if window.status != engine.IDLE:
            window.included.append(i)
            if key:
                nodes.add(key)
        elif not stopped and key and key in nodes:
            window.included.append(i)
            linked = True
    if window.status == engine.IDLE:
        window.ended_by = "idle"
    elif window.cut:
        window.ended_by = "superseded"
    return window


def _idle_reason_at(events: list[dict]) -> Optional[str]:
    """The idle reason the last move to ``idle`` among ``events`` told."""
    for event in reversed(events):
        if _is_run_status(event) and event.get("to_status") == engine.IDLE:
            reason = _payload_of(event).get("idle_reason")
            if reason:
                return reason
    return None


class _Titles:
    def __init__(self, flow_id: str, node_rows: dict):
        self.rows = node_rows
        self.titles = engine.node_titles(flow_id)

    def node_type(self, key: Optional[str]) -> Optional[str]:
        return (self.rows.get(key or "") or {}).get("node_type")

    def of(self, key: Optional[str]) -> dict:
        """The start and end card of a subflow go by the subflow's title."""
        row = self.rows.get(key or "") or {}
        named = row.get("subflow_key") if row.get("node_type") in SUBFLOW_FRAME_TYPES else key
        title = (self.titles.get(named or "") or {}).get("title") or row.get("label") or row.get("doc_type") or key
        return {"title": title, "doc_type": row.get("doc_type")}


def _invocation_failure(record: dict) -> bool:
    return record.get("result") in FAILED_RESULTS


def _handed_to_person(record: dict) -> bool:
    """(W6, NR the earlier change): a failed automatic Q&A responder launch
    (``purpose=qa_response``; it carries the asker's target, so it is the asker's command's) whose question item, as read
    now, went to a person — ``responder_state`` ``failed`` / ``user_decision``, or ``answered`` since. The card waits for
    that person: no failure of the command (its message stays). Any other responder state, a record without its item and
    a failed read: no (the failure counts as before). Not any other role's launch, never a whole Q&A card."""
    if record.get("purpose") != QA_RESPONSE or record.get("qa_item_id") in (None, ""):
        return False
    try:
        return engine.question_responder_state(record["qa_item_id"]) in QA_HANDED_TO_PERSON
    except Exception:  # noqa: BLE001 — not told: the failure counts
        log.warning("command result question item read failed inv=%s", record.get("inv_id"), exc_info=True)
        return False


def duplicate_starts(records: list[dict]) -> set[str]:
    """the records, among ``records``, of a harmless duplicate start stored before the earlier implementation stopped
    recording them — a start refused ``admission_refused`` / ``run_in_progress`` of a Graph execution while a launch of
    that same execution (``graph_exec_id``) was running: made at or after that launch's start and not after its end (a
    launch still running has no end). Told by the execution and the launch's own times, never by the message. Such a
    record is no work and no failure of the command (``payload`` leaves it out); it stays stored as it is, and the
    card's own invocation list still shows it. A refusal of an execution no launch of it covered (another execution's
    lease, no free slot, a refusal before any launch) is not one of them."""
    launches: dict[str, list[tuple[int, Optional[int]]]] = {}
    for record in records:
        exec_id = record.get("graph_exec_id")
        if exec_id and record.get("ai_run_id") and record.get("launch_no") is not None:
            started = _ms(record.get("started_at"))
            if started is not None:
                ended = None if record.get("result") == "running" else _ms(record.get("ended_at"))
                launches.setdefault(exec_id, []).append((started, ended))
    found: set[str] = set()
    for record in records:
        if record.get("result") != "admission_refused" or record.get("result_detail") != "run_in_progress":
            continue
        at = _ms(record.get("created_at"))
        if at is None:
            continue
        if any(started <= at and (ended is None or at <= ended)
               for started, ended in launches.get(record.get("graph_exec_id") or "", ())):
            found.add(record["inv_id"])
    return found
