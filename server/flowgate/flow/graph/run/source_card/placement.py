"""Where a card of source changes goes on the first line of a Flow, and a definition with it put in. Pure: no storage.

The card goes right after the last card of the first line that has started, and takes over the arrow from there to the
next card: what follows waits for the card, and the card before it keeps the arrow into it. The new arrow stands where
the one it takes over stood, so every line stays on its cards.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Optional

from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.graph_model import ROOT_DOC_TYPES, SOURCE_CARD_PALETTE_IDS


@dataclass(frozen=True)
class Place:
    anchor: Optional[str]       # the card it goes after; None: it stands alone
    arrow: Optional[dict]       # the arrow out of ``anchor`` it takes over; None: nothing follows


@dataclass(frozen=True)
class Spliced:
    nodes: list
    edges: list
    replaces: dict              # new arrow id -> the stored arrow whose place it takes
    moved: dict                 # target -> True: the arrows out of the anchor that now leave the card


def _nexts(record: dict, arrows: Iterable[tuple]) -> dict[str, list[tuple]]:
    main = subflow.canvas_keys(record["nodes"])
    out: dict[str, list[tuple]] = {}
    for edge_id, source, target in arrows:
        if source in main and target in main:
            out.setdefault(source, []).append((edge_id, target))
    return out


def head_of(record: dict, nexts: Mapping[str, list], bound: Optional[str]) -> Optional[str]:
    """The first card of the first line: the card of the Flow's root, else a connected root card, else the first card
    of source changes."""
    main = subflow.canvas_keys(record["nodes"])
    if bound in main:
        return bound
    reached = {target for arrows in nexts.values() for _edge, target in arrows}
    starts = [n for n in record["nodes"] if n["node_key"] in main and n["node_key"] not in reached]
    roots = [n["node_key"] for n in starts if n["node_type"] == "document" and n.get("doc_type") in ROOT_DOC_TYPES
             and nexts.get(n["node_key"])]
    made = [n["node_key"] for n in starts if n.get("palette_item_id") in SOURCE_CARD_PALETTE_IDS]
    return next(iter(roots + made), None)


def first_line(record: dict, arrows: Iterable[tuple], mainlines: Mapping[str, str], bound: Optional[str]) -> list[str]:
    """The cards of the first line on the main canvas. ``arrows``: ``(edge id, source, target)`` in connection order;
    ``mainlines``: branch card -> the card its line goes on to."""
    nexts = _nexts(record, arrows)
    key, chain = head_of(record, nexts, bound), []
    while key is not None and key not in chain:
        chain.append(key)
        targets = [target for _edge, target in nexts.get(key, ())]
        chosen = mainlines.get(key)
        key = chosen if chosen in targets else next(iter(targets), None)
    return chain


def find(record: dict, arrows: Iterable[tuple], mainlines: Mapping[str, str], bound: Optional[str],
         started: Iterable[str]) -> Place:
    """``started``: the cards the run has started, without the discarded ones."""
    arrows = list(arrows)
    chain = first_line(record, arrows, mainlines, bound)
    if not chain:
        return Place(None, None)
    begun = set(started)
    begun |= subflow.entered(record["nodes"], begun)
    at = max((i for i, key in enumerate(chain) if key in begun), default=0)
    if at + 1 == len(chain):
        return Place(chain[at], None)
    edge_id = next(e for e, source, target in arrows if source == chain[at] and target == chain[at + 1])
    return Place(chain[at], next(dict(e) for e in record["edges"] if e["edge_id"] == edge_id))


def _after(nodes: list, anchor: Optional[str], node: dict) -> list:
    at = next((i + 1 for i, n in enumerate(nodes) if n["node_key"] == anchor), len(nodes))
    return [*nodes[:at], dict(node), *nodes[at:]]


def splice(nodes: list, edges: list, place: Place, node: dict, in_id: str, out_id: str,
           known: Optional[Iterable[dict]] = None) -> Spliced:
    """``nodes`` / ``edges`` with ``node`` put in at ``place``.

    ``known``: the arrows of the revision the place was found in, when this is the Flow's draft. An arrow a person drew
    out of the anchor since then leaves the card instead: the anchor's next card has started once the card is there, and
    a card may not be put after such a card."""
    out_nodes = _after(nodes, place.anchor, node)
    if place.anchor is None or all(n["node_key"] != place.anchor for n in nodes):
        return Spliced(out_nodes, [dict(e) for e in edges], {}, {})
    taken = place.arrow["edge_id"] if place.arrow else None
    stays = {(e["edge_id"], e["target"]) for e in known or () if e["source"] == place.anchor and e["edge_id"] != taken}

    def moves(e: dict) -> bool:
        if e["source"] != place.anchor:
            return False
        return (e["edge_id"], e["target"]) not in stays if known is not None else e["edge_id"] == taken

    entering = {"edge_id": in_id, "source": place.anchor, "target": node["node_key"],
                "condition": place.arrow.get("condition") if place.arrow else None}
    out_edges, moved, replaces = [], {}, {}
    for e in edges:
        if not moves(e):
            out_edges.append(dict(e))
            continue
        if not moved:
            out_edges.append(entering)
            replaces[in_id] = e["edge_id"]
        same = place.arrow is not None and (e["edge_id"], e["target"]) == (taken, place.arrow["target"])
        out_edges.append({"edge_id": out_id if same else e["edge_id"], "source": node["node_key"], "target": e["target"],
                          "condition": None if same else e.get("condition")})
        moved[e["target"]] = True
    if not moved:
        out_edges.append(entering)
    return Spliced(out_nodes, out_edges, replaces, moved)
