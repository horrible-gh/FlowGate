"""POST /api/v2/chat/flows/{flow_id}/cards in front of a card that has started: a chat AI gets no card in there, also
where the server puts its own cards of source changes (``tests/flow/graph/test_source_card_order.py``)."""
import pytest

from testkit.fakes.chat_subflow_place import place  # noqa: F401 -- fixtures
from testkit.seed import flow_graph, flow_graph_release as states, flow_graph_work


@pytest.fixture
def stopped(client, worker_client, worktree_flow, flow_id, admin_user):
    """``stopped(card, status)``: the run of ``r a <card> c`` with ``a`` done and the card in ``status``."""
    def go(card, status):
        work = flow_graph_work.begin(worktree_flow, admin_user, [f"r a {card} c"])
        if card == "g":
            saved = client.patch(f"/api/v1/flows/{flow_id}/nodes/{work.keys['g']}/settings",
                                 json={"field": "auto_approve", "value": False})
            assert saved.status_code == 200, saved.text
        work.finish("a", {"a.txt": "a\n"})
        states.set_status(work.run_id, work.keys[card], status)
        return work

    return go


def test_a_chat_card_between_a_done_card_and_a_started_confirm_card_is_refused(place, stopped, worktree_flow):
    work = stopped("g", "rejected")
    stored = flow_graph.canvas_request(worktree_flow)

    error = place(409, after=work.keys["a"], cards=[{"label": "New"}])       # a -> g becomes a -> New -> g

    assert (error["code"], error["params"]["node_keys"]) == ("graph_node_protected", [work.keys["g"]])
    assert flow_graph.canvas_request(worktree_flow) == stored and work.states()["g"] == "rejected"


@pytest.mark.parametrize("led_into_the_card, code", [
    (False, "graph_anchor_closed"), (True, "chat_cards_join_protected")])
def test_a_chat_card_before_a_started_work_card_is_refused(place, stopped, worktree_flow, led_into_the_card, code):
    work = stopped("b", "open")
    stored = flow_graph.canvas_request(worktree_flow)
    arrows = {"join": work.keys["b"], "links": [{"source": "$after", "target": "card:0"},
                                                {"source": "card:0", "target": "$end"}]}

    error = place(409, after=work.keys["a"], cards=[{"label": "New"}], **(arrows if led_into_the_card else {}))

    assert error["code"] == code
    assert flow_graph.canvas_request(worktree_flow) == stored and work.states()["b"] == "open"
