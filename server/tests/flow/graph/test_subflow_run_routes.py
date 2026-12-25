"""``subflow`` of ``POST /flows/{flow_id}/runs`` and ``POST /runs/{run_id}/resume``: the command is for the cards inside
one subflow, and it is refused before anything opens when that subflow cannot run yet."""
import pytest

from testkit.seed import flow_graph, flow_graph_work


@pytest.fixture
def confirmed(flow, admin_user):
    """``confirmed(main, inside)``: the requirement written and the drawing confirmed; its keys."""
    def go(main, inside=("start x end",)):
        return flow_graph_work.confirmed(flow, admin_user, main, inside)

    return go


@pytest.fixture
def start(client, flow):
    def go(**body):
        return client.post(f"/api/v1/flows/{flow['group_id']}/runs", json=body)

    return go


def refusal(response, status):
    assert response.status_code == status, response.json()
    return response.json()["error"]["code"], response.json()["error"]["params"]


def test_the_run_started_for_a_subflow_tells_it(client, flow, confirmed, start):
    keys = confirmed(["r s b"])

    response = start(mode="full", subflow=keys["s"])

    assert response.status_code == 201, response.json()
    run = response.json()["run"]
    assert (run["mode"], run["subflow"]) == ("full", keys["s"])
    states = flow_graph.node_states(run["run_id"])
    assert (states[keys["x"]], states[keys["b"]]) == ("open", "pending")
    assert client.get(f"/api/v1/flows/{flow['group_id']}/runs/current").json()["run"]["subflow"] == keys["s"]


def test_a_card_before_the_subflow_that_is_not_done_refuses_it(flow, confirmed, start):
    keys = confirmed(["r a s b"])

    code, params = refusal(start(mode="full", subflow=keys["s"]), 409)

    assert (code, params["reason"], params["node_keys"]) == ("subflow_not_ready", "cards_not_done", [keys["a"]])
    assert params["subflow_key"] == keys["s"]


def test_a_subflow_the_requirement_does_not_lead_to_is_refused(confirmed, start):
    keys = confirmed(["r a", "s b"])

    code, params = refusal(start(mode="step", subflow=keys["s"]), 409)

    assert (code, params["reason"], params["node_keys"]) == ("subflow_not_ready", "not_connected", [])


def test_a_card_that_is_no_subflow_is_not_found(confirmed, start):
    keys = confirmed(["r a s b"])

    assert refusal(start(subflow=keys["a"]), 404)[0] == "subflow_not_found"
    assert refusal(start(subflow="gn_missing"), 404)[0] == "subflow_not_found"


@pytest.mark.parametrize("value", [5, "", ["gn_a"]])
def test_a_subflow_that_is_no_card_key_is_an_invalid_request(confirmed, start, value):
    confirmed(["r s b"])

    code, params = refusal(start(subflow=value), 422)

    assert code == "invalid_request" and [e["field"] for e in params["errors"]] == ["subflow"]


def test_the_same_command_request_is_answered_again_only_for_the_same_subflow(confirmed, start):
    keys = confirmed(["r s b"])
    cid = "3f0c1f0e-6f3a-4d57-9f0e-0a4f3f1f5a01"
    first = start(mode="full", subflow=keys["s"], command_request_id=cid)
    assert first.status_code == 201, first.json()

    again = start(mode="full", subflow=keys["s"], command_request_id=cid)
    other = start(mode="full", command_request_id=cid)

    assert again.status_code == 201 and again.json()["run"]["run_id"] == first.json()["run"]["run_id"]
    assert other.status_code == 409, other.json()


def test_resume_takes_the_subflow_too(client, flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r a s b"], ["start x end"], mode="step")
    keys = work.keys
    path = f"/api/v1/runs/{work.run_id}/resume"
    code, params = refusal(client.post(path, json={"mode": "full", "subflow": keys["s"]}), 409)
    assert (code, params["node_keys"]) == ("subflow_not_ready", [keys["a"]])
    work.finish("a")

    response = client.post(path, json={"mode": "full", "subflow": keys["s"]})

    assert response.status_code == 200, response.json()
    assert response.json()["run"]["subflow"] == keys["s"] and work.told("open") == {"x"}
