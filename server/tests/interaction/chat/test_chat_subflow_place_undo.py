"""The undo of a tidy (``layout.undo_id``) after a chat placed cards, on the main canvas and inside a subflow."""
import pytest

from flowgate.flow.graph.store import layout_memory
from testkit.seed import flow_graph
from testkit.fakes.chat_subflow_place import named, places, placed_keys
from testkit.fakes.chat_subflow_place import place, put, undo  # noqa: F401 -- fixtures


@pytest.mark.parametrize("direction, s, before, moved", [
    ("horizontal", (260, 0), (780, 50), [(780, 160), (1040, 160)]),
    ("vertical", (0, 160), (50, 480), [(260, 480), (260, 640)]),
    ("horizontal", (260, 0), (520, 50), []),
], ids=["horizontal", "vertical", "nothing overlaps"])
def test_an_undo_moves_the_placed_line_off_the_card_that_came_back(client, place, put, undo, flow, flow_id, admin_user,
                                                                   direction, s, before, moved):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])
    put(keys, r=(0, 0), s=s, b=before)
    answer = place(cards=[{"label": "One"}, {"label": "Two"}], after=keys["b"], gate=False,
                   layout={"direction": direction})
    new = placed_keys(answer)
    drawn = places(client, flow_id, keys["s"])
    arrows = flow_graph.chart(flow, keys)

    result = undo(answer)

    assert result == ({keys["b"]: before}, dict(zip(new, moved)))
    now, expected = places(client, flow_id, keys["s"]), {**drawn, **result[0], **result[1]}
    cards = [*keys.values(), *new]          # a document nobody placed is drawn wherever the cards leave room
    assert {key: now[key] for key in cards} == {key: expected[key] for key in cards}
    assert flow_graph.chart(flow, keys) == arrows


def test_the_answers_name_the_cards_and_give_no_stored_undo_id(place, put, ask_undo, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])
    put(keys, r=(0, 0), s=(260, 0), b=(780, 50))

    answer = place(cards=[{"label": "New"}], after=keys["b"], gate=False)
    back = place(cards=[], layout=ask_undo())

    assert answer["layout"]["undo_id"] == "last" and "undo_id" not in back["layout"]
    assert layout_memory.last_undo_id(flow_id) not in f"{answer}{back}"
    new = placed_keys(answer)[0]
    assert answer["names"][new].endswith("(New)") and set(answer["names"]) == {keys["b"], new}
    assert set(back["names"]) == {*back["layout"]["restored"], *back["layout"]["moved"]} == {keys["b"], new}
    came_back, made_room = back["facts"]
    assert came_back == f"{back['names'][keys['b']]} is back at (780, 50), its place before the tidy."
    assert made_room == (f"{back['names'][new]} moved from (780, 0) to (780, 160), a free place, only to make room for "
                         f"{back['names'][keys['b']]}.")
    assert "no place before" not in f"{back}"
    assert answer["arrows"] == [f"{answer['names'][keys['b']]} -> {answer['names'][new]}"]
    assert all("never write a node_key, a field name" in told["next"] for told in (answer, back))


def test_an_undo_leaves_a_card_a_person_moved(client, place, put, undo, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])
    put(keys, r=(0, 0), s=(260, 0), b=(780, 50))
    answer = place(cards=[{"label": "New"}], after=keys["b"], gate=False)
    keys = named(keys, answer, "n")
    put(keys, n=(790, 10))

    assert undo(answer) == ({keys["b"]: (780, 50)}, {})
    assert places(client, flow_id, keys["s"])[keys["n"]] == (790, 10)


def test_an_undo_leaves_a_later_card_whose_place_the_request_gave(client, place, put, undo, flow, flow_id, admin_user):
    """A placement at a given position tidies nothing, so it has no undo of its own; the undo of the tidy before it
    leaves its card there, also where a card comes back over it."""
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])
    put(keys, r=(0, 0), s=(260, 0), b=(780, 50))
    tidied = place(cards=[{"label": "New"}], after=keys["b"], gate=False)
    put(named(keys, tidied, "n"), n=(1300, 0))      # out of the way, so only the card below stands where b comes back
    asked = place(cards=[{"label": "Asked", "x": 790, "y": 10}], after=keys["s"], gate=False)
    keys = named(keys, asked, "a")
    assert (asked["layout"]["tidied"], asked["layout"]["undo_id"]) == ([], None)

    assert undo(tidied) == ({keys["b"]: (780, 50)}, {})
    assert places(client, flow_id, keys["s"])[keys["a"]] == (790, 10)


def test_an_undo_makes_room_inside_a_subflow_only_where_the_card_is_now(client, place, put, undo, worker_client, flow,
                                                                        flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b"])
    put(keys, r=(0, 0), s=(260, 0), x=(520, 50), b=(780, 0), start=(0, 0), end=(260, 0))
    answer = place(cards=[{"label": "Main"}], after=keys["b"], gate=False)
    first_tidy = layout_memory.last_undo_id(flow_id)
    into = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/move", json={"cards": [keys["x"]], "subflow": keys["s"]})
    assert into.status_code == 200, into.text
    inside = placed_keys(place(subflow=keys["s"], cards=[{"label": "Inside"}]))[0]
    drawn = places(client, flow_id, keys["s"])
    assert drawn[inside] == (520, 0)

    assert undo(answer, first_tidy) == ({keys["x"]: (520, 50)}, {inside: (520, 160)})
    now = places(client, flow_id, keys["s"])
    assert (now[keys["x"]], now[inside]) == ((520, 50), (520, 160))
    assert now[placed_keys(answer)[0]] == drawn[placed_keys(answer)[0]]


def test_a_card_an_undo_moved_makes_room_again_for_an_earlier_one(place, put, undo, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])
    put(keys, r=(0, 0), s=(260, 0), b=(1040, 200))
    first = place(cards=[{"label": "One"}], after=keys["b"], gate=False)
    first_tidy = layout_memory.last_undo_id(flow_id)
    keys = named(keys, first, "one")
    put(keys, one=(1040, 50))
    second = place(cards=[{"label": "Two"}], after=keys["one"], gate=False)
    two = placed_keys(second)[0]

    assert undo(second) == ({keys["one"]: (1040, 50)}, {two: (1040, 160)})
    assert undo(first, first_tidy) == ({keys["b"]: (1040, 200)}, {two: (1040, 320)})
