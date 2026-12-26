"""Where a chat's placement draws a start card (requirement R or bug B: the Canvas origin, not the auto-placed row) and
the cards whose position the request gives: there, or at the nearest free place, and no card already there moves."""
import os

import pytest

from flowgate.flow.graph.canvas.canvas import drawn_positions, load_flow
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.store import definition_store, layout_memory, layout_store
from flowgate.interaction.chat.control import service
from testkit.seed import flow_graph

STRAIGHT = {"direction": "horizontal"}
WRAPPED = {**STRAIGHT, "wrap": "z"}
GRID = {"r": (0, 0), "s": (260, 0), "b": (520, 0), "c": (260, 160), "d": (520, 160)}
LINE = {"r": (0, 0), "s": (260, 0), "b": (520, 0), "g": (780, 0)}


@pytest.fixture(autouse=True)
def agent_pepper_restored(monkeypatch):
    """The agent pepper id a placement may set lazily is put back as it was after the test."""
    key = "FLOWGATE_AGENT_PEPPER_ID"
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)


@pytest.fixture
def stand(flow, admin_user):
    """``stand(at, main, inside)`` draws the cards (``flow_graph.drawn``), those of ``at`` at a saved place, and returns
    their keys."""
    def go(at, main, inside=()):
        keys = flow_graph.drawn(flow, admin_user, main, inside)
        for alias, (x, y) in at.items():
            layout_store.save_position(flow["group_id"], keys[alias], x, y, admin_user["user_id"])
        return keys

    return go


@pytest.fixture
def place(flow, admin_user, storage_root):
    """``place(*spots, **body)``: one new card per spot (None: no position in the request) -> the placement's answer."""
    def go(*spots, layout=STRAIGHT, **body):
        cards = [{"label": f"New {i}", **(dict(zip("xy", spot)) if spot else {})} for i, spot in enumerate(spots)]
        return service.place(load_flow(flow["group_id"]), admin_user["user_id"],
                             {"cards": cards, "layout": layout, **body}, "en")

    return go


def drawn_now(flow, canvas=None):
    """``{node_key: (x, y)}`` of one canvas as it is drawn."""
    return drawn_positions(flow["group_id"], canvas)[canvas]


def check(flow, answer, before, expected, taken_by, canvas=None):
    """The new cards stand at ``expected``, every earlier card where it stood ``before``, and the answer tells the cards
    that could not keep their place (``taken_by``: ``{index of the new card: node keys in its way}``)."""
    new = [card["node_key"] for card in answer["cards"]]
    now = drawn_now(flow, canvas)
    assert [now[key] for key in new] == expected
    assert {key: now[key] for key in before} == before
    layout = answer["layout"]
    assert (layout["tidied"], layout["undo_id"]) == ([], None)
    assert {card["node_key"]: card["taken_by"] for card in layout.get("relocated", [])} == {
        new[i]: blockers for i, blockers in taken_by.items()}
    assert ("relocated" in layout, service.NEXT_RELOCATED in answer["next"]) == (bool(taken_by),) * 2
    assert {key for blockers in taken_by.values() for key in blockers} <= set(answer["names"])


@pytest.mark.parametrize("doc_type", ["R", "B"])
def test_placed_start_card_is_saved_at_the_origin(flow, admin_user, storage_root, doc_type):
    flow_id = flow["group_id"]

    result = service.place(load_flow(flow_id), admin_user["user_id"], {"cards": [{"doc_type": doc_type}]}, "ko")

    [card] = result["cards"]
    [node] = definition_store.draft(flow_id)["nodes"]
    assert node["node_key"] == card["node_key"] and node["doc_type"] == doc_type
    assert layout_store.positions(flow_id) == {card["node_key"]: (0.0, 0.0)}


@pytest.mark.parametrize("asked, expected, blocker", [
    ([(780, 0)], [(780, 0)], {}),
    ([(520, 0)], [(780, 0)], {0: "b"}),
    ([(260, 0)], [(0, 160)], {0: "s"}),
    ([(780, 0), (780, 0)], [(780, 0), (780, 160)], {1: 0}),
    ([(780, 0), None], [(780, 0), (1040, 0)], {}),
    ([None, (780, 160)], [(780, 320), (780, 160)], {}),
], ids=["free", "taken", "taken with every side taken", "two cards at one place", "the next card without a position",
        "a card without a position makes way"])
def test_a_requested_place_is_kept_when_free_else_the_nearest_free_one(flow, stand, place, asked, expected, blocker):
    keys = stand(GRID, ["r s c d", "s b"])
    before = drawn_now(flow)

    answer = place(*asked, after=keys["d"], gate=False)

    new = [card["node_key"] for card in answer["cards"]]
    check(flow, answer, before, expected, {i: [new[by] if by in range(2) else keys[by]] for i, by in blocker.items()})


