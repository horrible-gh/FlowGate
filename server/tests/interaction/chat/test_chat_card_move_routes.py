"""POST /api/v2/chat/flows/{flow_id}/nodes/move and the tool ``move_flow_cards``: a chat puts cards into a subflow and
takes them out. How the arrows are led is tested with the Canvas's own move (``test_subflow_move_routes``)."""
import pytest

from flowgate.flow.graph.store import definition_store
from flowgate.interaction.chat.control import move_tools
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states


@pytest.fixture
def move(worker_client, flow_id):
    def go(status, cards, subflow, **more):
        response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/move",
                                      json={"cards": cards, "subflow": subflow, **more})
        assert response.status_code == status, response.text
        return response.json() if status == 200 else response.json()["error"]

    return go


def test_a_card_goes_in_and_comes_out_again(move, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b"])

    put = move(200, [keys["x"]], keys["s"])

    assert (put["subflow"], put["moved"]) == (keys["s"], [keys["x"]])
    assert flow_graph.chart(flow, keys) == ({"r>s", "s>b"}, {"start>x", "x>end"})

    taken = move(200, [keys["x"]], None, draft_version=put["draft_version"])

    assert taken["subflow"] is None and taken["draft_version"] == put["draft_version"] + 1
    assert flow_graph.chart(flow, keys)[1] == {"start>end"} and any(
        "x" in arrow.split(">") for arrow in flow_graph.chart(flow, keys)[0])


def test_what_may_not_move_is_refused_and_nothing_changes(move, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x s2"])
    stored = definition_store.draft(flow_id)

    assert move(422, [keys["s2"]], keys["s"])["code"] == "subflow_nested"
    assert move(422, [keys["r"]], keys["s"])["code"] == "subflow_card_fixed"
    assert move(404, ["gn_none"], keys["s"])["code"] == "node_not_found"
    assert move(404, [keys["x"]], keys["x"])["code"] == "subflow_not_found"
    assert move(409, [keys["x"]], keys["s"], draft_version=stored["draft_version"] + 5)["code"]
    assert move(422, [], keys["s"])["code"] == "invalid_request"
    assert definition_store.draft(flow_id) == stored


def test_a_card_that_started_stays_where_it_is(move, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b"])
    flow_graph.confirm_stored(flow, admin_user)
    states.ran(flow_graph.start(flow, admin_user)["run_id"], [keys["r"], keys["x"]])

    error = move(409, [keys["x"]], keys["s"])

    assert (error["code"], error["params"]["reason"]) == ("subflow_card_started", "card_started")


def test_the_tool_moves_as_the_route_does(edit_run, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b"])

    status, answer = move_tools.call(edit_run.record, {"cards": [keys["x"]], "subflow": keys["s"]})

    assert (status, answer.get("moved")) == (200, [keys["x"]]), answer


def test_a_reading_mode_chat_and_no_token_move_nothing(api_client, anonymous_client, read_run, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b"])
    body = {"cards": [keys["x"]], "subflow": keys["s"]}
    reader_client = api_client(token=read_run.token)

    reader = reader_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/move", json=body)
    nobody = anonymous_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/move", json=body)

    assert (reader.status_code, reader.json()["error"]["code"]) == (403, "chat_edit_mode_required")
    assert nobody.status_code == 401
    assert flow_graph.chart(flow, keys) == ({"r>s", "s>x", "x>b"}, {"start>end"})
