"""The lines of a definition with subflows, told with the cards as they are stored. Pure: no storage, no guard.

Lines are computed over the expanded definition (``subflow.expand``), as the run sees them. The Canvas, the join rule
and the line choices name the stored cards, so the names are put back: an arrow into a subflow card is the arrow into
its start card, an arrow out of it the arrow out of its end card, and a subflow card is on its start card's line.
A definition without a subflow goes to ``line_model.compute`` as it is. A run asks ``expanded``: the same lines with the
names of the expanded definition.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Iterable, Mapping, Optional

from flowgate.flow.graph.model import line_model, subflow


def expanded(nodes: Iterable[dict], edges: Iterable[dict], mainlines: Optional[Mapping[str, str]] = None,
             pins: Optional[Mapping[int, str]] = None, order: Optional[Mapping[str, int]] = None, *,
             keep_unconnected: bool = False) -> line_model.Lines:
    """The lines with the names a run uses: those of the expanded definition, where the start and end cards stand for
    the subflow card. ``nodes`` / ``edges`` are the stored ones and the choices may name stored cards. The numbers are
    the ones ``compute`` tells."""
    nodes, edges = list(nodes), list(edges)
    found = {key: frame for key, frame in subflow.frames(nodes).items() if frame.whole}
    if not found:
        return line_model.compute(nodes, edges, mainlines, pins, order)
    pinned = set((pins or {}).values())
    if not keep_unconnected:
        nodes = _without_unlinked(nodes, edges, found, pinned)
    record = subflow.expand({"nodes": nodes, "edges": edges}, keep_unconnected=keep_unconnected)

    def start_of(key: str) -> str:
        return found[key].start if key in found else key

    def end_of(key: str) -> str:
        return found[key].end if key in found else key

    return line_model.compute(
        record["nodes"], record["edges"],
        {end_of(source): start_of(target) for source, target in (mainlines or {}).items()},
        {number: start_of(head) for number, head in (pins or {}).items()}, order)


def compute(nodes: Iterable[dict], edges: Iterable[dict], mainlines: Optional[Mapping[str, str]] = None,
            pins: Optional[Mapping[int, str]] = None, order: Optional[Mapping[str, int]] = None, *,
            keep_unconnected: bool = False) -> line_model.Lines:
    """As ``line_model.compute``. ``keep_unconnected``: also the cards inside a subflow that no run takes (the join
    rule judges them too; the numbers a person sees leave them out, as a card no run takes must not move a number)."""
    nodes, edges = list(nodes), list(edges)
    lines = expanded(nodes, edges, mainlines, pins, order, keep_unconnected=keep_unconnected)
    found = {key: frame for key, frame in subflow.frames(nodes).items() if frame.whole}
    if not found:
        return lines
    ends = {e["edge_id"]: (e["source"], e["target"]) for e in edges}
    card_of = {end: key for key, frame in found.items() for end in (frame.start, frame.end)}
    members = subflow.membership(nodes)

    def across(source: str, target: str) -> bool:
        return members.get(source) != members.get(target)

    line_of = dict(lines.line_of)
    for key, frame in found.items():
        line_of[key] = lines.line_of.get(frame.start)

    def main_name(key: str, crosses: bool) -> str:
        return card_of[key] if crosses and key in card_of else key

    return replace(
        lines, line_of=line_of,
        aliases={key: frame.start for key, frame in found.items()},
        mainlines={main_name(s, across(s, t)): main_name(t, across(s, t)) for s, t in lines.mainlines.items()},
        violations=[{**v, "node_key": card_of.get(v["node_key"], v["node_key"])} for v in lines.violations],
        edges=[(edge_id, *ends[edge_id]) for edge_id, _s, _t in lines.edges if edge_id in ends])


def _without_unlinked(nodes: list[dict], edges: list[dict], found: Mapping[str, subflow.Frame],
                      pinned: set[str]) -> list[dict]:
    """The nodes without the subflows that no arrow of the main canvas touches: like any card without an arrow they
    are on no line (the only card of the main canvas and a pinned one are)."""
    linked = {end for e in edges for end in (e["source"], e["target"])}
    main = subflow.canvas_keys(nodes)
    away = {key for key, frame in found.items()
            if key not in linked and len(main) > 1 and not pinned & {key, frame.start}}
    return [n for n in nodes if n["node_key"] not in away and n.get("subflow_key") not in away]


def canvas_wire(lines: line_model.Lines, nodes: Iterable[dict], subflow_key: Optional[str]) -> dict:
    """``Lines.as_wire`` for one canvas (``subflow_key`` None: the main one): its cards, its arrows and the lines
    they are on. A line whose first card is on another canvas has no ``head_node_key`` here."""
    keys = subflow.canvas_keys(nodes, subflow_key)
    heads = {start: key for key, start in lines.aliases.items()} if subflow_key is None else {}
    arrows = {edge_id for edge_id, source, target in lines.edges if source in keys and target in keys}
    numbers = {lines.line_of.get(key) for key in keys}
    wire = lines.as_wire()
    shown = []
    for line in wire["lines"]:
        head = heads.get(line["head_node_key"], line["head_node_key"])
        edge_ids = [e for e in line["edge_ids"] if e in arrows]
        if edge_ids or line["line_no"] in numbers:
            shown.append({**line, "head_node_key": head if head in keys else None, "edge_ids": edge_ids})
    return {**wire, "lines": shown,
            "mainlines": [m for m in wire["mainlines"] if m["source"] in keys and m["target"] in keys],
            "violations": [v for v in wire["violations"] if v["node_key"] in keys]}
