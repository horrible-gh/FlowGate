"""The record of one chat call's edge level: made with its token, kept until its answer."""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.infra.db.connection import after_commit, now_iso
from flowgate.interaction.chat.edge import allowance, marker, source_mark, turn_view
from flowgate.interaction.chat.repository import chat_edge_allowances, chat_edge_calls
from flowgate.workspace.conversation.repository import conversation_turns as turn_store

_log = logging.getLogger(__name__)

HIGH = "high"


def issued(token: dict, level: str, fallback: bool, followup: bool = False, allowance_id: Optional[str] = None,
           carried: bool = False) -> None:
    """A chat token was issued at ``level``. A level is stored in the token's own transaction, so there is no token
    without its record; the same goes for a call started with an allowance, whatever its level. A ``fallback`` record
    alone only tells the screen that the level could not be read: it is stored after the token, and the call goes on
    when that fails.

    ``followup``: FlowGate called the chat again on its own, so the answer answers no user message. ``carried``: the
    edit-once of the blocked call goes on in this one."""
    values = {"request_seq": 0 if followup else chat_edge_calls.REQUEST_UNDECIDED} if level == HIGH else {}
    if allowance_id:
        values["allowance_id"] = allowance_id
    if carried:
        values["edit_once_carry"] = chat_edge_calls.CARRY_OPEN
    if not fallback or allowance_id:
        chat_edge_calls.insert(token, level, fallback, now_iso(), **values)
        return
    try:
        chat_edge_calls.insert(token, level, True, now_iso())
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat edge fallback of token %s was not recorded", token.get("token_id"), exc_info=True)


def fell_back(token_id: str) -> None:
    """The lines of the call's level could not be read: it answers without a level. Never raises."""
    try:
        chat_edge_calls.fall_back(token_id, now_iso())
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat edge fallback of token %s was not recorded", token_id, exc_info=True)


def answered(token_id: str, seq: int, body: Optional[str] = None, based_on_seq: int = 0) -> None:
    """The call wrote the turn ``seq`` (``body``), having read up to ``based_on_seq``. Recorded once the transaction
    that stores the turn has committed, so a record that cannot be written never undoes the answer; then only the
    notice of the turn is missing. Never raises."""
    def record() -> None:
        try:
            _record_answer(token_id, seq, body, based_on_seq)
        except Exception:  # noqa: BLE001 -- a setting must never stop a chat
            _log.warning("the answer of chat token %s was not recorded", token_id, exc_info=True)

    if not after_commit(record):
        record()


def _record_answer(token_id: str, seq: int, body: Optional[str], based_on_seq: int) -> None:
    call = chat_edge_calls.get(token_id)
    if call is None:
        return
    values = {"turn_seq": seq}
    if call["level"] == HIGH:
        values["allow_text"] = marker.allow_text(body)
        if call["request_seq"] != 0:
            values["request_seq"] = _request_seq(call, based_on_seq)
    chat_edge_calls.update(token_id, now_iso(), **values)
    allowance.use_of(call)
    if not call["ai_run_id"]:
        mark_end(token_id)      # a copied mention has no run whose end could be waited for


def _request_seq(call: dict, based_on_seq: int) -> int:
    """The user message the answer answers: the newest one the AI had read and the user has not deleted, 0 without
    one. A call started with an allowance goes on with the message of the blocked call, unless a newer one came."""
    allowed = chat_edge_allowances.get(call["allowance_id"]) if call["allowance_id"] else None
    if allowed is None:
        return turn_store.newest_user_seq(call["doc_id"], 0, based_on_seq)
    blocked = chat_edge_calls.get(allowed["blocked_token_id"]) or {}
    return (turn_store.newest_user_seq(call["doc_id"], int(allowed["turn_seq"]), based_on_seq)
            or max(0, int(blocked.get("request_seq") or 0)))


# Whether an edit-once call left the source as it was (source_before, source_same). Only then does its one time go on
# in the call its allowance starts.

def edit_once_committed(token_id: str) -> None:
    """The call has the edit-once for good. Runs in the transaction that commits the edit-once."""
    chat_edge_calls.move_carry(token_id, chat_edge_calls.CARRY_NONE, chat_edge_calls.CARRY_OPEN, now_iso())


def mark_start(token_id: Optional[str]) -> None:
    """Right before the AI can change anything: remember the work folder of an edit-once call. Never raises."""
    try:
        call = chat_edge_calls.get(token_id) if token_id else None
        if call and _may_carry(call):
            chat_edge_calls.update(token_id, now_iso(), source_before=source_mark.take(call["group_id"]))
    except Exception:  # noqa: BLE001 -- an unknown state only means that nothing is carried on
        _log.warning("the start of chat token %s was not marked", token_id, exc_info=True)


def mark_end(token_id: Optional[str]) -> None:
    """The AI is done: whether the work folder of a blocked edit-once call is as it was. Never raises."""
    try:
        call = chat_edge_calls.get(token_id) if token_id else None
        if call and _may_carry(call) and call["turn_seq"] and turn_view.is_blocked(call):
            chat_edge_calls.update(token_id, now_iso(), source_same=_source_same(call))
    except Exception:  # noqa: BLE001 -- as above
        _log.warning("the end of chat token %s was not marked", token_id, exc_info=True)


def _may_carry(call: dict) -> bool:
    return call["level"] == HIGH and call["edit_once_carry"] == chat_edge_calls.CARRY_OPEN


def _source_same(call: dict) -> Optional[int]:
    if call["changed_source"]:
        return 0
    after = source_mark.take(call["group_id"]) if call["source_before"] else None
    return None if after is None else int(after == call["source_before"])
