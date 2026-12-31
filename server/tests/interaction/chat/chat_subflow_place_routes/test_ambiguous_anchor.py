"""Two inner lines require the chat to name the previous card."""
from testkit.seed import flow_graph
from testkit.fakes.chat_subflow_place import place  # noqa: F401 -- fixtures


def test_two_lines_inside_ask_for_the_card_before(place, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start a end", "start c end"])

    error = place(409, subflow=keys["s"], cards=[{"label": "New"}])

    assert error["code"] == "chat_cards_anchor_ambiguous"
    assert set(error["params"]["candidates"]) == {keys["a"], keys["c"]}
