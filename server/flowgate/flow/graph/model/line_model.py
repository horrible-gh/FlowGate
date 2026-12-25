"""Flow lines computed from the execution edges. Pure: no storage, no guard.

A line is the run of cards one branch keeps. The server computes it from the arrows; nobody sets a line number.

- Every arrow carries a line. The line of the start card is line 1.
- A card with one outgoing arrow hands its line on along it.
- A card with two or more outgoing arrows (a branch) hands its line on along one arrow only, the "continue the line"
  arrow: by default the arrow connected first, or the one stored as the card's choice (``mainlines``). Each other arrow
  starts a new line, numbered in the order the lines come into being: ``_02``, ``_03``... This holds whatever the arrow
  lands on, a join point included: the arrow itself carries the new line.
- "Connected first" is the arrows' connection order (``order``: edge id -> sequence, recorded when an arrow first comes
  into a saved definition), never the order of a save request's edge list: re-sending the same arrows in another order
  changes nothing. Arrows without a recorded sequence follow, in stored order.
- The order lines come into being follows the arrows, never the stored order of the cards: the cards are visited in a
  breadth-first topological order whose queue is fed through each card's outgoing arrows in connection order.
- A card is on the line its incoming arrow carries; a join card is on the nearest line its incoming lines branched
  from (fed by one line only: the line that one branched from, so the join brings it back); other cards continue the
  lowest.
- A card with arrows of two or more lines is a join. Only a join card (``JOIN_NODE_TYPE``) may take them
  (requirement 3.4); any other card (a confirm card included) is a violation the Canvas marks "use a join card".
- The end card of a subflow takes several lines as a join card does, but it is always on the line of its subflow's
  start card, however many lines reach it: what follows the subflow goes on where the subflow came in.
- A pinned line (``pins``: line number -> the line's first card) keeps its number: while the card is in the definition
  it is on that line whatever the arrows say (also with no arrow left), an arrow other than the "continue the line"
  one that reaches it carries that number, and the number is never handed to another line, also after the card is
  removed. A join card, and a card that only join cards' "continue the line" arrows reach (the card after a join),
  follow their arrows, never a pin. A line gets pinned when its branch is created (workspace preparation calls
  ``line_service.pin_line``).
- A card with no arrow at all (an isolated card, which no run takes) has no line, unless it is the only card or pinned.
- Screen positions and git do not take part: the same arrows give the same lines with or without a repository.

``continues_line`` of an arrow is true only when the line it carries is the line of both its cards: an arrow that
starts a new line into a join, or one into a card pinned on another line, never claims to continue the line.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping, Optional

from flowgate.flow.graph.model.graph_model import JOIN_NODE_TYPE, SUBFLOW_END_NODE_TYPE, SUBFLOW_START_NODE_TYPE

FIRST_LINE = 1
MERGING_TYPES = (JOIN_NODE_TYPE, SUBFLOW_END_NODE_TYPE)     # the cards that may take arrows of two or more lines


def line_suffix(line_no: Optional[int]) -> Optional[str]:
    """The branch suffix of a line: None for line 1 (the Flow branch itself), ``_02`` for line 2, and so on."""
    if line_no is None or line_no <= FIRST_LINE:
        return None
    return f"_{line_no:02d}"


def _edge_ref(edge_id, source: str, target: str):
    return edge_id if edge_id is not None else (source, target)


@dataclass
class Lines:
    line_of: dict = field(default_factory=dict)          # node_key -> line number (None: an isolated card)
    heads: dict = field(default_factory=dict)            # line number -> its first card
    pinned: frozenset = frozenset()                      # the pinned line numbers
    mainlines: dict = field(default_factory=dict)        # branch card -> the target its line continues to
    violations: list = field(default_factory=list)       # [{node_key, lines, edge_ids}] plain cards fed by 2+ lines
    edges: list = field(default_factory=list)            # [(edge_id, source, target)] the live edges, connection order
    edge_line: dict = field(default_factory=dict)        # edge id (or (source, target)) -> the line the arrow carries
    aliases: dict = field(default_factory=dict)          # subflow card -> its start card, which stands for it

    def carried(self, source: str, target: str, edge_id=None) -> Optional[int]:
        """The line an arrow carries (``edge_id`` given, else the first arrow ``source`` -> ``target``)."""
        if edge_id is not None and edge_id in self.edge_line:
            return self.edge_line[edge_id]
        for e, s, t in self.edges:
            if s == source and t == target:
                return self.edge_line.get(_edge_ref(e, s, t))
        return None

    def continues(self, source: str, target: str, edge_id=None) -> bool:
        line = self.carried(source, target, edge_id)
        return line is not None and self.line_of.get(source) == line == self.line_of.get(target)

    def violating_keys(self) -> set:
        return {v["node_key"] for v in self.violations}

    def node_block(self, key: str) -> Optional[dict]:
        number = self.line_of.get(key)
        if number is None:
            return None
        return {"line_no": number, "suffix": line_suffix(number),
                "head": self.heads.get(number) == self.aliases.get(key, key),
                "pinned": number in self.pinned}

    def as_wire(self) -> dict:
        """``lines``: every line a card or an arrow is on; ``head_node_key`` is null for a line that is only an arrow
        (a branch arrow straight into a join point), ``edge_ids`` the arrows carrying the line."""
        carrying: dict = {}
        for e, s, t in self.edges:
            number = self.edge_line.get(_edge_ref(e, s, t))
            if number is not None:
                carrying.setdefault(number, []).append(e)
        numbers = sorted(set(self.heads) | set(carrying))
        return {
            "lines": [{"line_no": n, "suffix": line_suffix(n), "head_node_key": self.heads.get(n),
                       "pinned": n in self.pinned, "edge_ids": carrying.get(n, [])} for n in numbers],
            "mainlines": [{"source": s, "target": t} for s, t in self.mainlines.items()],
            "violations": [dict(v) for v in self.violations],
        }


def compute(nodes: Iterable[dict], edges: Iterable[dict], mainlines: Optional[Mapping[str, str]] = None,
            pins: Optional[Mapping[int, str]] = None, order: Optional[Mapping[str, int]] = None) -> Lines:
    """``nodes``: ``{node_key, node_type}`` in stored order (``subflow_key`` on a card inside a subflow; a definition
    with subflow cards goes through ``subflow_lines.compute``); ``edges``: ``{edge_id, source, target}`` in stored order;
    ``mainlines``: branch card -> the target of its "continue the line" arrow; ``pins``: line number -> first card;
    ``order``: edge id -> connection sequence (the arrows connected first come first)."""
    node_list = [n for n in nodes]
    keys = [n["node_key"] for n in node_list]
    key_set = set(keys)
    types = {n["node_key"]: n.get("node_type") for n in node_list}
    order = dict(order or {})
    stored = [(e.get("edge_id"), e["source"], e["target"]) for e in edges
              if e.get("source") in key_set and e.get("target") in key_set]
    live = [item for _rank, item in sorted(
        ((((0, order[item[0]]) if item[0] in order else (1, i)), item) for i, item in enumerate(stored)),
        key=lambda pair: pair[0])]
    mainlines = dict(mainlines or {})
    pins = {int(k): v for k, v in (pins or {}).items()}
    pinned_line_of = {head: number for number, head in pins.items()
                      if head in key_set and types.get(head) not in MERGING_TYPES}
    start_cards = {n.get("subflow_key"): n["node_key"] for n in node_list
                   if n.get("node_type") == SUBFLOW_START_NODE_TYPE}
    start_of_end = {n["node_key"]: start_cards.get(n.get("subflow_key")) for n in node_list
                    if n.get("node_type") == SUBFLOW_END_NODE_TYPE}
    out_edges: dict[str, list] = {k: [] for k in keys}
    in_edges: dict[str, list] = {k: [] for k in keys}
    for edge_id, source, target in live:
        out_edges[source].append((edge_id, target))
        in_edges[target].append((edge_id, source))
    result = Lines(pinned=frozenset(pins), edges=live)
    if not keys:
        return result
    taken = set(pins)                       # numbers never handed out again
    counter = [FIRST_LINE]

    def new_line() -> int:
        counter[0] += 1
        while counter[0] in taken:
            counter[0] += 1
        taken.add(counter[0])
        return counter[0]

    line_of: dict[str, Optional[int]] = {}
    fed: dict[str, list] = {k: [] for k in keys}        # the lines the arrows reaching a card carry
    parent: dict[int, int] = {}
    after_join: dict[str, int] = {k: 0 for k in keys}   # arrows reaching a card that continue a join card's line

    def settle(key: str, number, follows: bool = False) -> None:
        """``number``: an int, or a callable that draws a new line (not drawn for a pinned card); ``follows``: the
        card after a join takes ``number`` whatever its pin says."""
        if key in pinned_line_of and not follows:
            number = pinned_line_of[key]
        elif callable(number):
            number = number()
        line_of[key] = number
        result.heads.setdefault(number, key)

    def ancestors(number: int) -> list:
        chain: list = []
        while number is not None and number not in chain:
            chain.append(number)
            number = parent.get(number)
        return chain

    def fed_line(key: str):
        if line_of.get(start_of_end.get(key)) is not None:
            return line_of[start_of_end[key]]
        if not fed[key]:
            return new_line
        numbers = set(fed[key])
        if types.get(key) == JOIN_NODE_TYPE and len(numbers) == 1:
            chain = ancestors(next(iter(numbers)))
            return chain[1] if len(chain) > 1 else chain[0]
        if types.get(key) == JOIN_NODE_TYPE and len(numbers) >= 2:
            chains = [ancestors(n) for n in sorted(numbers)]
            common = set(chains[0]).intersection(*chains[1:])
            for number in chains[0]:
                if number in common:
                    return number
        return min(fed[key])

    starts = [k for k in keys if not in_edges[k]]
    connected = [k for k in starts if out_edges[k]]
    # the start card: the first start with an arrow; a lone card, or a definition that is one cycle, starts at its
    # first card; only isolated cards: none of them is drawn on a line.
    first = connected[0] if connected else (keys[0] if len(keys) == 1 or not starts else None)
    queue: list[str] = []
    queued: set[str] = set()
    if first is not None:
        taken.add(FIRST_LINE)
        settle(first, FIRST_LINE)
        queue.append(first)
        queued.add(first)
    for key in connected:
        if key != first:
            settle(key, new_line)
            queue.append(key)
            queued.add(key)
    remaining = {k: len(in_edges[k]) for k in keys}
    processed: set[str] = set()

    def visit(key: str) -> None:
        processed.add(key)
        outs = out_edges[key]
        if not outs:
            return
        if len(outs) >= 2:
            chosen = mainlines.get(key)
            main = chosen if any(t == chosen for _e, t in outs) else outs[0][1]
            result.mainlines[key] = main
        else:
            main = outs[0][1]
        main_used = False
        for edge_id, target in outs:
            if target == main and not main_used:
                main_used = True
                carried = line_of[key]
                if types.get(key) in MERGING_TYPES:
                    after_join[target] += 1
                if pinned_line_of.get(target, carried) != carried:
                    parent.setdefault(pinned_line_of[target], carried)
            elif target in pinned_line_of:
                carried = pinned_line_of[target]
                parent.setdefault(carried, line_of[key])
            else:
                carried = new_line()
                parent.setdefault(carried, line_of[key])
            result.edge_line[_edge_ref(edge_id, key, target)] = carried
            fed[target].append(carried)
            remaining[target] -= 1
            if remaining[target] == 0 and target not in processed and target not in queued:
                if target not in line_of:
                    settle(target, fed_line(target), after_join[target] == len(in_edges[target]))
                queue.append(target)
                queued.add(target)

    while queue:
        visit(queue.pop(0))
    # A cycle never empties its in-degrees: what is left takes a line in stored order, then goes on as above.
    for key in keys:
        if key in processed or not (in_edges[key] or out_edges[key]):
            continue
        if key not in line_of:
            settle(key, fed_line(key))
        queue.append(key)
        queued.add(key)
        while queue:
            current = queue.pop(0)
            if current not in processed:
                visit(current)
    for key in keys:
        if line_of.get(key) is None and key in pinned_line_of:
            settle(key, pinned_line_of[key])      # a pinned first card keeps its number with no arrow left
        line_of.setdefault(key, None)
    result.line_of = line_of
    for key in keys:
        incoming = sorted({result.edge_line[_edge_ref(e, s, key)] for e, s in in_edges[key]
                           if result.edge_line.get(_edge_ref(e, s, key)) is not None})
        if len(incoming) >= 2 and types.get(key) not in MERGING_TYPES:
            result.violations.append({"node_key": key, "lines": incoming,
                                      "edge_ids": [e for e, _s in in_edges[key]]})
    return result


def new_violations(after: Lines, before: Optional[Lines], new_pairs: set) -> list:
    """The violations of ``after`` the save itself makes: a card that was no violation before, or one a new arrow
    (``new_pairs``: ``(source, target)`` not in the definition before) now feeds. A violation that was already there
    and gets no new arrow stays allowed (a Flow drawn before the rule opens, saves and runs as it was)."""
    old = before.violating_keys() if before is not None else set()
    fed = {target for _source, target in new_pairs}
    return [v for v in after.violations if v["node_key"] not in old or v["node_key"] in fed]
