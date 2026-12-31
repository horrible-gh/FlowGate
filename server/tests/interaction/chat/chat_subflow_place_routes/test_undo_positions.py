"""Undo respects card positions supplied by the user or placement request."""
from testkit.seed import flow_graph
from testkit.fakes.chat_subflow_place import named, places, placed_keys
from testkit.fakes.chat_subflow_place import place, put, undo  # noqa: F401 -- fixtures


def test_an_undo_leaves_a_card_a_person_moved(client, place, put, undo, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])
    put(keys, r=(0, 0), s=(260, 0), b=(780, 50))
    answer = place(cards=[{"label": "New"}], after=keys["b"], gate=False)
    keys = named(keys, answer, "n")
    put(keys, n=(790, 10))

    assert undo(answer) == ({keys["b"]: (780, 50)}, {})
    assert places(client, flow_id, keys["s"])[keys["n"]] == (790, 10)


def test_an_undo_leaves_a_card_whose_place_the_request_gave(client, place, put, undo, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])
    put(keys, r=(0, 0), s=(260, 0), b=(780, 50))
    first = place(cards=[{"label": "One"}], after=keys["b"], gate=False)
    one = placed_keys(first)[0]
    two = placed_keys(place(cards=[{"label": "Two", "x": 1300, "y": 0}], after=one, gate=False))[0]

    assert undo(first) == ({keys["b"]: (780, 50)}, {one: (780, 160)})
    assert places(client, flow_id, keys["s"])[two] == (1300, 0)
