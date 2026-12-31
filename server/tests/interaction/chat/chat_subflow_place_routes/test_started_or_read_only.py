"""A started successor or a read-only chat prevents placement inside a subflow."""
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states
from testkit.fakes.chat_subflow_place import place  # noqa: F401 -- fixtures


def test_a_subflow_whose_next_card_started_takes_no_card(place, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start a end"])
    flow_graph.confirm_stored(flow, admin_user)
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    states.ran(run_id, [keys["r"], keys["b"]])

    error = place(409, subflow=keys["s"], cards=[{"label": "New"}])

    assert (error["code"], error["params"]["reason"], error["params"]["node_keys"]) == (
        "subflow_card_started", "next_card_started", [keys["b"]])


def test_a_reading_mode_chat_places_nothing_inside(api_client, read_run, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])

    response = api_client(token=read_run.token).post(f"/api/v2/chat/flows/{flow_id}/cards", json={
        "subflow": keys["s"], "cards": [{"label": "New"}]})

    assert (response.status_code, response.json()["error"]["code"]) == (403, "chat_edit_mode_required")
    assert flow_graph.chart(flow, keys)[1] == {"start>end"}
