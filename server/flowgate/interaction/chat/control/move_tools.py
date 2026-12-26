"""The chat's card move between canvases: ``POST /api/v2/chat/flows/{flow_id}/nodes/move`` and the API tool
``move_flow_cards``.

Cards of the main canvas go into a subflow, or cards inside one come out of it. It is the Canvas's own edit
(``subflow_edit.move_cards``: its checks, its arrows, its places, one draft save in one Flow guard), judged as the AI's.
Unlike a person's move, untidy cards of both canvases are then tidied, as a chat's placement does (``tidying``).
A chat may leave ``draft_version`` out: the edit then takes the draft its guard reads. Edit mode only.
"""
from __future__ import annotations

from functools import partial
from typing import Any, Optional

from flowgate.flow.graph.engine import subflow_edit
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import card_layout, card_tidy, subflow
from flowgate.flow.graph.run import editing
from flowgate.flow.graph.store import definition_store, layout_store

from flowgate.interaction.chat.control import authz, service, tidying

TOOL = "move_flow_cards"
DESCRIPTION = (
    "Move cards of this chat's Flow into a subflow or out of it (edit mode only). `subflow`: the subflow card's node_key "
    "puts main canvas cards inside; null takes cards of one subflow out to the main canvas. Only waiting cards move. "
    "The cards before and after a moved card are joined by the server. Untidy cards on the main canvas and inside the "
    "subflow are tidied: `layout.tidied` lists them; place_flow_cards with cards [] and layout {\"undo_id\": \"last\", "
    "\"user_words\": \"...\"} puts them back, only when the user asks for it after the move. `names` is what to call each card in your answer to the user, never its node_key. Numbers, documents and "
    "settings go with the card. The answer lists `positions`, "
    "`added_edges`, `removed_edge_ids` and new join cards (`joins`). Refused, nothing changed: 422 subflow_nested (a subflow into a subflow), 422 "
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


def _tidy_both(flow_id: str, user_id: str, record: dict, drawn: dict, answer: dict) -> dict:
    """In the move's guard: each canvas the move touched is tidied when the move left it untidy, in the direction it had
    before the move. One undo holds the places of both, the moved cards included."""
    after = definition_store.draft(flow_id)
    saved = layout_store.positions(flow_id)
    added = [(e["source"], e["target"]) for e in answer["added_edges"]]
    frames = subflow.frames(after["nodes"])
    moved: dict = {}
    for canvas, points in drawn.items():
        was = _arrows(record, subflow.canvas_keys(record["nodes"], canvas))
        judged = card_tidy.judge(was, points)
        plan = service.layout_plan(user_id, was, points, {}, judged.direction or card_layout.HORIZONTAL, canvas)
        on_canvas = subflow.canvas_keys(after["nodes"], canvas)
        keys = [n["node_key"] for n in after["nodes"] if n["node_key"] in on_canvas and n["node_key"] in saved]
        moved |= tidying.settle(keys, _arrows(after, on_canvas), {k: saved[k] for k in keys}, plan,
                                frames[canvas].start if canvas is not None else None, added)
    undo_id = tidying.save(flow_id, user_id, moved, saved)
    placed = [at["node_key"] for at in answer["positions"]]
    spots = {**saved, **moved}
    return {**answer, "names": tidying.names(flow_id, after["nodes"], {*placed, *moved}),
            "positions": [{"node_key": key, "x": spots[key][0], "y": spots[key][1]} for key in placed],
            "layout": {"tidied": sorted(set(moved) - set(placed)), "undo_id": undo_id}}


def _arrows(record: dict, keys: set) -> list[tuple[str, str]]:
    return [(e["source"], e["target"]) for e in record["edges"] if e["source"] in keys and e["target"] in keys]


def change(caller, body: Any, locale: Optional[str] = None) -> dict:
    """The move of both transports. ``caller``: a chat in edit mode (``authz.caller_from_*`` with ``write``)."""
    named = not isinstance(body, dict) or body.get("draft_version") is not None
    version, cards, target, errors = subflow_edit.parse_move(body if named else {**body, "draft_version": 0})
    if errors:
        raise GraphApiError(422, "invalid_request", {"errors": errors})
    with editing.acting_as(editing.AI):
        return subflow_edit.move_cards(
            caller.group, caller.scope.user_id, version if named else None, cards, target, None, locale,
            arrange=partial(_tidy_both, caller.group["group_id"], caller.scope.user_id))


def call(run, tool_input):
    from flowgate.interaction.chat.control import tools

    def handle():
        flow_id, body = tools._split(tool_input if tool_input is not None else {})
        caller = authz.caller_from_run(run, flow_id or (run or {}).get("group_id"), write=True)
        return change(caller, body, (run or {}).get("locale"))
    return tools._result(handle)


def descriptors():
    return [{"name": TOOL, "description": DESCRIPTION, "schema": SCHEMA, "handler": call}]
