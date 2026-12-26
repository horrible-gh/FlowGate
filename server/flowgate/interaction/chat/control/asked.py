"""Whether the user asked for something in a chat: words a chat AI sends as the user's have to stand in a message of
theirs. Changes a chat AI must not decide by itself ask here (``tidying.require_asked``, ``delete_tools``)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from flowgate.workspace.conversation.repository import conversation_turns


def _flat(text: object) -> str:
    return " ".join(str(text or "").split())


def _time(stamp: object) -> Optional[datetime]:
    try:
        at = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _later(stamp: object, since: object) -> bool:
    """Whether ``stamp`` is after ``since``; the two may be stored in different offsets. Unreadable: no."""
    at, start = _time(stamp), _time(since)
    return at is not None and start is not None and at > start


def said(chat_doc_id: Optional[str], words: Optional[str], since: Optional[str] = None) -> bool:
    """``words`` stand in a message of the user in this chat; the spaces between them do not count. ``since``: only a
    message sent after that time counts."""
    wanted = _flat(words)
    return bool(wanted and chat_doc_id) and any(
        wanted in _flat(turn.get("body")) for turn in conversation_turns.list_turns(chat_doc_id)
        if turn.get("speaker") == "user" and not turn.get("deleted_at")
        and (since is None or _later(turn.get("created_at"), since)))
