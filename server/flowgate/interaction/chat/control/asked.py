"""Whether the user asked for something in a chat: words a chat AI sends as the user's have to stand in a message of
theirs. Changes a chat AI must not decide by itself ask here (``tidying.require_asked``, ``delete_tools``)."""
from __future__ import annotations

from typing import Optional

from flowgate.workspace.conversation.repository import conversation_turns


def _flat(text: object) -> str:
    return " ".join(str(text or "").split())


def said(chat_doc_id: Optional[str], words: Optional[str]) -> bool:
    """``words`` stand in a message of the user in this chat; the spaces between them do not count."""
    wanted = _flat(words)
    return bool(wanted and chat_doc_id) and any(
        wanted in _flat(turn.get("body")) for turn in conversation_turns.list_turns(chat_doc_id)
        if turn.get("speaker") == "user" and not turn.get("deleted_at"))
