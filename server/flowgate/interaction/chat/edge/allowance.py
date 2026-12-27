"""[Allow this time]: one press lets the one call it starts do what the level 「강」 (high) blocked.

``register`` stores the press on the blocked answer (``ready``). The call it starts takes it together with its token
(``held``) and uses it up by passing the guard, by answering, or by having started at all (``used``). A call that never
started gives it back, so the button works again. No way leads back from ``used``, and nothing but a start request of
the signed-in user names an allowance: a call FlowGate makes on its own never has one.
"""
from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import HTTPException

from flowgate.ai.invoke.repository import ai_invoke_runs, chat_ai_leases, group_ai_leases
from flowgate.infra.db.connection import now_iso
from flowgate.interaction.chat.edge import turn_view
from flowgate.interaction.chat.repository import chat_edge_allowances as store
from flowgate.interaction.chat.repository import chat_edge_calls
from flowgate.workspace.conversation.repository import conversation_turns as turn_store
from flowgate.workspace.document.repository import documents

_log = logging.getLogger(__name__)

FORBIDDEN = "chat_edge_allowance_forbidden"
NOT_FOUND = "chat_edge_allowance_not_found"
NOT_BLOCKED = "chat_edge_not_blocked"
IN_USE = "chat_edge_allowance_in_use"
ALREADY_USED = "chat_edge_allowance_used"
_STATUS = {FORBIDDEN: 403, NOT_FOUND: 404, NOT_BLOCKED: 409, IN_USE: 409, ALREADY_USED: 409}
_MESSAGES = {
    "ko": {FORBIDDEN: "이 AI를 부른 사람만 허용할 수 있습니다.",
           NOT_FOUND: "허용할 답을 찾을 수 없습니다.",
           NOT_BLOCKED: "막힌 답이 아닙니다.",
           IN_USE: "이미 허용한 호출이 진행 중입니다.",
           ALREADY_USED: "이미 쓴 허용입니다."},
    "en": {FORBIDDEN: "Only the person who called this AI can allow it.",
           NOT_FOUND: "The answer to allow was not found.",
           NOT_BLOCKED: "This answer is not a blocked one.",
           IN_USE: "The allowed call is already under way.",
           ALREADY_USED: "This allowance has been used."},
    "ja": {FORBIDDEN: "このAIを呼び出した人だけが許可できます。",
           NOT_FOUND: "許可する回答が見つかりません。",
           NOT_BLOCKED: "止められた回答ではありません。",
           IN_USE: "許可した呼び出しがすでに進行中です。",
           ALREADY_USED: "すでに使った許可です。"},
}
# Ends of a run whose AI never started: the providers could not be launched, or the server went down with the run.
_NEVER_STARTED = ("all_providers_failed", "orphaned_by_restart")


def refusal(code: str, doc_id: Optional[str]) -> HTTPException:
    messages = _MESSAGES.get(turn_store.latest_user_locale(doc_id) if doc_id else None) or _MESSAGES["ko"]
    return HTTPException(status_code=_STATUS[code], detail={"code": code, "message": messages[code]})


def register(doc_id: str, seq: int, user_id: str) -> dict:
    """The ready allowance of the blocked answer ``seq``, made on the first press; every refusal is an HTTPException."""
    doc = documents.get_by_id(doc_id)
    if (doc is None or str(doc.get("type_code") or "").upper() != "CH"
            or turn_store.get_turn(doc_id, seq) is None):
        raise refusal(NOT_FOUND, None if doc is None else doc_id)
    call = chat_edge_calls.of_turns(doc_id, [seq]).get(seq)
    if call is not None and call["user_id"] != user_id:
        raise refusal(FORBIDDEN, doc_id)
    if call is None or not turn_view.is_blocked(call):
        raise refusal(NOT_BLOCKED, doc_id)
    allowed = store.of_turn(doc_id, seq)
    if allowed is None:
        store.add(str(uuid.uuid4()), doc_id, seq, call["token_id"], user_id, now_iso())
        allowed = store.of_turn(doc_id, seq)
    return _ready(allowed)


def check_start(allowance_id: str, doc_id: Optional[str], user_id: str) -> None:
    """The start request may take the allowance now; every refusal is an HTTPException. ``hold`` decides for good."""
    allowed = store.get(allowance_id)
    if allowed is None or allowed["doc_id"] != doc_id:
        raise refusal(NOT_FOUND, doc_id)
    if allowed["user_id"] != user_id:
        raise refusal(FORBIDDEN, doc_id)
    _ready(allowed)


def _ready(allowed: dict) -> dict:
    allowed = _recovered(allowed)
    if allowed["state"] != store.READY:
        raise refusal(IN_USE if allowed["state"] == store.HELD else ALREADY_USED, allowed["doc_id"])
    return allowed


