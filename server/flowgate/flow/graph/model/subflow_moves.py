"""What becomes of the arrows when cards go into a subflow, come out of it, or the subflow is taken away. Pure: no
storage, no guard. ``engine.subflow_edit`` reads the definition, asks here for the new arrows and saves them.

Into a subflow (``put_in``), told from where the card stood on the main canvas:

- right after the subflow card: it goes on from the last cards inside; several last cards meet in one new join card.
- right before it: it leads to the first cards inside.
- anywhere else: the cards before and after it are joined, and inside it is a new line from the start to the end card.
- on no arrow: between the start and the end card when nothing leads through the subflow, else on no arrow.
- a subflow card that stands on no arrow itself takes over the place of the first card that comes in.

Out of a subflow (``take_out``): the first card goes right before the subflow card, any other right after it. A card on
no way from the start to the end card comes out on no arrow.

Cards moved together keep the arrows between them (``units``), and cards that were side by side stay side by side. Only
an arrow between a card on the way through the subflow and one that is not is cut on the way out: the second is not
run, and must not start to run because it is on the main canvas.

Two rules hold for every arrow drawn here. A plain card takes one arrow only, so where a second one would reach it a
join card gathers them (``feed``); and no arrow closes a circle: a card that has to stay behind the subflow, or before
it, is joined to the cards around the moved ones instead. A new arrow that takes the place of a stored one of the same
card says so (``place``), so the lines after a branch keep their numbers.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.graph_model import (
    CLIENT_KEY_PREFIX,
    JOIN_NODE_TYPE,
    SUBFLOW_END_NODE_TYPE,
    SUBFLOW_START_NODE_TYPE,
)
from flowgate.flow.graph.model.line_model import MERGING_TYPES


@dataclass(eq=False)
class Arrow:
    source: str
    target: str
    edge_id: Optional[str] = None      # None: drawn here
    condition: Any = None
    place: Optional[str] = None        # the stored arrow of the same source whose place in the connection order it has
    live: bool = True


class Drawing:
    """The cards and arrows of a definition while they are changed. ``order``: edge id -> connection sequence;
    ``mainlines``: branch card -> the target its line continues to (that arrow counts as the first of the card)."""

    def __init__(self, record: Mapping, order: Optional[Mapping[str, int]] = None,
                 mainlines: Optional[Mapping[str, str]] = None):
        order, mainlines = order or {}, mainlines or {}
        self.types = {n["node_key"]: n["node_type"] for n in record["nodes"]}
        self.canvas = {n["node_key"]: n.get("subflow_key") for n in record["nodes"]}
        self._stored = [Arrow(e["source"], e["target"], e["edge_id"], e.get("condition"), e["edge_id"])
                        for e in record["edges"]]
        ranked = sorted(enumerate(self._stored), key=lambda item: (
            mainlines.get(item[1].source) != item[1].target, item[1].edge_id not in order,
            order.get(item[1].edge_id, 0), item[0]))
        self._arrows = [arrow for _index, arrow in ranked]
        self.joins: list[str] = []         # the client keys of the join cards drawn here
        self.gone: set[str] = set()        # the cards taken away

    # ── reading ──────────────────────────────────────────────────────────────

    def live(self) -> list[Arrow]:
        return [a for a in self._arrows if a.live]

    def into(self, key: str) -> list[Arrow]:
        return [a for a in self.live() if a.target == key]

    def out_of(self, key: str) -> list[Arrow]:
        return [a for a in self.live() if a.source == key]

    def around(self, keys: Iterable[str]) -> tuple[list[Arrow], list[Arrow]]:
        """The arrows that enter the group ``keys`` and the ones that leave it."""
        keys = set(keys)
        return ([a for a in self.live() if a.target in keys and a.source not in keys],
                [a for a in self.live() if a.source in keys and a.target not in keys])

    def reaches(self, source: str, target: str) -> bool:
        nexts: dict[str, list[str]] = {}
        for a in self.live():
            nexts.setdefault(a.source, []).append(a.target)
        seen, stack = {source}, [source]
        while stack:
            key = stack.pop()
            if key == target:
                return True
            for following in nexts.get(key, ()):
                if following not in seen:
                    seen.add(following)
                    stack.append(following)
        return False

    def on_way(self, frame: subflow.Frame) -> set[str]:
        """The cards inside on a way from the start card to the end card, both included."""
        members = tuple(key for key, canvas in self.canvas.items() if canvas == frame.key)
        return subflow.connected(subflow.Frame(frame.key, frame.start, frame.end, members),
                                 [{"source": a.source, "target": a.target} for a in self.live()])

    def in_order(self, keys: Iterable[str]) -> list[str]:
        """``keys`` along the arrows: a card after every card that leads to it (a circle keeps the stored order)."""
        waiting = {key: 0 for key in self.canvas}
        for a in self.live():
            waiting[a.target] += 1
        rest, order = list(self.canvas), []
        while rest:
            key = next((k for k in rest if waiting[k] == 0), rest[0])
            rest.remove(key)
            order.append(key)
            for a in self.out_of(key):
                waiting[a.target] -= 1
        wanted = set(keys)
        return [key for key in order if key in wanted]

    def units(self, keys: Iterable[str]) -> list[list[str]]:
        """``keys`` in groups that arrows between them hold together, groups and cards along the arrows."""
        ordered = self.in_order(keys)
        beside: dict[str, set[str]] = {key: set() for key in ordered}
        for a in self.live():
            if a.source in beside and a.target in beside:
                beside[a.source].add(a.target)
                beside[a.target].add(a.source)
        found, seen = [], set()
        for key in ordered:
            if key in seen:
                continue
            group, stack = {key}, [key]
            while stack:
                for other in beside[stack.pop()] - group:
                    group.add(other)
                    stack.append(other)
            seen |= group
            found.append([k for k in ordered if k in group])
        return found

    # ── drawing ──────────────────────────────────────────────────────────────

    @staticmethod
    def drop(arrows: Iterable[Arrow]) -> None:
        for a in arrows:
            a.live = False

    def link(self, source: str, target: str, replaced: Optional[Arrow] = None, condition: Any = None) -> None:
        """An arrow, once. ``replaced``: the arrow it stands in for."""
        if source == target or any(a.source == source for a in self.into(target)):
            return
        before = next((a for a in self._stored if (a.source, a.target) == (source, target)), None)
        if before is not None:
            before.live = True
            return
        if condition is None and replaced is not None:
            condition = replaced.condition
        place = replaced.place if replaced is not None and replaced.source == source else None
        at = max((i for i, a in enumerate(self._arrows) if place is not None and a.place == place),
                 default=len(self._arrows) - 1) + 1
        self._arrows.insert(at, Arrow(source, target, None, condition, place))

    def new_join(self, canvas: Optional[str]) -> str:
        key = f"{CLIENT_KEY_PREFIX}join{len(self.joins) + 1}"
        self.joins.append(key)
        self.types[key], self.canvas[key] = JOIN_NODE_TYPE, canvas
        return key

    def feed(self, source: str, target: str, replaced: Optional[Arrow] = None, condition: Any = None) -> None:
        """``link``, with a join card before ``target`` when that is a plain card an arrow already reaches."""
        here = self.into(target)
        if any(a.source == source for a in here):
            return
        if here and self.types[target] not in MERGING_TYPES:
            join = here[0].source if len(here) == 1 and here[0].source in self.joins else None
            if join is None:
                join = self.new_join(self.canvas[target])
                self.drop(here)
                for a in here:
                    self.link(a.source, join, a)
                self.link(join, target)
            target = join
        self.link(source, target, replaced, condition)

    def gather(self, sources: list, targets: Iterable[str], canvas: Optional[str]) -> list:
        """``sources`` (``(card, the arrow of it that is replaced)``) as they lead to every one of ``targets``: one
        join card for all when a plain card among them would take several."""
        if len(sources) < 2 or all(self.types[t] in MERGING_TYPES for t in targets):
            return sources
        join = self.new_join(canvas)
        for source, replaced in sources:
            self.link(source, join, replaced)
        return [(join, None)]

    def bridge(self, pairs: Iterable[tuple[Arrow, Arrow]]) -> None:
        """Join the card before to the card after for each ``(arrow in, arrow out)``, unless a way is there already
        (the arrow straight through a subflow last: any other way makes it needless)."""
        def straight(pair) -> bool:
            return (self.types[pair[0].source], self.types[pair[1].target]) == (
                SUBFLOW_START_NODE_TYPE, SUBFLOW_END_NODE_TYPE)

        for before, after in sorted(pairs, key=straight):
            if not self.reaches(before.source, after.target):
                self.feed(before.source, after.target, before,
                          before.condition if before.condition is not None else after.condition)

    def lift(self, keys: Iterable[str]) -> list[tuple[Arrow, Arrow]]:
        """Take the group off its arrows; the ``(arrow in, arrow out)`` pairs that led through it."""
        entering, leaving = self.around(keys)
        self.drop(entering + leaving)
        return [(a, b) for a in entering for b in leaving if self.reaches(a.target, b.source)]

    def ends_of(self, keys: Iterable[str]) -> tuple[list[str], list[str]]:
        """The cards of the group that no arrow reaches, and the ones that no arrow leaves."""
        keys = list(keys)
        return [k for k in keys if not self.into(k)], [k for k in keys if not self.out_of(k)]

    # ── the result ───────────────────────────────────────────────────────────

    def finish(self) -> None:
        """Take out a join card drawn here that gathers nothing in the end."""
        for join in list(self.joins):
            if len(self.into(join)) < 2:
                self.joins.remove(join)
                for before, after in self.lift([join]):
                    self.link(before.source, after.target, before)
                del self.types[join], self.canvas[join]

    def kept_ids(self) -> set[str]:
        return {a.edge_id for a in self._stored if a.live}

    def new_arrows(self) -> list[Arrow]:
        return [a for a in self.live() if a.edge_id is None]

    def led_another_way(self) -> set[str]:
        """The cards that lost an arrow into them or got a new one."""
        return {a.target for a in [*self.new_arrows(), *(a for a in self._stored if not a.live)]} - self.gone


# ── into a subflow ───────────────────────────────────────────────────────────

def put_in(d: Drawing, frame: subflow.Frame, cards: Iterable[str], discarded: Iterable[str] = ()) -> None:
    """``cards`` of the main canvas go into the subflow ``frame``. The groups that touch the subflow card go first and
    together. A discarded card on no arrow gets none."""
    units = d.units(cards)
    while units:
        near = [u for u in units if any(frame.key in (a.source, a.target) for side in d.around(u) for a in side)]
        taken = near or units[:1]
        units = [u for u in units if u not in taken]
        _put_group_in(d, frame, [key for unit in taken for key in unit], set(discarded))


def _put_group_in(d: Drawing, frame: subflow.Frame, group: list[str], discarded: set[str]) -> None:
    key = frame.key
    entering, leaving = d.around(group)
    from_subflow, to_subflow = d.out_of(key), d.into(key)
    takes_place = not from_subflow and not to_subflow
    from_subflow = [a for a in entering if a in from_subflow]
    to_subflow = [a for a in leaving if a in to_subflow]
    through = [(a, b) for a, b in d.lift(group) if a not in from_subflow and b not in to_subflow]
    for card in group:
        d.canvas[card] = key
    if takes_place or from_subflow or to_subflow:
        came = [a for a in entering if a not in from_subflow]
        went = [a for a in leaving if a not in to_subflow]
        through = _hand_over(d, key, came, went, through, from_subflow, to_subflow)
    d.bridge(through)
    way = d.on_way(frame) - {frame.start, frame.end}
    if entering or leaving or (not way and not discarded & set(group)):
        _draw_inside(d, frame, group, way, from_subflow, to_subflow)


def _hand_over(d: Drawing, key: str, came: list, went: list, through: list, from_subflow: list,
               to_subflow: list) -> list:
    """The subflow card takes over the arrows of the group that went in. Answers the pairs of ``through`` it could not
    take: a card the subflow leads to cannot lead to it, and the other way round."""
    left = []

    def follow() -> None:
        for a in went:
            if d.reaches(a.target, key):
                left.append(a)
            elif not d.reaches(key, a.target):
                d.feed(key, a.target, from_subflow[0] if from_subflow else None, a.condition)

    def lead() -> None:
        for a in came:
            if d.reaches(key, a.source):
                left.append(a)
            elif not d.reaches(a.source, key):
                d.feed(a.source, key, a)

    for step in (follow, lead) if from_subflow and not to_subflow else (lead, follow):
        step()
    return [(a, b) for a, b in through if a in left or b in left]


def _draw_inside(d: Drawing, frame: subflow.Frame, group: list[str], way: set[str], from_subflow: list,
                 to_subflow: list) -> None:
    after = list(dict.fromkeys(a.target for a in from_subflow))
    first_place = None
    if way:
        last = [a for a in d.into(frame.end) if a.source in way]
        first = [a for a in d.out_of(frame.start) if a.target != frame.end]
        if after:
            d.drop(last)
            sources = d.gather([(a.source, a) for a in last], after, frame.key)
        if to_subflow:
            first_place = first[0]
            d.drop(first)
            for before in to_subflow:
                for a in first:
                    d.feed(before.source, a.target, before)
    else:
        straight = [a for a in d.out_of(frame.start) if a.target == frame.end]
        d.drop(straight)
        first_place = straight[0] if straight else None
        if after:       # with nothing between them, what led to the subflow leads on to what followed it
            sources = d.gather([(a.source, a) for a in to_subflow], after, frame.key)
    for card in after:
        for source, replaced in sources:
            d.feed(source, card, replaced)
    heads, tails = d.ends_of(group)
    for card in heads:
        d.link(frame.start, card, first_place)
    for card in tails:
        d.link(card, frame.end)


# ── out of a subflow ─────────────────────────────────────────────────────────

def take_out(d: Drawing, frame: subflow.Frame, cards: Iterable[str]) -> None:
    """``cards`` inside the subflow ``frame`` come out to the main canvas."""
    moved, way = set(cards), d.on_way(frame) - {frame.start, frame.end}
    everything = way <= moved
    d.drop([a for a in d.live() if {a.source, a.target} <= moved and (a.source in way) != (a.target in way)])

    def leads(unit: list[str]) -> bool:
        entering, leaving = d.around(unit)
        return (all(a.source == frame.start for a in entering)
                and (everything or any(a.target != frame.end for a in leaving)))

    linked, loose = d.units(moved & way), d.units(moved - way)
    before = [unit for unit in linked if leads(unit)]
    behind = [unit for unit in linked if unit not in before]
    for unit in [*loose, *before, *reversed(behind)]:      # the last one first: each goes right after the subflow card
        d.bridge(d.lift(unit))
        for card in unit:
            d.canvas[card] = None
        if unit in before:
            _put_before(d, frame.key, unit)
        elif unit in behind:
            _put_behind(d, frame.key, unit)


def _put_before(d: Drawing, key: str, unit: list[str]) -> None:
    entering, (heads, tails) = d.into(key), d.ends_of(unit)
    d.drop(entering)
    for a in entering:
        for card in heads:
            d.feed(a.source, card, a)
    for card in tails:
        d.feed(card, key)


def _put_behind(d: Drawing, key: str, unit: list[str]) -> None:
    leaving, (heads, tails) = d.out_of(key), d.ends_of(unit)
    d.drop(leaving)
    for card in heads:
        d.link(key, card, leaving[0] if leaving else None)
    if leaving:
        for source, _none in d.gather([(card, None) for card in tails], [a.target for a in leaving], None):
            for a in leaving:
                d.feed(source, a.target, None, a.condition)


# ── a subflow taken away ─────────────────────────────────────────────────────

def take_away(d: Drawing, frame: subflow.Frame) -> None:
    """The subflow card goes with every card inside; the cards before and after it are joined."""
    pairs = d.lift([frame.key])
    d.gone |= {frame.key, *frame.members}
    d.drop([a for a in d.live() if a.source in d.gone or a.target in d.gone])
    for key in d.gone:
        del d.types[key], d.canvas[key]
    d.bridge(pairs)
