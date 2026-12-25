"""``DELETE /flows/{flow_id}/graph/subflows/{node_key}``: a subflow card goes with every card inside."""
import pytest

from flowgate.flow.graph.store import definition_store
from testkit import seed
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states


def remove(client, flow, key, version=None):
    if version is None:
        version = (definition_store.draft(flow["group_id"]) or {"draft_version": 0})["draft_version"]
    return client.delete(f"/api/v1/flows/{flow['group_id']}/graph/subflows/{key}", params={"draft_version": version})


def refusal(response, status):
    assert response.status_code == status, response.json()
    error = response.json()["error"]
    assert error["message"]
    return error["code"], error["params"]


def cards_of(flow):
    flow_id = flow["group_id"]
    record = definition_store.draft(flow_id) or definition_store.revision(
        flow_id, definition_store.latest_revision_no(flow_id))
    return {node["node_key"] for node in record["nodes"]}


@pytest.mark.parametrize("main, inside, after", [
    (["r s b"], [], "r>b"), (["r s b", "z"], ["start x end", "y"], "r>b z"), (["r b", "s"], ["start x end"], "r>b")],
    ids=["empty", "with cards", "without an arrow"])
def test_a_subflow_is_removed_with_its_cards_and_its_neighbours_are_joined(client, flow, admin_user, main, inside,
                                                                           after):
    keys = flow_graph.drawn(flow, admin_user, main, inside)

    response = remove(client, flow, keys["s"])

    assert response.status_code == 200, response.json()
    body = response.json()
    gone = {keys[name] for name in ("s", "start", "end", "x", "y") if name in keys}
    assert set(body["removed_node_keys"]) == gone and body["subflow"] == keys["s"]
    assert not cards_of(flow) & gone
    assert flow_graph.chart(flow, keys) == (set(after.split()), set())
    assert body["draft_version"] == definition_store.draft(flow["group_id"])["draft_version"]


def test_the_cards_that_stay_keep_their_place(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b c", "z"], ["start x end"])

    def places():
        nodes = client.get(f"/api/v1/flows/{flow['group_id']}/canvas", params={"view": "draft"}).json()["nodes"]
        return {n["node_key"]: (n["position"]["x"], n["position"]["y"]) for n in nodes if n["node_key"] != keys["s"]}

    before = places()

    assert remove(client, flow, keys["s"]).status_code == 200
    assert places() == before


@pytest.mark.parametrize("name, status, reason", [
    ("x", "done", "card_started"), ("y", "open", "card_started"), ("b", "done", "next_card_started")])
def test_a_subflow_is_not_removed_once_a_card_has_started(client, flow, admin_user, name, status, reason):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start x end", "y"])
    flow_graph.confirm_stored(flow, admin_user)
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    states.ran(run_id, [keys["r"]])
    write = states.set_status if flow_graph.node_row(run_id, keys[name]) else states.left_over
    write(run_id, keys[name], status)

    code, params = refusal(remove(client, flow, keys["s"]), 409)

    assert (code, params["reason"], params["node_keys"]) == ("subflow_card_started", reason, [keys[name]])
    assert {keys["s"], keys["x"], keys["y"]} <= cards_of(flow)


def test_a_flow_that_runs_keeps_its_subflow(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])
    flow_graph.confirm_stored(flow, admin_user)
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    states.held(run_id, "running")

    assert refusal(remove(client, flow, keys["s"]), 409)[0] == "graph_run_locked"


@pytest.mark.parametrize("name, version, status, code", [
    ("b", None, 404, "subflow_not_found"), ("s", 1, 409, "draft_version_conflict"), ("s", "x", 422, "invalid_request")])
def test_a_wrong_card_or_version_is_refused(client, flow, admin_user, name, version, status, code):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start x end"])

    assert refusal(remove(client, flow, keys[name], version), status)[0] == code
    assert keys["s"] in cards_of(flow)


def test_a_subflow_of_an_unknown_flow_is_not_found(client, flow):
    response = client.delete(f"/api/v1/flows/{flow['group_id']}x/graph/subflows/gn_any", params={"draft_version": 1})

    assert response.status_code == 404


def test_only_a_person_who_may_change_the_flow_removes_a_subflow(api_client, flow, admin_user, outsider):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])
    document = seed.documents.create_document(flow, admin_user)
    worker = api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])

    as_worker, *others = (remove(caller, flow, keys["s"]) for caller in (worker, api_client(outsider), api_client()))

    assert refusal(as_worker, 403)[0] == "token_kind_not_allowed"
    assert [response.status_code for response in others] == [403, 401]
    assert keys["s"] in cards_of(flow)
