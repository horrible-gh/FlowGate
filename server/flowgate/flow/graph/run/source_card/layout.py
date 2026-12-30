"""Where a card of source changes is drawn: on the next place after the card before it, stored together with the card.

``read`` tells where everything on the main canvas is drawn before the definition changes; ``save_card`` and
``save_start`` then store the place of the new card in the same Flow guard. The cards without a stored place get the one
they are drawn at now, so a longer line does not move them.

- The direction, the gap and the line wrap are the ones a chat's cards get (``card_tidy.plan``), judged on the whole
  canvas or, when that is untidy, on the first line up to the card before. A line never wraps after fewer cards than
  the first line already has on one: the Canvas width last looked at may be narrower than what is drawn.
- The places follow each other from the card before (``places``). The new card takes the first one that nothing but the
  cards behind it covers. The first card behind that is then overlapped goes to the next free place, and so does every
  card behind that one, in line order; with nothing overlapped they all stay.
- Done cards, cards of other lines and documents never move: their places are passed over. A document without a stored
  place is not in the way, since the Canvas draws it below the lowest card.

Nothing is recorded for the auto mode's learning or for putting a tidy back: no person asked for these places.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Optional, Sequence

from flowgate.account.settings.repository import user_card_layout
from flowgate.flow.graph.canvas.canvas import current_node_keys, drawn_positions
from flowgate.flow.graph.engine import line_service
from flowgate.flow.graph.model import card_layout, card_tidy
from flowgate.flow.graph.model.card_layout import BOX_H, BOX_W, HORIZONTAL, START, STEP_X, STEP_Y, Point
from flowgate.flow.graph.run.source_card import placement
from flowgate.flow.graph.store import definition_store, layout_memory, layout_store


@dataclass(frozen=True)
class Drawn:
    cards: dict                 # card -> where it is drawn on the main canvas
    documents: dict             # document outside the cards -> its stored place
    edges: list                 # (source, target) of the definition that is drawn
    saved: dict                 # every stored place of the Flow


def read(flow_id: str) -> Drawn:
    """The main canvas as it is drawn now: the draft, else the latest revision."""
    saved = layout_store.positions(flow_id)
    latest = definition_store.latest_revision_no(flow_id)
    record = definition_store.draft(flow_id) or (definition_store.revision(flow_id, latest) if latest else None)
    if record is None:
        return Drawn({}, {k: saved[k] for k in current_node_keys(flow_id) if k in saved}, [], saved)
    at = drawn_positions(flow_id, None)[None]
    cards = {n["node_key"] for n in record["nodes"]}
    return Drawn({k: p for k, p in at.items() if k in cards},
                 {k: p for k, p in at.items() if k not in cards and k in saved},
                 [(e["source"], e["target"]) for e in record["edges"]], saved)


def save_card(flow_id: str, user_id: Optional[str], drawn: Drawn, place: placement.Place, key: str,
              bound: Optional[str], done: Iterable[str]) -> None:
    """The place of the new card ``key``, once the definition holds it at ``place``. ``drawn``: ``read`` before that;
    ``done``: the done cards, which stay where they are."""
    before, after = _around(flow_id, key, bound)
    done = set(done)
    behind = [k for k in after if k in drawn.cards and k not in done]
    others = {k: p for k, p in {**drawn.cards, **drawn.documents}.items() if k not in behind}
    count = 4 * (len(others) + len(behind)) + 1 + len(behind)
    plan = _plan(user_id, drawn, before)
    line = [drawn.cards[k] for k in (*before, *after) if k in drawn.cards]
    plan = {**plan, "lane": max(plan["lane"], _longest(line, plan["direction"]))}
    head = drawn.cards.get(place.head) or drawn.saved.get(place.head)
    if head is not None:
        spots = [head, *places([head], count - 1, plan)]
    else:
        chain = [p for p in (drawn.cards.get(k) or drawn.saved.get(k) for k in before) if p is not None]
        spots = places(chain or [START], count, plan)
    _store(flow_id, user_id, drawn, arrange(spots, others, [(k, drawn.cards[k]) for k in behind], key))


def save_start(flow_id: str, user_id: Optional[str], drawn: Drawn, key: str, document_key: str,
               document_at: Optional[Point]) -> None:
    """The place of the start card ``key`` a Flow of source changes only got in front of its first card: where its
    root document stood (``document_at``), else one step before the first card, else the canvas start, else the first
    free row below it. A place something else covers is no choice, and nothing moves."""
    _before, after = _around(flow_id, key, key)
    others = {k: p for k, p in {**drawn.cards, **drawn.documents}.items() if k != document_key}
    choices = [document_at] if document_at is not None else []
    if after and after[0] in drawn.cards:
        plan = _plan(user_id, drawn, after)
        (x, y), (dx, dy) = drawn.cards[after[0]], _step(plan)
        choices.append(_inside(x - dx, y - dy))
    # a card covers at most two of these rows
    choices += [(START[0], START[1] + STEP_Y * row) for row in range(2 * len(others) + 2)]
    _store(flow_id, user_id, drawn, {key: next(p for p in choices if _free(p, others))})


# ── the places ───────────────────────────────────────────────────────────────

def places(chain: Sequence[Point], count: int, plan: Mapping) -> list[Point]:
    """The next ``count`` places after the drawn cards ``chain``. No two of them overlap, and one card or document covers
    at most four of them (two neighbouring lines, two places on each): with N things drawn, ``4 * N + K`` places have
    K free ones."""
    dx, dy = _step(plan)
    if plan["wrap"]:
        return card_tidy.wrap_next(chain, count, plan["direction"], plan["lane"], plan["wrap"], dx or dy)
    out, (x, y) = [], chain[-1]
    for _ in range(count):
        x, y = _inside(x + dx, y + dy)
        out.append((x, y))
    return out


def arrange(spots: Iterable[Point], others: Mapping[str, Point], behind: Iterable[tuple[str, Point]],
            key: str) -> dict[str, Point]:
    """``{card: place}`` of the new card ``key`` and of the cards ``behind`` it (in line order) that have to move:
    from the first one the new card or a moved one overlaps, all of them."""
    left, taken = iter(spots), dict(others)
    out = {key: next(p for p in left if _free(p, taken))}
    moving = False
    for card, at in behind:
        moving = moving or not _free(at, out)
        if moving:
            at = out[card] = next(p for p in left if _free(p, taken))
        taken[card] = at
    return out


def _free(at: Point, others: Mapping[str, Point]) -> bool:
    return not card_layout.overlapped({**others, "": at}, [""])


def _longest(points: Sequence[Point], direction: str) -> int:
    """The most of ``points`` that are drawn on one line along ``direction``."""
    across = [y if direction == HORIZONTAL else x for x, y in points]
    return max((sum(abs(a - b) <= card_tidy.AXIS_TOLERANCE for b in across) for a in across), default=0)


def _inside(x: float, y: float) -> Point:
    return max(START[0], x), max(START[1], y)


def _step(plan: Mapping) -> Point:
    if plan["direction"] == HORIZONTAL:
        return max(float(plan["step"] or STEP_X), float(BOX_W)), 0.0
    return 0.0, max(float(plan["step"] or STEP_Y), float(BOX_H))


def _plan(user_id: Optional[str], drawn: Drawn, line: Sequence[str]) -> dict:
    """The layout of the canvas; when that is untidy, the one of the cards ``line`` if they are tidy by themselves."""
    judged = card_tidy.judge(drawn.edges, drawn.cards)
    if not judged.tidy:
        own = card_tidy.judge(drawn.edges, {k: drawn.cards[k] for k in line if k in drawn.cards})
        judged = own if own.tidy else judged
    return card_tidy.plan(judged, user_card_layout.get(user_id) if user_id else None, tidy=False,
                          samples=lambda: layout_memory.samples(user_id), width=lambda: layout_memory.width(user_id),
                          fallback=HORIZONTAL)


# ── the Flow ─────────────────────────────────────────────────────────────────

def _around(flow_id: str, key: str, bound: Optional[str]) -> tuple[list[str], list[str]]:
    """The cards of the first line before and behind ``key``: of the draft, which is what a person sees, else of the
    revision (a draft may have dropped the card before)."""
    for record in (definition_store.draft(flow_id),
                   definition_store.revision(flow_id, definition_store.latest_revision_no(flow_id))):
        if record is None:
            continue
        lines = line_service.lines_of(flow_id, record)
        line = placement.first_line(record, lines.edges, lines.mainlines, bound)
        if key in line:
            return line[:line.index(key)], line[line.index(key) + 1:]
    return [], []


def _store(flow_id: str, user_id: Optional[str], drawn: Drawn, placed: Mapping[str, Point]) -> None:
    for key, (x, y) in drawn.cards.items():
        if key not in placed and key not in drawn.saved:
            layout_store.save_position_if_absent(flow_id, key, x, y)
    for key, (x, y) in placed.items():
        layout_store.save_position(flow_id, key, x, y, user_id)
    layout_memory.move_marks(flow_id, {key: at for key, at in placed.items() if key in drawn.cards})
