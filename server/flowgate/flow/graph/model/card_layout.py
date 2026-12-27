"""Where a chat's new cards are drawn. Pure: no storage, no guard.

- horizontal: the next card on its predecessor's row, ``STEP_X`` (260) to the right; vertical: in its predecessor's
  column, ``STEP_Y`` (160) below.
- a branch (the predecessor has several successors): the new siblings spread across the predecessor's line, centred on
  it; beside a sibling already drawn, a new one takes the nearest free line (its predecessor's own line first).
- a join (several predecessors): the step after the farthest branch, on the branches' middle line.
- a card the request gives ``x`` / ``y`` keeps them exactly (never rounded) when that place is free; taken by another
  card, it goes to the nearest free place (``free_requested``). The cards already drawn stay.
- a computed place that overlaps a new card placed before it (two branches growing side by side) takes the nearest free
  line across, so the new cards never overlap one another.
- overlap: a new card that would overlap a drawn card does not move alone: the whole new line (every new card without a
  requested position) goes one line further -- below for horizontal, to the right for vertical -- until none overlaps.
- the canvas boundary (``START``): a computed place is never left of x=0 or above y=0 -- new siblings spread across it
  move inward by just the shortfall, a free line beyond it is skipped, a card after one outside it is drawn inside.

Direction (``resolve``): this request (``layout.direction``) -> the Flow's own direction when it is tidy
(``flow_direction``) -> the account's preference (horizontal / vertical; auto: the direction learned from the user's
moves, else horizontal) -> none: the caller asks once (409 ``layout_preference_required``) and saves the answer as the
preference.

``flow_direction`` is ``card_tidy.judge`` (the tidy judgement); tidying, undo, the auto mode's learning and the
line wrap (Z / rieul) are ``card_tidy``'s. ``positions`` takes a learned gap (``step``) and points a wrap planned
(``planned``).
"""
from __future__ import annotations

from itertools import count
from typing import Iterable, Mapping, Optional, Sequence

from flowgate.flow.graph.model.auto_layout import COLLISION_BOX_H, COLLISION_BOX_W, layout

HORIZONTAL, VERTICAL, AUTO = "horizontal", "vertical", "auto"
DIRECTIONS = (HORIZONTAL, VERTICAL)
PREFERENCES = (HORIZONTAL, VERTICAL, AUTO)
STEP_X = 260               # horizontal: the next card this far to the right
STEP_Y = 160               # vertical: the next card this far below
BOX_W, BOX_H = COLLISION_BOX_W, COLLISION_BOX_H     # two cards nearer than this on both axes overlap
MAX_LINE_SHIFTS = 50
MAX_FREE_LINES = 20
START = (0.0, 0.0)         # Where a chat's start card is drawn

Point = tuple[float, float]


def drawn_positions(nodes: Iterable[dict], edges: Iterable[dict], saved: Mapping[str, Point],
                    graph_view: bool, lines: Optional[Mapping[str, Optional[int]]] = None) -> dict[str, Point]:
    """``{node_key: (x, y)}`` of the definition's cards as the Canvas draws them: a saved position, else its auto
    position (``auto_layout``: the Graph view from (0, 0) once a revision exists, the draft row from (0, 320) before;
    ``lines``: each card's line number, the row the Canvas draws it on, as ``canvas._place`` passes it)."""
    keys = [n["node_key"] for n in nodes]
    placed = layout("graph" if graph_view else "documents", graph_nodes=keys,
                    graph_edges=[(e["source"], e["target"]) for e in edges], saved=saved, lines=lines)
    return {k: (float(placed[k]["x"]), float(placed[k]["y"])) for k in keys if k in placed}


def flow_direction(edges: Iterable[tuple[str, str]], at: Mapping[str, Point]) -> Optional[str]:
    """The direction a tidy Flow already runs in; None: no arrow between drawn cards, or not tidy (the tidy
    judgement ``card_tidy.judge``)."""
    from flowgate.flow.graph.model import card_tidy
    judged = card_tidy.judge(edges, at)
    return judged.direction if judged.tidy else None


def resolve(requested: Optional[str], flow: Optional[str], preference: Optional[str],
            learned: Optional[str] = None) -> Optional[str]:
    """This placement's direction; None: nothing decides it (no request, no tidy Flow, no preference). ``learned``:
    the auto mode's direction learned from the user's moves (``card_tidy.learned``)."""
    for candidate in (requested, flow, preference):
        if candidate in DIRECTIONS:
            return candidate
    if preference == AUTO:
        return learned if learned in DIRECTIONS else HORIZONTAL
    return None


