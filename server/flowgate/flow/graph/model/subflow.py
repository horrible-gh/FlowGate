"""Subflows of a definition. Pure: no storage, no guard.

A subflow is a card of the main canvas (``subflow``) and the cards inside it. All of them are cards of one stored
definition; a card inside carries ``subflow_key``, the node key of the subflow card. Inside there is always one start
card and one end card.

- ``membership`` / ``frames``: which card is inside which subflow, and each subflow with its start and end card.
- ``expand``: the definition as a run takes it. ``before -> subflow`` becomes ``before -> start``, ``subflow -> after``
  becomes ``end -> after`` (the arrows keep their ids) and the subflow card is gone. A card inside that the start does
  not reach, or that does not reach the end, is left out. A subflow in which nothing joins the start to the end is
  passed straight through: one arrow start -> end (``PASS_EDGE_PREFIX``) stands in for its cards.
- ``counted_cards`` / ``progress``: what the subflow card shows for the cards inside.

The state of a subflow is computed from its cards and never stored. The counts take only the cards on a way from start
to end; the state takes every card inside, so a card that needs a person shows wherever it is. ``STATES`` lists every
name, the first that holds wins. Which cards are in conflict or need a person is the caller's to tell
(``canvas.subflow_view``), from the run.

- ``end_waits``: what an end card waits for when a card inside its subflow is discarded.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Optional

from flowgate.flow.graph.model.graph_model import (
    SUBFLOW_END_NODE_TYPE,
    SUBFLOW_NODE_TYPE,
    SUBFLOW_START_NODE_TYPE,
)

CONFLICT = "conflict"
MERGING = "merging"
INTERVENTION = "intervention"
RUNNING = "running"
DONE = "done"
WAITING = "waiting"
STATES = (CONFLICT, MERGING, INTERVENTION, RUNNING, DONE, WAITING)

PASS_EDGE_PREFIX = "pass:"


@dataclass(frozen=True)
class Frame:
    """A subflow card with its start and end card (None: the definition lacks it)."""
    key: str
    start: Optional[str]
    end: Optional[str]
    members: tuple          # tuple[str, ...]: every card inside, the start and end card included, in stored order

    @property
    def whole(self) -> bool:
        return self.start is not None and self.end is not None


def membership(nodes: Iterable[dict]) -> dict[str, str]:
    """``{node_key: subflow_key}`` of the cards inside a subflow."""
    return {n["node_key"]: n["subflow_key"] for n in nodes if n.get("subflow_key") is not None}


def frames(nodes: Iterable[dict]) -> dict[str, Frame]:
    """``{subflow_key: Frame}`` of the subflow cards, in stored order."""
    nodes = list(nodes)
    inside: dict[str, list[dict]] = {}
    for n in nodes:
        if n.get("subflow_key") is not None:
            inside.setdefault(n["subflow_key"], []).append(n)

    def first(members: list[dict], node_type: str) -> Optional[str]:
        return next((m["node_key"] for m in members if m["node_type"] == node_type), None)

    out = {}
    for n in nodes:
        if n["node_type"] == SUBFLOW_NODE_TYPE:
            members = inside.get(n["node_key"], [])
            out[n["node_key"]] = Frame(n["node_key"], first(members, SUBFLOW_START_NODE_TYPE),
                                       first(members, SUBFLOW_END_NODE_TYPE), tuple(m["node_key"] for m in members))
    return out


def canvas_keys(nodes: Iterable[dict], subflow_key: Optional[str] = None) -> set[str]:
    """The cards of one canvas: the main one (``subflow_key`` None) or the inside of a subflow card."""
    return {n["node_key"] for n in nodes if n.get("subflow_key") == subflow_key}


def _reach(start: str, nexts: Mapping[str, list]) -> set[str]:
    seen, stack = {start}, [start]
    while stack:
        for key in nexts.get(stack.pop(), ()):
            if key not in seen:
                seen.add(key)
                stack.append(key)
    return seen


def connected(frame: Frame, edges: Iterable[dict]) -> set[str]:
    """The cards on a way from the start card to the end card, both included; empty when nothing joins them."""
    if not frame.whole:
        return set()
    members = set(frame.members)
    nexts: dict[str, list] = {}
    befores: dict[str, list] = {}
    for e in edges:
        if e["source"] in members and e["target"] in members:
            nexts.setdefault(e["source"], []).append(e["target"])
            befores.setdefault(e["target"], []).append(e["source"])
    ahead = _reach(frame.start, nexts)
    return ahead & _reach(frame.end, befores) if frame.end in ahead else set()


def expand(record: Mapping, *, keep_unconnected: bool = False) -> Mapping:
    """``record`` (``nodes`` / ``edges``, other keys kept) with its subflows expanded; the same object when it has none.

    ``keep_unconnected``: the cards inside that no run takes stay in, for checks that judge the drawing as it is.
    A subflow without its start or end card is left as it is drawn. Expanding again changes nothing."""
    nodes, edges = list(record.get("nodes") or []), list(record.get("edges") or [])
    found = {key: frame for key, frame in frames(nodes).items() if frame.whole}
    if not found:
        return record
    left_out: set[str] = set()
    passed = []
    for key, frame in found.items():
        on_way = connected(frame, edges)
        if not on_way:
            passed.append({"edge_id": f"{PASS_EDGE_PREFIX}{key}", "source": frame.start, "target": frame.end,
                           "condition": None})
        if not keep_unconnected:
            left_out |= set(frame.members) - on_way - {frame.start, frame.end}
    out_nodes = [n for n in nodes if n["node_key"] not in found and n["node_key"] not in left_out]
    out_edges = []
    for e in edges:
        if e["source"] in left_out or e["target"] in left_out:
            continue
        source = found[e["source"]].end if e["source"] in found else e["source"]
        target = found[e["target"]].start if e["target"] in found else e["target"]
        out_edges.append(e if (source, target) == (e["source"], e["target"])
                         else {**e, "source": source, "target": target})
    return {**record, "nodes": out_nodes, "edges": out_edges + passed}


def before(node_key: str, types: Mapping[str, Optional[str]], preds: Mapping[str, Iterable[str]]) -> list[str]:
    """The cards right before ``node_key`` in an expanded definition, seen through start cards: a start card does no
    work, so the cards before the subflow stand for it. ``types``: node key -> node type; ``preds``: node key -> the
    cards with an arrow into it."""
    out: list[str] = []
    seen: set[str] = set()

    def follow(key: str) -> None:
        for source in preds.get(key, ()):
            if source in seen:
                continue
            seen.add(source)
            if types.get(source) == SUBFLOW_START_NODE_TYPE:
                follow(source)
            else:
                out.append(source)
    follow(node_key)
    return out


def entered(nodes: Iterable[dict], started: Iterable[str]) -> set[str]:
    """The subflow cards whose start card is in ``started``: a run went into them, so the arrows into the subflow card
    are as fixed as the arrows into a started card."""
    started = set(started)
    return {n["subflow_key"] for n in nodes
            if n["node_type"] == SUBFLOW_START_NODE_TYPE and n["node_key"] in started and n.get("subflow_key")}


def counted_cards(frame: Frame, edges: Iterable[dict], discarded: Iterable[str] = ()) -> list[str]:
    """The cards the subflow card counts: on a way from start to end, without the two and without discarded cards."""
    on_way = connected(frame, edges) - {frame.start, frame.end} - set(discarded)
    return [key for key in frame.members if key in on_way]


def progress(frame: Frame, edges: Iterable[dict], statuses: Mapping[str, Optional[str]],
             attention: Iterable[str] = (), discarded: Iterable[str] = (), conflicts: Iterable[str] = ()) -> dict:
    """``{"cards", "done", "state"}`` of the subflow card. ``statuses``: the node run status of the cards;
    ``attention``: the cards a person has to look at (stopped with an error, rejected, waiting for an answer or a
    confirmation); ``conflicts``: the cards whose merge stopped (for the end card the join of the lines).
    The counts are of ``counted_cards``; the state is told by every card inside, on the way or not. A discarded card
    tells nothing: its run keeps the status it had, but nobody works on it or waits for it."""
    cards = counted_cards(frame, edges, discarded)
    attention, live = set(attention), set(frame.members) - set(discarded)
    telling = live - {frame.start, frame.end}
    if live & set(conflicts):
        state = CONFLICT
    elif frame.end in live and statuses.get(frame.end) == "open" and frame.end not in attention:
        state = MERGING
    elif live & attention:
        state = INTERVENTION
    elif any(statuses.get(key) in ("open", "review") for key in telling):
        state = RUNNING
    elif frame.end is not None and statuses.get(frame.end) == "done":
        state = DONE
    else:
        state = WAITING
    return {"cards": len(cards), "done": sum(statuses.get(key) == "done" for key in cards), "state": state}


def end_waits(rows: Mapping[str, Mapping], discarded: Iterable[str]) -> dict[str, frozenset]:
    """``{end card: the cards inside it waits for}`` of the subflows of an expanded definition (``rows``: node key ->
    node) with a discarded card inside. Nothing waits for a discarded card, so an end card right after one would open
    while the cards before the discarded one still work, and close the subflow over them."""
    discarded = set(discarded)
    inside: dict[str, set] = {}
    for key, n in rows.items():
        if n.get("subflow_key") is not None and n["node_type"] != SUBFLOW_END_NODE_TYPE:
            inside.setdefault(n["subflow_key"], set()).add(key)
    return {key: frozenset(inside.get(n.get("subflow_key"), set()) - discarded) for key, n in rows.items()
            if n["node_type"] == SUBFLOW_END_NODE_TYPE and key not in discarded
            and inside.get(n.get("subflow_key"), set()) & discarded}


def missing_frames(nodes: Iterable[dict], source: Iterable[dict]) -> list[str]:
    """The subflow, start and end cards that ``nodes`` lacks for the cards inside a subflow it has, as ``source`` has
    them (a definition that has them all). In the order of ``source``."""
    nodes = list(nodes)
    present = {n["node_key"] for n in nodes}
    needed = set(membership(nodes).values())
    return [n["node_key"] for n in source if n["node_key"] not in present
            and (n["node_key"] in needed or (n.get("subflow_key") in needed and n["node_type"] in
                                             (SUBFLOW_START_NODE_TYPE, SUBFLOW_END_NODE_TYPE)))]
