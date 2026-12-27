"""What the screen is told about a turn by the edge level of the call that wrote it: its ``edge_context``.

Only what goes to a signed-in screen passes here. The turns an AI reads with its token are serialized without this
key, so neither a level nor a notice of it reaches an AI.
"""
from __future__ import annotations

import logging

from flowgate.interaction.chat.repository import chat_edge_calls

_log = logging.getLogger(__name__)


def for_screen(doc_id: str, turns: list[dict]) -> list[dict]:
    """Copies of ``turns`` (turn wires of one conversation), each with ``edge_context``: None for an ordinary turn,
    ``fallback`` true for an answer given without a level because it could not be read."""
    found: dict[int, dict] = {}
    try:
        found = chat_edge_calls.of_turns(doc_id, [turn["seq"] for turn in turns if turn.get("speaker") == "ai"])
    except Exception:  # noqa: BLE001 -- a conversation stays readable without the notice
        _log.warning("chat edge records of %s unavailable", doc_id, exc_info=True)
    return [{**turn, "edge_context": _context(found.get(turn["seq"]))} for turn in turns]


def _context(call: "dict | None") -> "dict | None":
    return {"fallback": True, "allow": None} if call and call["fallback"] else None
