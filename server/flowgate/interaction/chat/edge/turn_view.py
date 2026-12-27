"""What the screen is told about a turn by the edge level of the call that wrote it: its ``edge_context``.

Only what goes to a signed-in screen passes here. The turns an AI reads with its token are serialized without this
key, so neither a level nor a notice of it reaches an AI.
"""
from __future__ import annotations

import logging

from flowgate.infra.db.connection import after_commit
from flowgate.interaction.chat.repository import chat_edge_allowances, chat_edge_calls
from flowgate.workspace.conversation.repository import conversation_turns as turn_store

_log = logging.getLogger(__name__)


def for_screen(doc_id: str, turns: list[dict]) -> list[dict]:
    """Copies of ``turns`` (turn wires of one conversation), each with ``edge_context``: None for an ordinary turn,
    ``fallback`` true for an answer given without a level because it could not be read, ``allow`` for an answer that
    was blocked."""
    found: dict[int, dict] = {}
    allowed: dict[int, dict] = {}
    try:
        found = chat_edge_calls.of_turns(doc_id, [turn["seq"] for turn in turns if turn.get("speaker") == "ai"])
        allowed = chat_edge_allowances.of_turns(doc_id, [seq for seq, call in found.items() if is_blocked(call)])
    except Exception:  # noqa: BLE001 -- a conversation stays readable without the notice
        _log.warning("chat edge records of %s unavailable", doc_id, exc_info=True)
    return [{**turn, "edge_context": _context(found.get(turn["seq"]), allowed.get(turn["seq"]))} for turn in turns]


def is_blocked(call: dict) -> bool:
    """The answer of the call has the button: the server refused something, or the AI stopped by itself."""
    return bool(call["blocked_action"] or call["allow_text"])


def _context(call: "dict | None", allowance: "dict | None") -> "dict | None":
    if call is None or not (call["fallback"] or is_blocked(call)):
        return None
    return {"fallback": bool(call["fallback"]), "allow": _allow(call, allowance) if is_blocked(call) else None}


def _allow(call: dict, allowance: "dict | None") -> dict:
    return {
        "text": call["allow_text"],
        "action": call["blocked_action"],
        "missing_steps": [step for step in (call["missing_steps"] or "").split(",") if step],
        "participant_key": turn_store.compose_participant_key("user", str(call["user_id"])),
        "allowed": bool(allowance) and allowance["state"] in (chat_edge_allowances.HELD, chat_edge_allowances.USED),
    }


def announce(doc_id: str, seq: int) -> None:
    """The ``edge_context`` of the stored turn changed: every open screen gets the turn again, once the open
    transaction has committed. Best effort."""
    def send() -> None:
        try:
            from flowgate.workspace.conversation.turns.events import broadcast_turn_appended
            from flowgate.workspace.conversation.turns.turn import turn_wire
            from flowgate.workspace.document.core import service as document_service
            row = turn_store.get_turn(doc_id, seq)
            if row is not None:
                broadcast_turn_appended(document_service.get_document(doc_id), {
                    "doc_id": doc_id, "head_seq": turn_store.current_head_seq(doc_id), "turn": turn_wire(row),
                    "changed": True})
        except Exception:  # noqa: BLE001 -- the next read of the conversation has it
            _log.warning("turn %s of %s was not sent again", seq, doc_id, exc_info=True)

    if not after_commit(send):
        send()
