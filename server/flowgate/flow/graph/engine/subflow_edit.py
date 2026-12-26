"""Edits that change more than one canvas at once: cards go into a subflow or come out of it, and a subflow is taken
away with the cards inside.

One edit is one draft save in one Flow guard (``graph_service.save_in_guard``): the membership of the cards, the arrows
of both canvases (``model.subflow_moves``) and the places of the moved cards (``model.subflow_places``) are written
together or not at all. No node key changes, so a card keeps its number, its documents and its settings. Every other
card keeps the place it is drawn at: one that has no stored place gets the one it is drawn at now, since the auto
layout would follow the new arrows. Only a caller that passes ``arrange`` (a chat) moves them, in the same guard.

Refused before anything is written, besides what every draft save refuses (run lock 409 ``graph_run_locked``, version,
protected cards):

- 422 ``subflow_nested``: a subflow card into a subflow; 422 ``subflow_card_fixed``: a requirement or bug card, the card
  bound to the root document, a start or end card.
- 422 ``invalid_request``: cards that are not on the canvas they are to leave.
- 409 ``subflow_card_started`` with ``reason``: ``card_started`` (a card that goes has started), ``subflow_running`` (a
  card inside is open or in review), ``next_card_started`` (a card that would get another way in has started).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Iterable, Optional

from flowgate.flow.graph.canvas import canvas
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine import graph_service, subflow_draft
from flowgate.flow.graph.engine.engine_router import read_ownership, require_graph_editable
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import draft_request as dr
from flowgate.flow.graph.model import subflow, subflow_moves
from flowgate.flow.graph.model.graph_model import (
    CLIENT_KEY_PREFIX,
    DRAFT_NODES_MAX,
    JOIN_NODE_TYPE,
    ROOT_DOC_TYPES,
    SUBFLOW_FRAME_TYPES,
    SUBFLOW_NODE_TYPE,
)
from flowgate.flow.graph.model.subflow_places import places
from flowgate.flow.graph.ports import run_state_ports
from flowgate.flow.graph.projection.flow_snapshot import registered_doc_types
from flowgate.flow.graph.store import assignment_store, definition_store, layout_store, line_store

STARTED = "subflow_card_started"
FIXED = "subflow_card_fixed"
CARD_STARTED, SUBFLOW_RUNNING, NEXT_CARD_STARTED = "card_started", "subflow_running", "next_card_started"

# The join card as a person's palette and a chat's placement make it.
JOIN_PALETTE_ID = "join"
JOIN_NAMES = {"ko": "합류", "en": "Join", "ja": "合流"}

_MOVE_FIELDS = {"draft_version", "cards", "subflow"}


# ── the requests ─────────────────────────────────────────────────────────────

def parse_move(body: Any) -> tuple[Optional[int], list[str], Optional[str], list[dict]]:
    """``(draft_version, cards, subflow, errors)`` of ``{"draft_version", "cards": [node_key], "subflow": node_key |
    null}``. ``subflow`` has to be there: null takes the cards out."""
    version, errors = dr.parse_version(body)
    if not isinstance(body, dict):
        return None, [], None, errors
    errors += [{"field": name, "reason": "unknown_field"} for name in sorted(set(body) - _MOVE_FIELDS)]
    cards, target = body.get("cards"), body.get("subflow")
    if not isinstance(cards, list) or not cards:
        errors.append({"field": "cards", "reason": "not_a_list_of_node_keys"})
        cards = []
    elif len(cards) > DRAFT_NODES_MAX:
        errors.append({"field": "cards", "reason": "too_many_items"})
        cards = []
    seen: set[str] = set()
    for index, key in enumerate(cards):
        if not isinstance(key, str) or not key:
            errors.append({"field": f"cards[{index}]", "reason": "not_a_node_key"})
        elif key in seen:
            errors.append({"field": f"cards[{index}]", "reason": "duplicate"})
        else:
            seen.add(key)
    if "subflow" not in body or (target is not None and (not isinstance(target, str) or not target)):
        errors.append({"field": "subflow", "reason": "not_a_node_key_or_null"})
    return version, cards, target, errors


def parse_query_version(value: Optional[str]) -> tuple[Optional[int], list[dict]]:
    """``draft_version`` of a query string."""
    number = int(value) if value is not None and value.isascii() and value.isdigit() else None
    return dr.parse_version({"draft_version": number})


# ── the edits ────────────────────────────────────────────────────────────────

def move_cards(group: dict, user_id: str, draft_version: int, cards: list[str], subflow_key: Optional[str],
               client_id: Optional[str] = None, locale: Optional[str] = None, *,
               arrange: Optional[Callable[[dict, dict, dict], dict]] = None) -> dict:
    """``cards`` of the main canvas go into the subflow ``subflow_key``, or (None) cards inside one subflow come out.
    ``arrange(record, drawn, answer)``: called once the move is saved, in the same guard, with the definition before the
    move and where the cards of both canvases were drawn (``{canvas: {node_key: (x, y)}}``); returns the answer."""
    flow_id = group["group_id"]
    graph_service.require_writable(flow_id)
    registered = registered_doc_types(group.get("project_id"))

    def body() -> dict:
        record, version = _definition(flow_id, draft_version)
        frame = _frame_of_move(flow_id, record, cards, subflow_key)
        _require_not_started(flow_id, record, frame, cards)
        drawing = _drawing(flow_id, record)
        if subflow_key is None:
            subflow_moves.take_out(drawing, frame, cards)
        else:
            subflow_moves.put_in(drawing, frame, cards, _discarded(flow_id))
        drawn = canvas.drawn_positions(flow_id, None, frame.key)
        out = _save(group, user_id, record, version, drawing, client_id, registered, locale, frame, drawn, cards,
                    into=subflow_key is not None)
        if arrange is not None:
            out = arrange(record, drawn, out)
        return {"flow_id": flow_id, "subflow": subflow_key, "moved": cards, **out}

    return with_flow_guard(flow_id, body)


def remove_subflow(group: dict, user_id: str, draft_version: Optional[int], subflow_key: str,
                   client_id: Optional[str] = None, locale: Optional[str] = None, *,
                   judge: Optional[Callable[[dict, subflow.Frame], None]] = None) -> dict:
    """The subflow card goes with every card inside, and the cards before and after it are joined. A card inside that
    a person may not delete refuses it all. ``judge(record, frame)``: a stricter judgement of the caller (a chat's), made
    first in the same guard. ``draft_version`` None: whatever the guard reads."""
    flow_id = group["group_id"]
    graph_service.require_writable(flow_id)
    registered = registered_doc_types(group.get("project_id"))

    def body() -> dict:
        from flowgate.flow.graph.run import editing
        record, version = _definition(flow_id, draft_version)
        frame = _frame(flow_id, record, subflow_key)
        if judge is not None:
            judge(record, frame)
        _refuse_started(flow_id, frame, CARD_STARTED, set(frame.members) & editing.protected_cards(flow_id))
        drawing = _drawing(flow_id, record)
        subflow_moves.take_away(drawing, frame)
        drawn = canvas.drawn_positions(flow_id, None)
        out = _save(group, user_id, record, version, drawing, client_id, registered, locale, frame, drawn)
        return {"flow_id": flow_id, "subflow": subflow_key,
                "removed_node_keys": [n["node_key"] for n in record["nodes"] if n["node_key"] in drawing.gone], **out}

    return with_flow_guard(flow_id, body)


# ── reading and judging, in the guard ────────────────────────────────────────

def _definition(flow_id: str, draft_version: Optional[int]) -> tuple[dict, int]:
    """The draft (else the latest revision) an edit may change now, and its version."""
    graph_service.require_writable(flow_id)
    require_graph_editable(flow_id, read_ownership(flow_id))
    run_state_ports.require_editable(flow_id)
    draft = definition_store.draft(flow_id)
    version = draft["draft_version"] if draft else 0
    if draft_version is not None and draft_version != version:
        raise graph_service.version_conflict(flow_id, draft_version, draft)
    latest = None if draft else definition_store.latest_revision_no(flow_id)
    record = draft or (definition_store.revision(flow_id, latest) if latest else None)
    return record or {"nodes": [], "edges": []}, version


def _frame(flow_id: str, record: dict, subflow_key: str) -> subflow.Frame:
    frame = subflow.frames(record["nodes"]).get(subflow_key)
    if frame is None:
        raise GraphApiError(404, "subflow_not_found", {"flow_id": flow_id, "subflow_key": subflow_key})
    if not frame.whole:
        raise GraphApiError(422, "subflow_incomplete",
                            {"flow_id": flow_id, "subflow_keys": [subflow_key], "node_keys": []})
    return frame


def _frame_of_move(flow_id: str, record: dict, cards: list[str], subflow_key: Optional[str]) -> subflow.Frame:
    """The subflow the cards go into or come out of, once the cards themselves may go."""
    by_key = {n["node_key"]: n for n in record["nodes"]}
    missing = [key for key in cards if key not in by_key]
    if missing:
        raise GraphApiError(404, "node_not_found", {"flow_id": flow_id, "node_key": missing[0], "node_keys": missing})
    frame = _frame(flow_id, record, subflow_key) if subflow_key is not None else None
    nested = [key for key in cards if by_key[key]["node_type"] == SUBFLOW_NODE_TYPE]
    if nested and frame is not None:
        raise GraphApiError(422, "subflow_nested", {"flow_id": flow_id, "node_keys": nested})
    bound = (assignment_store.root_binding(flow_id) or {}).get("node_key")
    fixed = [key for key in cards if key == bound or by_key[key]["node_type"] in SUBFLOW_FRAME_TYPES
             or by_key[key].get("doc_type") in ROOT_DOC_TYPES]
    if fixed:
        raise GraphApiError(422, FIXED, {"flow_id": flow_id, "node_keys": fixed})
    inside = [by_key[key].get("subflow_key") for key in cards]
    if frame is not None:
        wrong = [(i, "not_on_main_canvas") for i, key in enumerate(inside) if key is not None]
    else:
        first = next((key for key in inside if key is not None), None)
        wrong = [(i, "not_in_a_subflow" if key is None else "not_on_one_canvas")
                 for i, key in enumerate(inside) if key is None or key != first]
    if wrong:
        raise GraphApiError(422, "invalid_request", {
            "errors": [{"field": f"cards[{index}]", "reason": reason} for index, reason in wrong]})
    return frame or _frame(flow_id, record, inside[0])


def _refuse_started(flow_id: str, frame: subflow.Frame, reason: str, keys: Iterable[str]) -> None:
    keys = sorted(keys)
    if keys:
        raise GraphApiError(409, STARTED, {"flow_id": flow_id, "subflow_key": frame.key, "reason": reason,
                                           "node_keys": keys})


def _require_not_started(flow_id: str, record: dict, frame: subflow.Frame, cards: list[str]) -> None:
    """No card that goes has started, nothing works inside the subflow, and what follows it has not started."""
    from flowgate.flow.graph.run import editing
    started = editing.cards_in(flow_id, editing.STARTED) | editing.protected_cards(flow_id)
    _refuse_started(flow_id, frame, CARD_STARTED, started & set(cards))
    _refuse_started(flow_id, frame, SUBFLOW_RUNNING,
                    editing.cards_in(flow_id, ("open", "review")) & set(frame.members))
    _refuse_started(flow_id, frame, NEXT_CARD_STARTED, _started_after(record, frame, started))


def _started_after(record: dict, frame: subflow.Frame, started: set[str]) -> set[str]:
    """The cards after the subflow card that have started; a subflow has once a card inside it has."""
    frames = subflow.frames(record["nodes"])
    following = {e["target"] for e in record["edges"] if e["source"] == frame.key}
    return {key for key in following if key in started or (key in frames and started & set(frames[key].members))}


def frame_taking_cards(flow_id: str, record: dict, subflow_key: str) -> subflow.Frame:
    """The subflow ``subflow_key`` of ``record`` when new cards may still go inside it: 404 ``subflow_not_found``, 409
    ``subflow_card_started`` (``next_card_started``) once its end card or a card after the subflow has started."""
    from flowgate.flow.graph.run import editing
    frame = _frame(flow_id, record, subflow_key)
    started = editing.cards_in(flow_id, editing.STARTED) | editing.protected_cards(flow_id)
    _refuse_started(flow_id, frame, NEXT_CARD_STARTED,
                    _started_after(record, frame, started) | started & {frame.end})
    return frame


def _discarded(flow_id: str) -> frozenset:
    from flowgate.flow.graph.run import discard
    return discard.discarded(flow_id)


# ── saving ───────────────────────────────────────────────────────────────────

def _drawing(flow_id: str, record: dict) -> subflow_moves.Drawing:
    return subflow_moves.Drawing(record, line_store.edge_order(flow_id), line_store.mainlines(flow_id))


def _request(record: dict, version: int, d: subflow_moves.Drawing, locale: Optional[str]) -> dr.DraftRequest:
    """The whole definition as the edit leaves it."""
    kept, new = d.kept_ids(), d.new_arrows()
    nodes = [replace(subflow_draft.stored_node(i, n), subflow_key=d.canvas[n["node_key"]])
             for i, n in enumerate(n for n in record["nodes"] if n["node_key"] in d.canvas)]
    label = JOIN_NAMES.get(locale or "ko", JOIN_NAMES["en"])
    nodes += [dr.NodeInput(index=len(nodes) + i, node_key=None, client_key=key, node_type=JOIN_NODE_TYPE,
                           doc_type=None, palette_item_id=JOIN_PALETTE_ID, label=label, subflow_key=d.canvas[key])
              for i, key in enumerate(d.joins)]
    edges = [subflow_draft.stored_edge(i, e)
             for i, e in enumerate(e for e in record["edges"] if e["edge_id"] in kept)]
    drawn = [(f"{CLIENT_KEY_PREFIX}arrow{i}", a) for i, a in enumerate(new, start=1)]
    edges += [dr.EdgeInput(index=len(edges) + i, edge_id=None, client_key=key, source=a.source, target=a.target,
                           condition=a.condition) for i, (key, a) in enumerate(drawn)]
    return dr.DraftRequest(draft_version=version, nodes=nodes, edges=edges, planned=dr.CanvasEdit(
        canvases={n.node_key: n.subflow_key for n in nodes if n.node_key is not None},
        replaces={key: a.place for key, a in drawn if a.place is not None}))


def _save(group: dict, user_id: str, record: dict, version: int, d: subflow_moves.Drawing, client_id: Optional[str],
          registered: set[str], locale: Optional[str], frame: subflow.Frame, drawn: dict, moved: Iterable[str] = (),
          *, into: bool = False) -> dict:
    """Write the edit and the places. ``drawn``: where the cards of each canvas it touches are drawn before it."""
    from flowgate.flow.graph.run import editing
    flow_id = group["group_id"]
    d.finish()
    _refuse_started(flow_id, frame, NEXT_CARD_STARTED,
                    (d.led_another_way() - {frame.start, frame.end}) & editing.protected_cards(flow_id))
    main = {key: at for key, at in drawn[None].items() if key not in d.gone}
    placed = places(d, frame, moved, main, drawn.get(frame.key, {}), into)
    request = _request(record, version, d, locale)
    saved = graph_service.save_in_guard(group, user_id, request, client_id, registered, locale, join_rule=True)
    key_map = saved["key_map"]
    for at in (main, drawn.get(frame.key, {})):
        for key, (x, y) in at.items():
            if key not in placed:
                layout_store.save_position_if_absent(flow_id, key, x, y)
    positions = [{"node_key": key_map.get(key, key), "x": x, "y": y} for key, (x, y) in placed.items()]
    for at in positions:
        layout_store.save_position(flow_id, at["node_key"], at["x"], at["y"], user_id)
    kept = d.kept_ids()
    return {
        "draft_version": saved["draft_version"],
        "joins": [key_map[key] for key in d.joins],
        "positions": positions,
        "added_edges": [{"edge_id": key_map[e.client_key], "source": key_map.get(e.source, e.source),
                         "target": key_map.get(e.target, e.target)} for e in request.edges if e.client_key],
        "removed_edge_ids": [e["edge_id"] for e in record["edges"] if e["edge_id"] not in kept],
    }
