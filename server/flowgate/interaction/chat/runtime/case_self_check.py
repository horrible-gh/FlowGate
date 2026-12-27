"""The chat AI asks to judge test cases it carried out itself, and the person who called the chat decides.

The same life as a chat command's approval: the request is stored ``pending``, the AI waits for the decision by long
poll, and the end or cancel of its chat run ends it. The person's own setting (``case_self_check_auto_approve``)
approves it at once and nothing else. Which cases may be asked for and what an approval allows is
``flow.card.scenario.self_check_requests``.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

from flowgate.delivery.verify.repository import case_self_checks as db
from flowgate.flow.card.scenario import self_check_requests
from flowgate.infra.db import request_cache
from flowgate.interaction.chat.runtime import settings as chat_settings_service
from flowgate.interaction.chat.session import commands
from flowgate.interaction.chat.session import contracts as c

logger = logging.getLogger(__name__)

ERR_NOT_FOUND = "case_self_check_not_found"
ERR_FORBIDDEN = "case_self_check_forbidden"
ERR_RUN_ENDED = "case_self_check_run_ended"
ERR_INVALID_DECISION = "case_self_check_invalid_decision"
ERR_DECISION_FORBIDDEN = "case_self_check_decision_forbidden"
ERR_ALREADY_DECIDED = "case_self_check_already_decided"

# Decided in another request: its waiting polls wake at once instead of at their next look.
_decided = threading.Condition()


def _changed(row: Optional[dict]) -> None:
    with _decided:
        _decided.notify_all()
    self_check_requests.announce(row)


def _refusal(exc: c.ConversationError) -> c.ConversationError:
    """A refusal of the live chat run check under this request's own codes."""
    if exc.status == 409:
        return c.ConversationError(409, ERR_RUN_ENDED, exc.message)
    return c.ConversationError(exc.status, ERR_FORBIDDEN, "a live AI chat run token is required")


def live_run(token: dict, run: Optional[dict]) -> dict:
    """The live chat run of the bearer."""
    try:
        return commands.authorize_token(token, run)
    except c.ConversationError as exc:
        raise _refusal(exc) from exc


def public(row: dict) -> dict:
    return {
        "request_id": row["request_id"], "ai_run_id": row["ai_run_id"], "scenario_id": row["scenario_id"],
        "provider_name": row["provider_name"], "status": row["status"],
        "auto_approved": row["status"] == db.APPROVED and row["decision_source"] == c.DECIDED_BY_POLICY,
        "error_code": row["error_code"], "decided_at": row["decided_at"], "ended_at": row["ended_at"],
        "created_at": row["created_at"],
        "cases": [{key: item[key] for key in ("case_id", "case_label", "exec_id", "verdict")}
                  for item in row["items"]],
    }


def create(run: dict, token: dict, scenario: dict, case_ids: object, wait: object) -> dict:
    """Store the request of a live chat run and wait for its decision up to ``wait`` seconds."""
    from flowgate.flow.graph.ports import graph_source_hooks

    with graph_source_hooks.write_session():
        live_run(token, run)
        cases = self_check_requests.requested_cases(scenario, case_ids)
        auto = chat_settings_service.case_self_check_auto_approve(run.get("issued_to"))
        row = db.create(
            cases, ai_run_id=run["run_id"], doc_id=run["doc_ref"], project_id=run["project_id"],
            group_id=run["group_id"], token_id=token.get("token_id"), issued_to=run.get("issued_to"),
            provider_name=commands._provider_name(run), scenario_id=scenario["scenario_id"],
            status=db.APPROVED if auto else db.PENDING, decision_source=c.DECIDED_BY_POLICY if auto else None,
            decided_at=commands._now_iso() if auto else None, run_start_seq=run.get("chat_start_seq"))
        try:
            live_run(token, run)                                # stored while the run was ending
        except c.ConversationError as exc:
            _changed(db.end(row["request_id"], exc.code))
            raise
    commands.note_progress(run)
    _changed(row)
    return _waited(row, run, wait)


def read(run: dict, request_id: str, wait: object) -> dict:
    row = db.get(request_id)
    if row is None or row["ai_run_id"] != run.get("run_id"):
        raise c.ConversationError(404, ERR_NOT_FOUND, "self-check request not found")
    return _waited(row, run, wait)


def _waited(row: dict, run: dict, wait: object) -> dict:
    """The request once it is decided, or as it is when the poll's time or the run's is over."""
    until = time.monotonic() + commands.cli_wait_seconds(wait)
    cancelled = run.get("cancel_event")
    while row["status"] == db.PENDING:
        left = min(until - time.monotonic(), commands.chat_run_budget_sec(run))
        if left <= 0 or (cancelled is not None and cancelled.is_set()):
            break
        commands.note_progress(run)
        with _decided:
            _decided.wait(min(c.WAIT_POLL_SEC, left))
        request_cache.refresh()
        row = db.get(row["request_id"]) or row
    return {"ok": True, "request": public(row), "terminal": row["status"] != db.PENDING}


def decide(request_id: str, user: dict, decision: object) -> dict:
    """The approve or reject of the person who called the chat. Nobody else decides, an administrator neither: an
    approval lets the AI judge in that person's place."""
    row = db.get(request_id)
    if row is None:
        raise c.ConversationError(404, ERR_NOT_FOUND, "self-check request not found")
    if decision not in (c.DECISION_APPROVE, c.DECISION_REJECT):
        raise c.ConversationError(422, ERR_INVALID_DECISION, "decision must be approve or reject")
    user_id = (user or {}).get("user_id")
    if not user_id or user_id != row["issued_to"]:
        raise c.ConversationError(403, ERR_DECISION_FORBIDDEN,
                                  "only the user who started this AI run can decide its self-check")
    refusal = (commands._live_refusal(row["ai_run_id"], row["token_id"])
               if decision == c.DECISION_APPROVE and row["status"] == db.PENDING else None)
    if refusal is not None:
        _changed(db.end(request_id, ERR_RUN_ENDED))
        raise c.ConversationError(409, ERR_RUN_ENDED, refusal.message)
    updated = db.decide(request_id, db.APPROVED if decision == c.DECISION_APPROVE else db.REJECTED,
                        decision_source=c.DECIDED_BY_USER, decided_by=user_id, decided_at=commands._now_iso())
    if updated is None:
        ended = (db.get(request_id) or row)["ended_at"]
        raise c.ConversationError(409, ERR_RUN_ENDED if ended else ERR_ALREADY_DECIDED,
                                  "this AI run is over" if ended else "the request was decided before")
    commands.note_progress(commands._live_run(row["ai_run_id"]))
    _changed(updated)
    return updated


def end_for_run(run_id: Optional[str] = None) -> int:
    """End every open request of a chat run that finished or is being cancelled (None: of every run a stopped server
    process left)."""
    ended = 0
    for row in db.list_open(run_id):
        closed = db.end(row["request_id"], ERR_RUN_ENDED)
        if closed is not None:
            ended += 1
            _changed(closed)
    return ended


def chat_requests(doc_id: str, place: Callable[[str, Optional[str], Optional[int]], tuple]) -> list[dict]:
    """The requests of one chat for its activity read. ``place(doc_id, run_id, run_start_seq)`` gives a request's
    ``(anchor_seq, anchor_position, anchor_state)``."""
    out = []
    for row in db.list_for_doc(doc_id):
        seq, position, state = place(doc_id, row["ai_run_id"], row["run_start_seq"])
        out.append({**public(row), "anchor_seq": seq, "anchor_position": position, "anchor_state": state})
    return out