def carries(allowance_id: str) -> bool:
    """The blocked call was an edit-once call that changed nothing, and the user has picked no mode since: the call
    this allowance starts edits once in its place."""
    allowed = store.get(allowance_id)
    call = chat_edge_calls.get(allowed["blocked_token_id"]) if allowed else None
    return bool(call) and call["edit_once_carry"] == chat_edge_calls.CARRY_OPEN and call["source_same"] == 1


def hold(allowance_id: str, token: dict, carried: bool) -> None:
    """Take the allowance for the chat token ``token``, in the transaction that stores the token: when another call was
    first there is no token either."""
    now = now_iso()
    if not store.hold(allowance_id, token["token_id"], token.get("ai_run_id"), now):
        allowed = store.get(allowance_id)
        code = NOT_FOUND if allowed is None else ALREADY_USED if allowed["state"] == store.USED else IN_USE
        raise refusal(code, token.get("doc_ref"))
    allowed = store.get(allowance_id)
    if carried and not chat_edge_calls.move_carry(
            allowed["blocked_token_id"], chat_edge_calls.CARRY_OPEN, chat_edge_calls.CARRY_TAKEN, now):
        raise HTTPException(status_code=409, detail={
            "code": "chat_mode_changed", "message": "Chat mode changed; retry admission."})
    turn_view.announce(allowed["doc_id"], int(allowed["turn_seq"]))


def use_of(call: dict) -> None:
    """The call does what it was allowed to: its allowance is used up, when it has one."""
    if call["allowance_id"]:
        store.use(call["allowance_id"], call["token_id"], now_iso())


def run_ended(run: dict) -> None:
    """The run is over: an allowance it still holds is used up when its AI had started, else it is ready again.
    Never raises."""
    try:
        call = chat_edge_calls.get(run["token_id"]) if run.get("token_id") else None
        if call and call["allowance_id"]:
            _settle(store.get(call["allowance_id"]), call, run)
    except Exception:  # noqa: BLE001 -- found again when the user presses or the server starts (_recovered)
        _log.warning("the allowance of chat run %s was not settled", run.get("run_id"), exc_info=True)


def start_failed(allowance_id: str) -> None:
    """The start request with this allowance failed or was stopped: give back what its call took. Never raises."""
    try:
        allowed = store.get(allowance_id)
        if allowed:
            _recovered(allowed)
    except Exception:  # noqa: BLE001 -- as above
        _log.warning("the allowance %s was not given back", allowance_id, exc_info=True)


def recover_all() -> int:
    """At server start: settle every allowance held by a call that is gone. Returns how many."""
    return sum(1 for allowed in store.held() if _recovered(allowed)["state"] != store.HELD)


def _recovered(allowed: dict) -> dict:
    """``allowed`` as it is once a call that is gone holds nothing."""
    if allowed["state"] != store.HELD or _alive(allowed):
        return allowed
    call = chat_edge_calls.get(allowed["held_token_id"])
    _settle(allowed, call, ai_invoke_runs.get(allowed["held_run_id"]) if allowed["held_run_id"] else None)
    return store.get(allowed["allowance_id"]) or allowed


def _alive(allowed: dict) -> bool:
    run_id = allowed["held_run_id"]
    if not run_id:
        return False
    doc = documents.get_by_id(allowed["doc_id"]) or {}
    leases = (chat_ai_leases.get_active(allowed["doc_id"]),
              group_ai_leases.get_active(doc["group_id"]) if doc.get("group_id") else None)
    return any(lease and lease.get("run_id") == run_id for lease in leases)


def _settle(allowed: Optional[dict], call: Optional[dict], run: Optional[dict]) -> None:
    if allowed is None or allowed["state"] != store.HELD:
        return
    token_id = allowed["held_token_id"]
    if call is not None and call["token_id"] != token_id:
        return
    if _ai_started(run) or (call and (call["turn_seq"] or call["changed_source"])):
        store.use(allowed["allowance_id"], token_id, now_iso())
    elif store.give_back(allowed["allowance_id"], token_id, now_iso()):
        chat_edge_calls.move_carry(allowed["blocked_token_id"], chat_edge_calls.CARRY_TAKEN,
                                   chat_edge_calls.CARRY_OPEN, now_iso())
        turn_view.announce(allowed["doc_id"], int(allowed["turn_seq"]))


def _ai_started(run: Optional[dict]) -> bool:
    """An AI of the run got to work. A call cancelled while an API provider answers counts too, although the run then
    keeps no provider."""
    if not run:
        return False
    if run.get("provider_id") and run.get("end_reason") not in _NEVER_STARTED:
        return True
    return bool(run.get("tool_calls_executed")
                or (run.get("end_reason") == "cancelled" and run.get("model_http_calls")))
