"""Tidying the cards of one canvas inside a chat's own save: before a placement on the main canvas, after one inside a
subflow, and on both canvases after a move between them.

The judgement and the new points are ``card_tidy``'s. Here they are compared with where the cards stand, saved, and the
points the cards had are kept, so ``layout.undo_id`` of a placement puts them back. Runs in the caller's Flow guard. A
person's own edit on the Canvas never comes here: it moves no other card.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Optional

from flowgate.flow.graph.model import card_layout, card_tidy
from flowgate.flow.graph.store import layout_memory, layout_store

from flowgate.interaction.chat.control.place_parse import require_inside

Point = tuple[float, float]


def moves(keys: Iterable[str], edges: Iterable[tuple[str, str]], at: Mapping[str, Point], plan: Mapping,
          first: Optional[str] = None) -> dict[str, Point]:
    """``{node_key: (x, y)}`` of the cards ``keys`` a tidy in the layout ``plan`` moves from where they stand (``at``).
    ``first``: the start card of a subflow; its line stays the first one, and every other line goes after it."""
    stand, (dx, dy) = at, (0.0, 0.0)
    if first in at:
        # no line goes over the canvas boundary, so the tidy is asked as if the first line stood on it
        row = plan["direction"] == card_layout.HORIZONTAL
        dx, dy = (0.0, at[first][1]) if row else (at[first][0], 0.0)
        stand = {k: (x, 0.0) if row else (0.0, y) for k, (x, y) in at.items()}
    tidied = card_tidy.tidy(list(keys), edges, stand, plan["direction"], plan["step"], plan["wrap"],
                            plan["lane"] or card_tidy.WRAP_COLUMNS)
    goal = {k: (x + dx, y + dy) for k, (x, y) in tidied.items()}
    return {k: p for k, p in goal.items() if abs(p[0] - at[k][0]) >= 0.5 or abs(p[1] - at[k][1]) >= 0.5}


def _leaves_a_hole(added: Iterable[tuple[str, str]], at: Mapping[str, Point], plan: Mapping) -> bool:
    """Whether a new arrow spans the room of a card that left: longer along the direction than an even gap may be."""
    axis = 0 if plan["direction"] == card_layout.HORIZONTAL else 1
    gap = plan["step"] or (card_layout.STEP_X, card_layout.STEP_Y)[axis]
    return any(abs(at[t][axis] - at[s][axis]) > gap * (1 + card_tidy.GAP_SPREAD_MAX)
               for s, t in added if s in at and t in at)


def settle(keys: Iterable[str], edges: Iterable[tuple[str, str]], at: Mapping[str, Point], plan: Mapping,
           first: Optional[str] = None, added: Iterable[tuple[str, str]] = ()) -> dict[str, Point]:
    """The moves that tidy a canvas as an edit left it (``moves``); none while it is tidy. ``added``: the arrows drawn
    where cards left, which may span an empty place."""
    edges = list(edges)
    if not card_tidy.linked(edges, at):
        return {}
    if card_tidy.judge(edges, at).tidy and not _leaves_a_hole(added, at, plan):
        return {}
    return moves(keys, edges, at, plan, first)


def save(flow_id: str, user_id: Optional[str], moved: Mapping[str, Point],
         before: Mapping[str, Point]) -> Optional[str]:
    """Save the points of ``moved``; the undo id that holds the ones they had (``before``). None: nothing moved."""
    if not moved:
        return None
    require_inside(flow_id, dict(moved))
    undo_id = layout_memory.save_undo(flow_id, user_id, {k: before[k] for k in moved})
    for key, (x, y) in moved.items():
        layout_store.save_position(flow_id, key, x, y, user_id)
    return undo_id
