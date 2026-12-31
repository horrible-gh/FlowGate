"""The places after a card on the Canvas and which of them a new card and the cards behind it take."""
from itertools import combinations, product

import pytest

from flowgate.flow.graph.model import card_layout, card_tidy
from flowgate.flow.graph.run.source_card import layout

PLANS = [{"direction": direction, "step": step, "wrap": wrap, "lane": lane}
         for direction, step, (wrap, lane) in product(
             ("horizontal", "vertical"), (None, 1), ((None, 0), ("rieul", 1), ("rieul", 3), ("z", 1), ("z", 3)))]


def together(points) -> bool:
    return any(card_layout.overlapped({"a": a, "b": b}, ["a"]) for a, b in combinations(points, 2))


def in_the_way(spots, count: int) -> dict:
    """``count`` things, each put between lines and places so that it covers as many places as one can."""
    middles = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in combinations(spots[:4 * count], 2)]
    left, out = list(spots), {}
    for at in range(count):
        best = max(middles, key=lambda m: len(card_layout.overlapped({"": m, **dict(enumerate(left))}, [""])))
        covered = card_layout.overlapped({"": best, **dict(enumerate(left))}, [""])
        assert 1 <= len(covered) <= 4
        out[f"o{at}"] = best
        left = [p for i, p in enumerate(left) if i not in covered]
    return out


@pytest.mark.parametrize("plan", PLANS, ids=lambda p: "-".join(str(p[k]) for k in ("direction", "step", "wrap", "lane")))
def test_the_places_never_overlap_and_enough_stay_free_whatever_is_in_the_way(plan):
    things, behind = 5, 3
    spots = layout.places([(130.0, 70.0)], 4 * (things + behind) + 1 + behind, plan)
    others = in_the_way(spots, things)
    free = [p for p in spots if not card_layout.overlapped({**others, "": p}, [""])]
    assert not together(spots) and min(min(p) for p in spots) >= 0 and len(free) >= 1 + behind

    placed = layout.arrange(spots, others, [(f"b{at}", free[at]) for at in range(behind)], "new")

    assert placed == dict(zip(("new", "b0", "b1", "b2"), free))


@pytest.mark.parametrize("plan", PLANS, ids=lambda p: "-".join(str(p[k]) for k in ("direction", "step", "wrap", "lane")))
def test_the_same_cards_and_documents_give_the_same_places_in_whatever_order_they_are_read(plan):
    spots = layout.places([(130.0, 70.0)], 36, plan)
    others = in_the_way(spots, 5)
    free = [p for p in spots if not card_layout.overlapped({**others, "": p}, [""])]
    behind = [(f"b{at}", free[at]) for at in range(3)]
    placed = layout.arrange(spots, others, behind, "new")

    for read in (others, dict(reversed(others.items()))):
        again = layout.places([(130.0, 70.0)], 36, dict(plan))
        assert again == spots and layout.arrange(again, read, list(behind), "new") == placed


def test_a_card_after_the_first_one_of_the_second_line_goes_to_its_left():
    upper = [(260.0 * at, 0.0) for at in range(5)]
    at = {str(i): p for i, p in enumerate([*upper, (1040.0, 160.0)])}
    judged = card_tidy.judge([(str(i), str(i + 1)) for i in range(5)], at)

    plan = card_tidy.plan(judged, None, tidy=False, fallback="horizontal")

    assert layout.places(list(at.values()), 1, plan) == [(780.0, 160.0)]


def test_every_card_behind_the_first_one_in_the_way_moves_on_in_line_order():
    spots = [(260.0 * at, 0.0) for at in range(1, 9)]
    behind = [("before", (0.0, 320.0)), ("near", (260.0, 0.0)), ("far", (1040.0, 0.0)), ("last", (520.0, 0.0))]

    assert layout.arrange(spots, {"done": (0.0, 0.0)}, behind, "new") == {
        "new": (260.0, 0.0), "near": (520.0, 0.0), "far": (780.0, 0.0), "last": (1040.0, 0.0)}


def test_no_card_behind_moves_when_the_new_one_finds_room():
    spots = [(260.0 * at, 0.0) for at in range(1, 9)]
    behind = [("near", (520.0, 0.0)), ("last", (1040.0, 0.0))]

    assert layout.arrange(spots, {"done": (0.0, 0.0)}, behind, "new") == {"new": (260.0, 0.0)}
