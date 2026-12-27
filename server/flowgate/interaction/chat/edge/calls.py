"""The record of one chat call's edge level: made with its token, kept until its answer."""
from __future__ import annotations

import logging

from flowgate.infra.db.connection import after_commit, now_iso
from flowgate.interaction.chat.repository import chat_edge_calls

_log = logging.getLogger(__name__)


def issued(token: dict, level: str, fallback: bool) -> None:
    """A chat token was issued at ``level``. A level is stored in the token's own transaction, so there is no token
    without its record. A ``fallback`` record only tells the screen that the level could not be read: it is stored
    after the token, and the call goes on when that fails."""
    if not fallback:
        chat_edge_calls.insert(token, level, False, now_iso())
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


def answered(token_id: str, seq: int) -> None:
    """The call wrote the turn ``seq``. Recorded once the transaction that stores the turn has committed, so a record
    that cannot be written never undoes the answer; then only the notice of the turn is missing. Never raises."""
    def record() -> None:
        try:
            chat_edge_calls.set_turn_seq(token_id, seq, now_iso())
        except Exception:  # noqa: BLE001 -- a setting must never stop a chat
            _log.warning("the answer of chat token %s was not recorded", token_id, exc_info=True)

    if not after_commit(record):
        record()
