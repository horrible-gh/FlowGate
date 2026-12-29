"""What the steps of a command's result share (``CommandTrace``) and the read of the command's run events."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from flowgate.flow.graph.model.graph_model import SUBFLOW_START_NODE_TYPE
from flowgate.flow.graph.run import run_state as engine
from flowgate.flow.graph.run.command_result_events import (
    APPROVAL_SKIPPED, PERSON_APPROVAL_WAITS, ROLE_OF_STAGE, ROOT_BOUND_CAUSE, STAGE_ASSIGNED, STAGE_FAILED,
    WAIT_OF_ACTOR, Window, _Titles, _assignment_refusal_cause, _payload_of, _stage_failed_detail,
    _start_refusal_cause,
)


@dataclass
class CommandTrace:
    """The command asked for and what its events and records told so far, each list in the order it was told."""
    run_id: str
    run: dict
    events: list[dict]
    chosen: int
    windows: list[Window]
    win: Window
    latest: bool
    end: Optional[int]
    last: int
    head: dict
    head_payload: dict
    window: list[dict]
    ctx: Any
    titles: _Titles
    status_at: dict[str, str] = field(default_factory=dict)
    rows: dict[str, dict] = field(default_factory=dict)
    touched: list[str] = field(default_factory=list)
    done_in_command: set[str] = field(default_factory=set)
    failures: list[dict] = field(default_factory=list)
    stage_waits: dict[str, str] = field(default_factory=dict)
    review_holds: dict[str, str] = field(default_factory=dict)
    roles: dict[str, list[dict]] = field(default_factory=lambda: {"instruction": [], "execution": [], "review": []})
    messages: list[dict] = field(default_factory=list)

    def touch(self, key: Optional[str]) -> None:
        if key and key not in self.touched:
            self.touched.append(key)

    def role_used(self, role: Optional[str], entry: dict) -> None:
        """One entry per (kind, AI) of a role; a name told by any record of it is kept."""
        if role not in self.roles:
            return
        same = next((e for e in self.roles[role] if (e["kind"], e["ai_id"]) == (entry["kind"], entry["ai_id"])), None)
        if same is None:
            self.roles[role].append(dict(entry))
        elif not same.get("ai_name") and entry.get("ai_name"):
            same["ai_name"] = entry["ai_name"]

    def fail(self, key: Optional[str], code: str, detail: Optional[str], at: Optional[str], role: Optional[str] = None,
             message: bool = True, cause: Optional[dict] = None) -> None:
        # ``cause`` (a refused card AI's reason and names, ``_start_refusal_cause``) only when there is one
        told = {"cause": cause} if cause else {}
        self.failures.append({"node_key": key, **self.titles.of(key), "code": code, "detail": detail, "at": at,
                              "role": role, **told})
        if message:
            self.messages.append({"kind": "event", "event": "failure", "code": code, "detail": detail, "node_key": key,
                                  **self.titles.of(key), "role": role, "at": at, "error": True, **told})


def read_events(trace: CommandTrace) -> None:
    """Collect what the command's own run events tell."""
    for event in trace.window:
        data = _payload_of(event)
        at = event.get("created_at")
        if event.get("event_type") == engine.NODE_STATE_EVENT:
            key = event.get("node_key")
            if event.get("cause") == ROOT_BOUND_CAUSE:
                continue
            # A subflow's start card is done as soon as the run enters it and bears the subflow's name: telling it
            # would tell the subflow done while its cards still work. The end card tells the subflow's own end.
            if trace.titles.node_type(key) == SUBFLOW_START_NODE_TYPE:
                continue
            trace.touch(key)
            if event.get("to_status") == "done":
                trace.done_in_command.add(key)
            trace.messages.append({"kind": "event", "event": "node_state", "code": event.get("cause"), "node_key": key,
                                   **trace.titles.of(key), "from": event.get("from_status"), "to": event.get("to_status"),
                                   "detail": None, "role": None, "at": at, "error": False})
            if event.get("to_status") == "rejected":
                trace.fail(key, "review_rejected", event.get("reason"), at)
            dispatch = data.get("dispatch") if isinstance(data.get("dispatch"), dict) else {}
            if dispatch.get("error_code") and not str(dispatch["error_code"]).startswith("ai_unavailable"):
                trace.fail(key, "dispatch_failed", str(dispatch["error_code"]), at)
            continue
        cause = event.get("cause")
        key = data.get("node_key")
        if cause == STAGE_ASSIGNED:
            trace.touch(key)
            role = ROLE_OF_STAGE.get(data.get("stage"))
            actor = data.get("actor") or event.get("reason")
            entry = ({"kind": "ai", "ai_id": data.get("provider_id"), "ai_name": data.get("provider_name")}
                     if actor == "ai" else {"kind": actor, "ai_id": data.get("provider_id"),
                                            "ai_name": data.get("provider_name")})
            trace.role_used(role, entry)
            if actor in WAIT_OF_ACTOR and key:
                trace.stage_waits[key] = WAIT_OF_ACTOR[actor]
            if actor == "wait_unavailable":
                # The reason code (``ai_disabled`` ...) instead of the bare assignment cause, and the
                # cause box's names
                refusal = _assignment_refusal_cause(data)
                trace.fail(key, "ai_unavailable", refusal["reason"] if refusal else data.get("cause_code"), at, role,
                           cause=refusal)
        elif cause == STAGE_FAILED:
            trace.touch(key)
            trace.fail(key, "stage_failed", _stage_failed_detail(data, event), at, ROLE_OF_STAGE.get(data.get("stage")),
                       cause=_start_refusal_cause(data))
        elif cause == APPROVAL_SKIPPED and event.get("reason") not in PERSON_APPROVAL_WAITS:
            trace.touch(key)
            reason = event.get("reason")
            if reason in ("review_verdict_hold", "review_not_passed:review_verdict_hold") and key:
                trace.review_holds[key] = reason
                trace.messages.append({"kind": "event", "event": "review_hold", "code": reason,
                                       "node_key": key, **trace.titles.of(key), "at": at, "error": False})
            else:
                trace.fail(key, "auto_approval_failed", reason, at)
