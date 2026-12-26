"""What a chat token may do now (``tokens.chat_mode`` over ``source_access`` / ``command_access``).

``source_access`` and ``command_access`` say what the call was issued with and never change: the run's end still reads
them to commit what the call edited. ``chat_mode`` is the mode the token works in now:

* empty -- as issued;
* ``edit_once`` -- the call that took the user's edit-once: it edits, and its end is the end of the edit-once;
* ``read_only`` / ``execute`` -- narrowed while the call went on (the user pressed a narrower mode, cancelled it, or it
  ended): the call may do no more than that mode from then on. A token is never widened again.

Every gate asks here through the tool registry (``kind_for_token`` / ``command_access_for_token``).
"""
from __future__ import annotations

from typing import Optional

from flowgate.infra.db.connection import after_commit
from flowgate.infra.events.publisher import FlowEvent, publish_event_threadsafe

# Told to the user's open screens after every change of the mode they show (:func:`announce`).
MODE_CHANGED_EVENT = "chat_source_mode_changed"

READ_ONLY = "read_only"
EXECUTE = "execute"
EDIT_ONCE = "edit_once"


def announce(user_id: str, project_id: str, group_id: str) -> None:
    """The mode to show changed (a save, or an edit-once taken or over): every open screen of this user reads it again,
    so what a screen shows is what a call may do. Sent to that user only, after the open transaction commits; a signal
    without the mode. Best effort."""
    def send() -> None:
        publish_event_threadsafe(FlowEvent(MODE_CHANGED_EVENT, {"group_id": group_id}, user_id,
                                           project=project_id, group_id=group_id))

    if not after_commit(send):
        send()


def source_access(token: dict) -> Optional[str]:
    """The source access the token has now: its issued one, ``read`` once it was narrowed."""
    issued = token.get("source_access")
    if issued == "read_write" and token.get("chat_mode") in (READ_ONLY, EXECUTE):
        return "read"
    return issued


def command_access(token: dict) -> Optional[str]:
    """``execute`` for a token that reads and may run commands now, else None (an editing token has its own access)."""
    mode = token.get("chat_mode")
    if mode == READ_ONLY or source_access(token) != "read":
        return None
    if mode == EXECUTE or token.get("command_access") == EXECUTE:
        return EXECUTE
    return None
