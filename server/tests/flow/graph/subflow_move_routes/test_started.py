"""``POST /flows/{flow_id}/graph/draft/move``: what has started, or a Flow that runs, is not moved."""
import pytest

from flowgate.flow.graph.store import definition_store
from testkit.seed import flow_graph, flow_graph_release as states
from testkit.seed.flow_graph_move import ran, refused_unchanged as assert_unchanged

ONE, TWO = ["start a end"], ["start a end", "start c end"]


@pytest.mark.parametrize("statuses, reason, named, cards, into", [
    ({"x": "done"}, "card_started", "x", "x", True), ({"x": "rejected"}, "card_started", "x", "x", True),
    ({"a": "done"}, "card_started", "a", "a", False), ({"a": "open"}, "subflow_running", "a", "y", True),
    ({"a": "review"}, "subflow_running", "a", "d", False), ({"end": "open"}, "subflow_running", "end", "y", True),
    ({"end": "open"}, "subflow_running", "end", "d", False), ({"x": "open"}, "next_card_started", "x", "y", True),
    ({"x": "done"}, "next_card_started", "x", "a", False)],
    ids=["a done card", "a rejected card", "a done card inside", "into a running subflow", "out of a running subflow",
         "into a subflow that joins its lines", "out of a subflow that joins its lines", "the next card is open",
         "the next card is done"])
def test_what_has_started_is_not_moved(client, flow, admin_user, statuses, reason, named, cards, into):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b", "y"], ["start a end", "d"])
    ran(flow, admin_user, keys, r="done", **statuses)

    code, params = assert_unchanged(client, flow, [keys[cards]], keys["s"] if into else None, 409)

    assert (code, params["reason"], params["node_keys"], params["subflow_key"]) == (
        "subflow_card_started", reason, [keys[named]], keys["s"])


def test_a_started_card_inside_the_next_subflow_counts_as_the_next_card(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s s2", "y"], ONE)
    keys["start2"] = next(n["node_key"] for n in definition_store.draft(flow["group_id"])["nodes"]
                          if n.get("subflow_key") == keys["s2"] and n["node_type"] == "subflow_start")
    ran(flow, admin_user, keys, r="done", start2="done")

    code, params = assert_unchanged(client, flow, [keys["y"]], keys["s"], 409)

    assert (code, params["reason"], params["node_keys"]) == ("subflow_card_started", "next_card_started", [keys["s2"]])


@pytest.mark.parametrize("status", ["running", "paused", "stopping"])
def test_a_flow_that_runs_takes_no_move(client, flow, admin_user, status):
    keys = flow_graph.drawn(flow, admin_user, ["r s b", "x"])
    states.held(ran(flow, admin_user, keys), status)

    code, _params = assert_unchanged(client, flow, [keys["x"]], keys["s"], 409)

    assert code == "graph_run_locked"
