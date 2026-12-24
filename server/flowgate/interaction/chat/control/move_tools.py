"""The chat's card move between canvases: ``POST /api/v2/chat/flows/{flow_id}/nodes/move`` and the API tool
``move_flow_cards``.

Cards of the main canvas go into a subflow, or cards inside one come out of it. It is the Canvas's own edit
(``subflow_edit.move_cards``: its checks, its arrows, its places, one draft save in one Flow guard), judged as the AI's.
A chat may leave ``draft_version`` out: the edit then takes the draft its guard reads. Edit mode only.
"""
from __future__ import annotations

from typing import Any, Optional

from flowgate.flow.graph.engine import subflow_edit
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.run import editing

from flowgate.interaction.chat.control import authz

TOOL = "move_flow_cards"
DESCRIPTION = (
    "Move cards of this chat's Flow into a subflow or out of it (edit mode only). `subflow`: the subflow card's node_key "
    "puts main canvas cards inside; null takes cards of one subflow out to the main canvas. Only waiting cards move. "
    "The cards before and after a moved card are joined by the server and no other card changes position; numbers, "
    "documents and settings go with the card. The answer lists `positions`, `added_edges`, `removed_edge_ids` and new "
    "join cards (`joins`). Refused, nothing changed: 422 subflow_nested (a subflow into a subflow), 422 "
    "subflow_card_fixed (a requirement, bug, start or end card), 404 subflow_not_found, 409 subflow_card_started "
    "(`reason`), 409 graph_run_locked (the Flow runs, is paused or is stopping)."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "flow_id": {"type": "string", "minLength": 1, "description": "This chat's Flow (its group id); defaults to it."},
        "cards": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1},
                  "description": "node_keys of the cards that move, all on one canvas."},
        "subflow": {"type": ["string", "null"], "description": "The subflow card's node_key; null: out to the main canvas."},
        "draft_version": {"type": "integer", "minimum": 0,
                          "description": "Optional: refuse the move (409) when the draft is no longer this version."},
    },
    "required": ["cards", "subflow"],
    "additionalProperties": False,
}


def change(caller, body: Any, locale: Optional[str] = None) -> dict:
    """The move of both transports. ``caller``: a chat in edit mode (``authz.caller_from_*`` with ``write``)."""
    named = not isinstance(body, dict) or body.get("draft_version") is not None
    version, cards, target, errors = subflow_edit.parse_move(body if named else {**body, "draft_version": 0})
    if errors:
        raise GraphApiError(422, "invalid_request", {"errors": errors})
    with editing.acting_as(editing.AI):
        return subflow_edit.move_cards(caller.group, caller.scope.user_id, version if named else None, cards, target,
                                       None, locale)


def call(run, tool_input):
    from flowgate.interaction.chat.control import tools

    def handle():
        flow_id, body = tools._split(tool_input if tool_input is not None else {})
        caller = authz.caller_from_run(run, flow_id or (run or {}).get("group_id"), write=True)
        return change(caller, body, (run or {}).get("locale"))
    return tools._result(handle)


def descriptors():
    return [{"name": TOOL, "description": DESCRIPTION, "schema": SCHEMA, "handler": call}]