def test_a_requested_place_partly_covered_by_a_card_off_the_grid_is_taken(flow, stand, place):
    keys = stand({"r": (0, 0), "s": (260, 0), "b": (780, 50)}, ["r s b"])
    before = drawn_now(flow)

    answer = place((790, 10), after=keys["b"], gate=False)

    check(flow, answer, before, [(790, 170)], {0: [keys["b"]]})
    assert answer["layout"]["relocated"] == [{
        "node_key": answer["cards"][0]["node_key"], "requested": {"x": 790, "y": 10}, "x": 790, "y": 170,
        "reason": "position_taken", "taken_by": [keys["b"]]}]


def test_inside_a_subflow_the_end_card_stays_and_the_new_card_makes_way(flow, stand, place):
    keys = stand({"start": (0, 0), "a": (260, 0), "end": (520, 0)}, ["r s"], ["start a end"])
    before = drawn_now(flow, keys["s"])

    answer = place((260, 0), subflow=keys["s"])

    check(flow, answer, before, [(260, 160)], {0: [keys["a"]]}, canvas=keys["s"])


@pytest.mark.parametrize("layout, asked, expected, taken", [
    (WRAPPED, [(0, 480)], [(0, 480)], False),
    (WRAPPED, [(780, 0)], [(780, 160)], True),
    (WRAPPED, [(0, 480), None], [(0, 480), (260, 160)], False),
    (STRAIGHT, [None, (0, 480)], [(780, 160), (0, 480)], False),
], ids=["free", "the place of the confirm card", "the next card continues the wrap", "a computed place on the confirm card"])
def test_a_requested_place_leaves_the_confirm_card_where_it_stands(flow, admin_user, stand, place, layout, asked,
                                                                   expected, taken):
    keys = stand(LINE, ["r s b g"])
    layout_memory.save_width(admin_user["user_id"], 800)
    before = drawn_now(flow)

    answer = place(*asked, after=keys["b"], layout=layout)

    check(flow, answer, before, expected, {0: [keys["g"]]} if taken else {})


def test_without_a_requested_place_the_confirm_card_still_ends_the_wrapped_line(flow, admin_user, stand, place):
    keys = stand(LINE, ["r s b g"])
    layout_memory.save_width(admin_user["user_id"], 800)

    answer = place(None, after=keys["b"], layout=WRAPPED)

    now = drawn_now(flow)
    assert (now[answer["cards"][0]["node_key"]], now[keys["g"]]) == ((0, 160), (260, 160))


def test_a_confirm_card_without_a_saved_place_stays_where_it_is_drawn(flow, stand, place):
    keys = stand({alias: LINE[alias] for alias in "rsb"}, ["r s b g"])
    before = drawn_now(flow)

    answer = place((1300, 640), after=keys["b"])

    check(flow, answer, before, [(1300, 640)], {})
    assert keys["g"] not in answer["layout"]["positions"]


@pytest.mark.parametrize("doc_type", ["R", "B"])
def test_a_start_card_makes_way_for_the_card_at_its_requested_place(flow, stand, place, doc_type):
    keys = stand({"a": (0, 0)}, ["a s b", "z"])
    before = drawn_now(flow)

    answer = place(cards=[{"doc_type": doc_type, "x": 0, "y": 0}])

    key, now = answer["cards"][0]["node_key"], drawn_now(flow)
    assert now == {**before, key: (0, 160)}
    assert answer["layout"] == {"relocated": [{"node_key": key, "requested": {"x": 0, "y": 0}, "x": 0, "y": 160,
                                               "reason": "position_taken", "taken_by": [keys["a"]]}]}
    assert set(answer["names"]) == {key, keys["a"]} and answer["next"].endswith(service.NEXT_RELOCATED)


def test_a_start_card_at_a_free_requested_place_is_not_told_as_moved(flow, stand, place):
    stand({"a": (0, 0)}, ["a s b"])

    answer = place(cards=[{"doc_type": "R", "x": 1300, "y": 10}])

    assert drawn_now(flow)[answer["cards"][0]["node_key"]] == (1300, 10)
    assert "layout" not in answer and service.NEXT_RELOCATED not in answer["next"]


@pytest.mark.parametrize("card, field", [
    ({"label": "New", "x": -10, "y": 0}, "x"), ({"label": "New", "x": 260, "y": -10}, "y"),
    ({"doc_type": "R", "x": -10, "y": 0}, "x"), ({"doc_type": "B", "x": -10, "y": 0}, "x"),
], ids=["left of the canvas", "above the canvas", "a requirement", "a bug"])
def test_a_position_off_the_canvas_is_refused_before_a_free_place_is_looked_for(flow, stand, place, card, field):
    stand({"a": (0, 0), "s": (260, 0), "b": (520, 0)}, ["a s b"])
    flow_id = flow["group_id"]
    stored = definition_store.draft(flow_id), layout_store.positions(flow_id)

    with pytest.raises(GraphApiError) as refused:
        place(cards=[card])

    [error] = refused.value.params["errors"]
    assert (refused.value.status, refused.value.code) == (422, "invalid_request")
    assert (error["field"], error["reason"]) == (f"cards[0].{field}", "below_minimum")
    assert (definition_store.draft(flow_id), layout_store.positions(flow_id)) == stored
