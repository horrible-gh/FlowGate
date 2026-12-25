"""What a draft save means for the canvases of a definition: the main one and the inside of each subflow card.

A save replaces the stored draft as a whole, but a screen holds one canvas. ``widen`` turns a request that names its
canvas into the whole definition: the cards and arrows of the other canvases come from the stored draft (else the latest
revision) as they are, and a request that names a card or an arrow of theirs, or joins two of their cards, is refused.
Every later check of the save then judges the whole definition, as before.

A request that names no canvas is the whole definition. It is refused when it would drop a card inside a subflow
(``require_every_inner_card``): the caller did not read those cards and does not know that they would go. The server's
own edit of the canvases (``DraftRequest.planned``) read the whole definition: it says where each card goes.

``complete`` gives a new subflow card its start card, its end card and the arrow between them, and refuses a definition
that breaks a subflow rule. A request may bring the start and end card of a new subflow itself: they are joined by an
arrow too when nothing in the request leads from one to the other. A stored subflow keeps the arrows it is saved with.
A definition without a subflow passes all of this unchanged.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Mapping, Optional

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import draft_request as dr
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.graph_model import (
    DRAFT_EDGES_MAX,
    DRAFT_NODES_MAX,
    EDGE_ID_PREFIX,
    NODE_KEY_PREFIX,
    SUBFLOW_END_NODE_TYPE,
    SUBFLOW_FRAME_TYPES,
    SUBFLOW_NODE_TYPE,
    SUBFLOW_NODE_TYPES,
    SUBFLOW_START_NODE_TYPE,
)


def _error(field: str, reason: str) -> dict:
    return {"field": field, "reason": reason}


def stored_node(index: int, n: dict) -> dr.NodeInput:
    """A card as it is stored, for a request that keeps it."""
    return dr.NodeInput(
        index=index, node_key=n["node_key"], client_key=None, node_type=n["node_type"], doc_type=n.get("doc_type"),
        palette_item_id=n.get("palette_item_id"), label=n["label"], assignee_kind=n.get("assignee_kind"),
        assignee_user_id=n.get("assignee_user_id"), assignee_provider_id=n.get("assignee_provider_id"),
        subflow_key=n.get("subflow_key"), stored=True)


def stored_edge(index: int, e: dict) -> dr.EdgeInput:
    return dr.EdgeInput(index=index, edge_id=e["edge_id"], client_key=None, source=e["source"], target=e["target"],
                        condition=e.get("condition"))


def widen(req: dr.DraftRequest, current: Optional[dict], latest: Optional[dict]) -> dr.DraftRequest:
    """``req`` as the whole definition, each card with the subflow it is inside of. What the request itself does wrong
    is added to its ``errors``."""
    base = current or latest or {"nodes": [], "edges": []}
    stored = {n["node_key"]: n for record in (latest, current) if record for n in record["nodes"]}
    if req.canvas in (None, dr.MAIN_CANVAS) and not any(
            n.get("subflow_key") is not None or n["node_type"] in SUBFLOW_NODE_TYPES for n in stored.values()) \
            and not any(n.subflow_key is not None or n.node_type in SUBFLOW_NODE_TYPES for n in req.nodes):
        return req
    inside = None if req.canvas in (None, dr.MAIN_CANVAS) else req.canvas
    frames = subflow.frames(base["nodes"])
    if inside is not None and inside not in frames:
        return replace(req, errors=req.errors + [_error("canvas", "unknown_subflow")])
    errors: list[dict] = []
    canvases = req.planned.canvases if req.planned is not None else {}
    nodes = [_placed(n, stored.get(n.node_key), req.canvas is not None, inside, errors, canvases) for n in req.nodes]
    if req.canvas is None:
        return replace(req, nodes=nodes, errors=req.errors + errors)

    canvas_of = {n["node_key"]: n.get("subflow_key") for n in base["nodes"]}
    away_edges = [e for e in base["edges"] if canvas_of.get(e["source"]) != inside]
    away_ids = {e["edge_id"] for e in away_edges}
    errors += [_error(f"edges[{e.index}].edge_id", "not_on_this_canvas") for e in req.edges if e.edge_id in away_ids]
    # An end on a card of another canvas names a card that is there, so it is not unknown. An arrow with one such end
    # is refused as a crossing arrow (``complete``); one with two would change the arrows of a canvas not asked for.
    away_ends = {e.index: [f"edges[{e.index}].{end}" for end in ("source", "target")
                           if canvas_of.get(getattr(e, end), inside) != inside] for e in req.edges}
    known = {f for ends in away_ends.values() for f in ends}
    errors += [_error(f, "not_on_this_canvas") for ends in away_ends.values() if len(ends) == 2 for f in ends]
    asked = [e for e in req.errors if not (e["reason"] == "unknown_node_reference" and e["field"] in known)]

    all_nodes: list[dr.NodeInput] = []
    all_edges: list[dr.EdgeInput] = []
    for canvas in (None, *frames):
        if canvas == inside:
            all_nodes += nodes
            all_edges += req.edges
            continue
        all_nodes += [stored_node(len(req.nodes) + i, n) for i, n in enumerate(base["nodes"])
                      if n.get("subflow_key") == canvas]
        all_edges += [stored_edge(len(req.edges) + i, e) for i, e in enumerate(away_edges)
                      if canvas_of.get(e["source"]) == canvas]
    return replace(req, nodes=all_nodes, edges=all_edges, errors=asked + errors + _over_limit(all_nodes, all_edges))


def _placed(n: dr.NodeInput, stored: Optional[dict], named: bool, inside: Optional[str],
            errors: list[dict], canvases: Mapping) -> dr.NodeInput:
    """A card of the request with the subflow it is inside of: a stored card stays where it is unless the server's own
    edit moves it (``canvases``), a new one goes to the canvas of the request (``named``), else where it says."""
    f = f"nodes[{n.index}]"
    if stored is None:
        if named and n.subflow_key not in (None, inside):
            errors.append(_error(f"{f}.subflow_key", "not_on_this_canvas"))
        return replace(n, subflow_key=inside if named else n.subflow_key)
    own = canvases.get(n.node_key, stored.get("subflow_key"))
    if named and own != inside:
        errors.append(_error(f"{f}.node_key", "not_on_this_canvas"))
    elif n.subflow_key is not None and n.subflow_key != own:
        errors.append(_error(f"{f}.subflow_key", "cannot_change"))
    if n.node_type != stored["node_type"] and {n.node_type, stored["node_type"]} & set(SUBFLOW_NODE_TYPES):
        errors.append(_error(f"{f}.node_type", "cannot_change"))
    # a start or end card has no name of its own: what the request calls it is not stored
    label = stored["label"] if stored["node_type"] in SUBFLOW_FRAME_TYPES else n.label
    return replace(n, subflow_key=own, label=label)


def _over_limit(nodes: list, edges: list) -> list[dict]:
    return [_error(name, "too_many_items") for name, items, limit in
            (("nodes", nodes, DRAFT_NODES_MAX), ("edges", edges, DRAFT_EDGES_MAX)) if len(items) > limit]


def require_every_inner_card(flow_id: str, req: dr.DraftRequest, current: Optional[dict],
                             latest: Optional[dict]) -> None:
    """422 ``subflow_canvas_required``: a request that names no canvas leaves out cards inside a subflow."""
    if req.canvas is not None or req.planned is not None:
        return
    kept = {n.node_key for n in req.nodes}
    missing = [key for key in subflow.membership((current or latest or {}).get("nodes") or []) if key not in kept]
    if missing:
        raise GraphApiError(422, "subflow_canvas_required", {"flow_id": flow_id, "node_keys": missing})


def complete(flow_id: str, nodes: list[dict], edges: list[dict], key_map: dict[str, str], taken: set[str],
             new_key: Callable[[str, set], str]) -> list[dict]:
    """Add what each subflow card this save makes lacks of its start card, its end card and the way between them (in
    place) and answer them. Then the rules, each a 422 before anything is written: ``subflow_nested``,
    ``subflow_incomplete``, ``subflow_link_crosses``."""
    subflows = {n["node_key"]: n for n in nodes if n["node_type"] == SUBFLOW_NODE_TYPE}
    members = subflow.membership(nodes)
    if not subflows and not members and not any(n["node_type"] in SUBFLOW_FRAME_TYPES for n in nodes):
        return []
    nested = [key for key in subflows if key in members]
    if nested:
        raise GraphApiError(422, "subflow_nested", {"flow_id": flow_id, "node_keys": nested})
    created = _make_frames(nodes, edges, set(key_map.values()), taken, new_key)
    members = subflow.membership(nodes)
    _require_whole(flow_id, nodes, subflows, members)
    crossing = [e for e in edges if members.get(e["source"]) != members.get(e["target"])]
    if crossing:
        raise GraphApiError(422, "subflow_link_crosses", {
            "flow_id": flow_id, "arrows": [{"source": e["source"], "target": e["target"]} for e in crossing]})
    over = _over_limit(nodes, edges)
    if over:
        raise GraphApiError(422, "invalid_request", {"errors": over})
    return created


def _make_frames(nodes: list[dict], edges: list[dict], issued: set[str], taken: set[str],
                 new_key: Callable[[str, set], str]) -> list[dict]:
    """The start card, the end card and the arrow between them of each subflow card this save makes. ``edge_id`` is
    None when cards of the request already lead from the start to the end. A new subflow card that comes with only one
    of the two cards is left as it is: ``_require_whole`` refuses it."""
    created = []
    for key, frame in subflow.frames(nodes).items():
        if key not in issued or (frame.start is None) != (frame.end is None):
            continue
        start, end = frame.start, frame.end
        if not frame.whole:
            label = next(n["label"] for n in nodes if n["node_key"] == key)
            start, end = new_key(NODE_KEY_PREFIX, taken), new_key(NODE_KEY_PREFIX, taken)
            nodes += [{
                "node_key": node_key, "node_type": node_type, "doc_type": None, "palette_item_id": None,
                "label": label, "assignee_kind": None, "assignee_user_id": None, "assignee_provider_id": None,
                "subflow_key": key}
                for node_key, node_type in ((start, SUBFLOW_START_NODE_TYPE), (end, SUBFLOW_END_NODE_TYPE))]
        edge_id = next((e["edge_id"] for e in edges if (e["source"], e["target"]) == (start, end)), None)
        if edge_id is None and not subflow.connected(frame, edges):
            edge_id = new_key(EDGE_ID_PREFIX, taken)
            edges.append({"edge_id": edge_id, "source": start, "target": end, "condition": None})
        created.append({"node_key": key, "start_node_key": start, "end_node_key": end, "edge_id": edge_id})
    return created


def _require_whole(flow_id: str, nodes: list[dict], subflows: dict, members: dict[str, str]) -> None:
    """Every subflow card has exactly one start and one end card, and every card inside one has its subflow card."""
    count = {(key, node_type): 0 for key in subflows for node_type in SUBFLOW_FRAME_TYPES}
    stray = []
    for n in nodes:
        key = members.get(n["node_key"])
        if key not in subflows and (key is not None or n["node_type"] in SUBFLOW_FRAME_TYPES):
            stray.append(n["node_key"])
        elif n["node_type"] in SUBFLOW_FRAME_TYPES:
            count[key, n["node_type"]] += 1
    broken = [key for key in subflows if any(count[key, node_type] != 1 for node_type in SUBFLOW_FRAME_TYPES)]
    if stray or broken:
        raise GraphApiError(422, "subflow_incomplete",
                            {"flow_id": flow_id, "subflow_keys": broken, "node_keys": stray})