def _overlaps(p: Point, others: Iterable[Point]) -> bool:
    return any(abs(p[0] - q[0]) < BOX_W and abs(p[1] - q[1]) < BOX_H for q in others)


def _add(p: Point, step: Point, times: float = 1) -> Point:
    return (p[0] + step[0] * times, p[1] + step[1] * times)


def _order(new: Sequence[str], preds: Mapping[str, list[str]]) -> list[str]:
    """The new cards, each after its new predecessors (request order between equals; a cycle keeps request order)."""
    rest = list(new)
    out: list[str] = []
    while rest:
        ready = next((k for k in rest if all(p in out or p not in preds for p in preds[k])), rest[0])
        out.append(ready)
        rest.remove(ready)
    return out


def positions(edges: Sequence[tuple[str, str]], drawn: Mapping[str, Point], new: Sequence[str], direction: str,
              fixed: Optional[Mapping[str, Point]] = None, step: Optional[float] = None,
              planned: Optional[Mapping[str, Point]] = None) -> dict[str, Point]:
    """``{node_key: (x, y)}`` for every key of ``new`` (request order: start card, cards, confirm card).

    ``edges``: the saved definition's arrows (new ones included); ``drawn``: where the other cards are drawn;
    ``fixed``: the positions the request gave; ``step``: the gap along the direction (the auto mode's learned gap;
    default 260 / 160); ``planned``: computed points of a line wrap (``card_tidy.wrap_next``), kept like any computed
    place (a new card already there or an overlap still moves them)."""
    fixed = dict(fixed or {})
    planned = dict(planned or {})
    new_set = set(new)
    drawn = {k: v for k, v in drawn.items() if k not in new_set}
    along = (step or STEP_X, 0) if direction == HORIZONTAL else (0, step or STEP_Y)
    across = (0, STEP_Y) if direction == HORIZONTAL else (STEP_X, 0)
    preds: dict[str, list[str]] = {k: [] for k in new}
    succs: dict[str, list[str]] = {}
    for source, target in edges:
        if target not in succs.setdefault(source, []):
            succs[source].append(target)
        if target in new_set and source not in preds[target]:
            preds[target].append(source)
    placed: dict[str, Point] = dict(drawn)
    out: dict[str, Point] = {}
    for key in _order(new, preds):
        before = [p for p in preds[key] if p in placed]
        if key in fixed:
            at = fixed[key]
        elif key in planned:
            at = planned[key]
        elif not before:
            at = _after_all(placed, along)
        elif len(before) == 1:
            at = _branch(before[0], placed, succs.get(before[0], [key]), key, new_set, along, across)
        else:
            points = [placed[p] for p in before]
            if direction == HORIZONTAL:
                at = (max(p[0] for p in points) + along[0], sum(p[1] for p in points) / len(points))
            else:
                at = (sum(p[0] for p in points) / len(points), max(p[1] for p in points) + along[1])
        if key not in fixed:
            at = _free_line(_inside(at), list(out.values()), across)     # never on a new card placed before it
        placed[key] = out[key] = at
    movable = [k for k in out if k not in fixed]
    obstacles = list(drawn.values()) + [out[k] for k in out if k in fixed]
    for _ in range(MAX_LINE_SHIFTS):
        if not any(_overlaps(out[k], obstacles) for k in movable):
            break
        for k in movable:
            out[k] = _add(out[k], across)
    # a requested position is kept exactly; a computed one is rounded to whole Canvas units
    return {k: (fixed[k] if k in fixed else (float(round(x)), float(round(y)))) for k, (x, y) in out.items()}


def free_requested(requested: Mapping[str, Point],
                   obstacles: Mapping[str, Point]) -> tuple[dict[str, Point], dict[str, list[str]]]:
    """``({node_key: (x, y)}, {node_key: [node_key]})``: where the cards ``requested`` (request order, each x >= 0 and
    y >= 0) are drawn beside the cards ``obstacles``, and for each one that could not keep its place the cards that
    overlap it there.

    A free place is kept as it is. Else the nearest free one of the grid ``STEP_X`` x ``STEP_Y`` around it inside the
    boundary; equally near: below first, then to the right. A card decided earlier is in the way of the later ones."""
    placed = dict(obstacles)
    out: dict[str, Point] = {}
    taken_by: dict[str, list[str]] = {}
    for key, asked in requested.items():
        blockers = [k for k, p in placed.items() if _overlaps(asked, [p])]
        if blockers:
            taken_by[key] = blockers
        placed[key] = out[key] = _nearest_free(asked, list(placed.values())) if blockers else asked
    return out, taken_by


