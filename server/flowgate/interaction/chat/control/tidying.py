"""Tidying the cards of one canvas inside a chat's own save: before a placement on the main canvas, after one inside a
subflow, and on both canvases after a move between them.

The judgement and the new points are ``card_tidy``'s. Here they are compared with where the cards stand, saved, and the
points the cards had are kept, so ``layout.undo_id`` ``last`` puts them back. Runs in the caller's Flow guard. A
person's own edit on the Canvas never comes here: it moves no other card.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Optional

from flowgate.ai.prompt import display_names
from flowgate.flow.card.identity import card_ids, card_numbers
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import card_layout, card_tidy, subflow
from flowgate.flow.graph.store import layout_memory, layout_store

from flowgate.interaction.chat.control import asked
from flowgate.interaction.chat.control.place_parse import require_inside

Point = tuple[float, float]
NOT_ASKED_NEXT = ("Place again without layout.tidy. Only when the user asked in this chat not to tidy, or to leave the "
                  "cards where they are, send layout.tidy false with layout.user_words: those words copied from their "
                  "message.")
UNDO_REFUSED = {
    "layout_undo_unknown": ("There is no tidy to put back.",
                            "Tell the user in plain words only that this Flow has no tidy to put back and that no card "
                            "moved. Nothing here tells who put a card where it stands, so do not say it."),
    "layout_undo_used": ("The tidy was already put back.",
                         "Tell the user in plain words only this: the latest tidy was already put back once, so no card "
                         "moved this time. Stop there. Do not say that the cards stand, look or were put back as before "
                         "the tidy."),
}
UNDO_NOT_ASKED_NEXT = ("No card moved. Do not put the tidy back on your own: leave the cards as they are tidied, and delete "
                       "or place no card because of it. Only when the user asked for the old places in a message sent "
                       "after the tidy, send it again with layout.user_words: those words copied from that message.")
NO_CODES = " Never write this error code or a field name in your answer."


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
    judged = card_tidy.judge(edges, at)
    # Inside a subflow no line wraps: an end card still beside the start card only looks like a wrapped line.
    wrapped = first is not None and judged.wrap is not None
    if judged.tidy and not wrapped and not _leaves_a_hole(added, at, plan):
        return {}
    return moves(keys, edges, at, plan, first)


def save(flow_id: str, user_id: Optional[str], moved: Mapping[str, Point],
         before: Mapping[str, Point]) -> Optional[str]:
    """Save the points of ``moved`` and keep the ones they had (``before``) for an undo. Answers how a chat names that
    undo: ``last``, never the stored id, which a chat would repeat to the user. None: nothing moved."""
    if not moved:
        return None
    require_inside(flow_id, dict(moved))
    layout_memory.save_undo(flow_id, user_id, {k: before[k] for k in moved})
    for key, (x, y) in moved.items():
        layout_store.save_position(flow_id, key, x, y, user_id)
    return layout_memory.LAST_UNDO


def names(flow_id: str, nodes: Iterable[Mapping], keys: Iterable[str]) -> dict[str, str]:
    """``{node_key: "F77-12(card title)"}`` of the cards ``keys``: what the user reads for each. The start and end card
    of a subflow have no number and are named by their subflow card (``the end card of F77-8(Login)``)."""
    nodes, wanted, numbers = list(nodes), set(keys), card_numbers.numbers(flow_id)
    named = {n["node_key"]: display_names.card_name(card_ids.card_ref(flow_id, numbers.get(n["node_key"])), n.get("label"))
             for n in nodes}
    for frame in subflow.frames(nodes).values():
        if named[frame.key]:
            named |= {key: f"the {part} card of {named[frame.key]}"
                      for part, key in (("start", frame.start), ("end", frame.end)) if key}
    return {key: name for key, name in named.items() if name and key in wanted}


def arrows(flow_id: str, record: Mapping, keys: Iterable[str]) -> list[str]:
    """The arrows to and from the cards ``keys``, as a chat tells them (``F77-1(Login) -> F77-2(Join)``)."""
    nodes, wanted = list(record.get("nodes", [])), set(keys)
    drawn = [(e["source"], e["target"]) for e in record.get("edges", []) if wanted & {e["source"], e["target"]}]
    ends = {n["node_key"]: n.get("label") for n in nodes} | names(flow_id, nodes, {end for arrow in drawn for end in arrow})
    return [f"{ends[source]} -> {ends[target]}" for source, target in drawn]


def undo_facts(named: Mapping[str, str], restored: Mapping[str, Point], moved: Mapping[str, Point],
               stood: Mapping[str, Point], room_for: Mapping[str, Iterable[str]]) -> list[str]:
    """What an undo did to each card, one sentence a card, for the chat to tell the user. ``moved``: cards placed with
    the tidy or later, which stood at ``stood`` and made room for the cards ``room_for`` gives."""
    def spot(at: Point) -> str:
        return f"({at[0]:g}, {at[1]:g})"

    return [f"{named[key]} is back at {spot(at)}, its place before the tidy."
            for key, at in restored.items() if key in named] + [
        f"{named[key]} moved from {spot(stood[key])} to {spot(at)}, a free place, only to make room for "
        f"{', '.join(named[k] for k in room_for[key] if k in named) or 'another card'}."
        for key, at in moved.items() if key in named]


def undo_refused(status: int, code: str, flow_id: str) -> GraphApiError:
    """The refusal of an undo, with what the chat tells the user. It gives no stored undo id."""
    message, tell = UNDO_REFUSED[code]
    return GraphApiError(status, code, {"flow_id": flow_id, "next": tell + NO_CODES}, message=message)


def require_undo_asked(flow_id: str, undo_id: str, chat_doc_id: Optional[str], words: Optional[str]) -> None:
    """Putting the tidy ``undo_id`` back needs the user's own words for it (``layout.user_words``), found in a message
    of theirs in this chat sent after that tidy. Else 422 ``layout_undo_not_asked`` and no card moves."""
    if asked.said(chat_doc_id, words, since=layout_memory.tidied_at(undo_id)):
        return
    raise GraphApiError(422, "layout_undo_not_asked", {"flow_id": flow_id, "next": UNDO_NOT_ASKED_NEXT + NO_CODES},
                        message="A tidy is put back only when the user asked for it after the tidy.")


def require_asked(flow_id: str, chat_doc_id: Optional[str], words: Optional[str]) -> None:
    """``layout.tidy`` false needs the user's own words for it (``layout.user_words``), found in a message of theirs in
    this chat. Else 422 ``layout_tidy_not_asked`` and nothing is placed."""
    if asked.said(chat_doc_id, words):
        return
    raise GraphApiError(422, "layout_tidy_not_asked", {"flow_id": flow_id, "next": NOT_ASKED_NEXT},
                        message="Cards are tidied unless the user asked not to.")
