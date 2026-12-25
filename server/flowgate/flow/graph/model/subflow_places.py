"""Where cards that change their canvas are drawn: on free room next to the card they go on from. Pure: no storage.

Only the moved cards and the join cards a move adds get a place. They keep their arrangement among themselves, and
go down together until none of them is on a card that is there already; no other card is asked to make room.
"""
from __future__ import annotations

from typing import Iterable, Mapping

from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.auto_layout import AUTO_STACK_DY
from flowgate.flow.graph.model.card_layout import BOX_W, STEP_X, STEP_Y, Point
from flowgate.flow.graph.model.subflow_moves import Drawing


def _clear(p: Point, taken: Iterable[Point]) -> bool:
    return all(abs(p[0] - q[0]) >= BOX_W or abs(p[1] - q[1]) >= AUTO_STACK_DY for q in taken)


def _settle(group: Mapping[str, Point], corner: Point, taken: Iterable[Point]) -> dict[str, Point]:
    """``group`` with its upper left corner at ``corner``, moved down until every card is on free room."""
    taken = list(taken)
    left, top = min(x for x, _y in group.values()), min(y for _x, y in group.values())
    x, y = max(0.0, corner[0]), max(0.0, corner[1])
    while True:
        out = {key: (float(round(x + at[0] - left)), float(round(y + at[1] - top))) for key, at in group.items()}
        if all(_clear(at, taken) for at in out.values()):
            return out
        y += STEP_Y


def _corner_inside(d: Drawing, frame: subflow.Frame, moved: set[str], at: Mapping[str, Point]) -> Point:
    """Right of the card inside that leads to the moved ones, else left of the one they lead to, else the column after
    the start card; cards on no arrow go below everything inside."""
    entering, leaving = d.around(moved)
    before = [at[a.source] for a in entering if a.source in at and a.source != frame.start]
    after = [at[a.target] for a in leaving if a.target in at and a.target != frame.end]
    start = at[frame.start]
    if before:
        x, y = max(before)
        return x + STEP_X, y
    if after:
        x, y = min(after)
        return x - STEP_X, y
    if entering or leaving:
        return start[0] + STEP_X, start[1]
    return start[0] + STEP_X, max(p[1] for p in at.values()) + STEP_Y


def places(d: Drawing, frame: subflow.Frame, moved: Iterable[str], main: Mapping[str, Point],
           inside: Mapping[str, Point], into: bool) -> dict[str, Point]:
    """``{key: (x, y)}`` of the ``moved`` cards and of the join cards ``d`` added. ``main`` / ``inside``: where the
    cards of the two canvases are drawn before the move; ``into``: the cards go into the subflow."""
    moved = list(moved)
    source, there = (main, inside) if into else (inside, main)
    drawn = {None: {k: p for k, p in main.items() if k not in moved},
             frame.key: {k: p for k, p in inside.items() if k not in moved}}
    out: dict[str, Point] = {}

    def put(canvas, found: dict[str, Point]) -> None:
        drawn[canvas].update(found)
        out.update(found)

    def put_joins() -> None:
        """The join cards whose cards before are drawn: right of them. One may wait for another one."""
        for join in d.joins * len(d.joins):
            at = drawn[d.canvas[join]]
            before = [a.source for a in d.into(join)]
            if join not in out and all(key in at for key in before):
                x = max(at[key][0] for key in before)
                put(d.canvas[join], _settle({join: (0.0, 0.0)}, (x + STEP_X, at[before[0]][1]), at.values()))

    put_joins()
    if moved:
        canvas = frame.key if into else None
        at = drawn[canvas]
        corner = (_corner_inside(d, frame, set(moved), at) if into
                  else (there[frame.key][0], there[frame.key][1] + STEP_Y))
        put(canvas, _settle({key: source[key] for key in moved}, corner, at.values()))
        put_joins()
    return out
