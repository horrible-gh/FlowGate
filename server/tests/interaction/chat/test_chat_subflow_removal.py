"""A chat takes a subflow card away with the cards inside (``delete_tools.remove_subflow``)."""
import pytest

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.store import definition_store
from flowgate.interaction.chat.control import authz, delete_tools
from testkit.seed import flow_card, flow_graph
from testkit.seed import flow_graph_release as states

WORDS = "look at the repository"      # of the first message of the chat (``live_chat``)


@pytest.fixture
def keys(flow, admin_user):
    """``r -> s -> b`` with ``start -> x -> end`` and a card ``y`` without an arrow inside ``s``."""
    return flow_graph.with_subflow(flow, admin_user, loose=("y",))


@pytest.fixture
def caller(edit_run, flow_id):
    return authz.caller_from_bearer(edit_run.token, flow_id, write=True)


def refused(caller, key, words=WORDS):
    with pytest.raises(GraphApiError) as refusal:
        delete_tools.remove_subflow(caller, key, words=words)
    return refusal.value.status, refusal.value.code, refusal.value.params


def test_a_subflow_nobody_used_goes_with_its_cards(caller, flow, keys):
    answer = delete_tools.remove_subflow(caller, keys["s"], words=WORDS)

    assert set(answer["removed_node_keys"]) == {keys[name] for name in ("s", "start", "end", "x", "y")}
    assert flow_graph.chart(flow, keys) == ({"r>b"}, set())


def test_a_subflow_the_user_did_not_ask_to_delete_stays(caller, flow, keys):
    status, code, params = refused(caller, keys["s"], words=None)

    assert (status, code) == (422, "chat_delete_not_asked")
    assert set(params["node_keys"]) == {keys[name] for name in ("s", "x", "y")}
    assert flow_graph.chart(flow, keys) == ({"r>s", "s>b"}, {"start>x", "x>end", "y"})


def test_a_card_inside_with_a_written_instruction_keeps_the_subflow(client, caller, flow, keys):
    node = next(n for n in definition_store.draft(flow["group_id"])["nodes"] if n["node_key"] == keys["y"])
    flow_card.write_line(client, flow, node, "instruction", "Write the login page.\n")

    status, code, params = refused(caller, keys["s"])

    assert (status, code, params["node_keys"]) == (409, "chat_card_started", [keys["y"]])
    assert params["cards"] == [{"node_key": keys["y"], "reasons": params["reasons"]}] and params["reasons"]
    assert flow_graph.chart(flow, keys) == ({"r>s", "s>b"}, {"start>x", "x>end", "y"})


def test_a_flow_that_runs_keeps_the_subflow(caller, flow, admin_user, keys):
    flow_graph.confirm_stored(flow, admin_user)
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    states.ran(run_id, [])
    states.held(run_id, "paused")

    assert refused(caller, keys["s"])[:2] == (409, "graph_run_locked")


def test_a_reading_mode_chat_removes_nothing(read_run, flow_id, keys):
    reader = authz.caller_from_bearer(read_run.token, flow_id, write=False)

    assert refused(reader, keys["s"])[:2] == (403, "chat_read_mode_forbidden")