def _nearest_free(at: Point, taken: list[Point]) -> Point:
    """The free grid place nearest to ``at``. A card blocks at most two rows, so one straight below is always free; none
    farther than that one is looked at."""
    below = next(n for n in count(1) if not _overlaps(_add(at, (0, STEP_Y), n), taken))
    spots = [(at[0] + STEP_X * i, at[1] + STEP_Y * j)
             for i in range(-below, below + 1) for j in range(-below, below + 1)]
    return min((p for p in spots if _inside(p) == p and not _overlaps(p, taken)),
               key=lambda p: ((p[0] - at[0]) ** 2 + (p[1] - at[1]) ** 2, -p[1], -p[0]))


def make_room(at: Mapping[str, Point], new: Iterable[str], direction: Optional[str]) -> dict[str, Point]:
    """``{node_key: (x, y)}`` of the cards ``new`` when one of them overlaps another card of their canvas (``at``: where
    its cards are drawn), else empty. They go across ``direction`` together, line by line, until none overlaps, so they
    keep their arrangement; none ends outside the boundary."""
    group = {k: at[k] for k in new if k in at}
    others = [p for k, p in at.items() if k not in group]
    if not any(_overlaps(p, others) for p in group.values()):
        return {}
    across = (STEP_X, 0) if direction == VERTICAL else (0, STEP_Y)
    inward = tuple(max(0.0, START[axis] - min(p[axis] for p in group.values())) for axis in (0, 1))
    for lines in count(1):
        moved = {k: _add(_add(p, inward), across, lines) for k, p in group.items()}
        if not any(_overlaps(p, others) for p in moved.values()):
            return moved


def overlapped(at: Mapping[str, Point], new: Iterable[str]) -> list[str]:
    """The other cards of a canvas that one of the cards ``new`` overlaps (``at``: where its cards are drawn)."""
    group = {k: at[k] for k in new if k in at}
    return [k for k, p in at.items() if k not in group and _overlaps(p, group.values())]


def _free_line(at: Point, taken: list[Point], across: Point) -> Point:
    """``at`` when it overlaps none of ``taken``, else the nearest free line across it (one line further first)."""
    if not _overlaps(at, taken):
        return at
    for n in range(1, _search_lines(taken)):
        for side in (n, -n):
            moved = _add(at, across, side)
            if _inside(moved) == moved and not _overlaps(moved, taken):
                return moved
    return at


def _search_lines(taken: Sequence[Point]) -> int:
    """How far a free-line search goes: ``MAX_FREE_LINES``, plus two lines per card it must miss. A card blocks at most
    two lines across (its box is narrower than two steps), so a line beyond the boundary being skipped never exhausts
    the search while a free line remains on the inward side -- a search never ends on an occupied place."""
    return MAX_FREE_LINES + 2 * len(taken) + 1


def _inside(p: Point) -> Point:
    """``p`` brought onto the canvas boundary (``START``) on each axis it crosses."""
    return (max(START[0], p[0]), max(START[1], p[1]))


def _after_all(placed: Mapping[str, Point], along: Point) -> Point:
    """A new card with no drawn predecessor: one step past the farthest drawn card (the start when none)."""
    if not placed:
        return START
    axis = 0 if along[0] else 1
    last = max(placed.values(), key=lambda p: (p[axis], -p[1 - axis]))
    return _add(last, along)


def _branch(parent: str, placed: Mapping[str, Point], siblings: list[str], key: str, new_set: set,
            along: Point, across: Point) -> Point:
    base = _inside(_add(placed[parent], along))
    if all(s in new_set for s in siblings):
        # every sibling is new: spread them across the parent's line, centred on it (one card: straight on); a spread
        # crossing the boundary moves inward by just the shortfall
        axis = 0 if across[0] else 1
        offset = siblings.index(key) - (len(siblings) - 1) / 2
        shortfall = START[axis] - (base[axis] - across[axis] * (len(siblings) - 1) / 2)
        return _add(base, across, offset + max(0.0, shortfall) / across[axis])
    taken = list(placed.values())
    for n in range(_search_lines(taken)):
        for side in ((0,) if n == 0 else (n, -n)):
            at = _add(base, across, side)
            if _inside(at) == at and not _overlaps(at, taken):
                return at
    return base

