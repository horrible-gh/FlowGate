"""``POST /runs/{run_id}/nodes/{node_key}/gate-decision``: a person's decision on a confirm card of a run on the product
rule (``human_confirm_v1``: confirm only, reject is removed). A confirm with no Git work finishes the card at once and
opens what follows; its request key replays the stored decision. Every refusal leaves the confirm card as it was."""
import pytest

from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from testkit.seed import flow_graph


@pytest.fixture
def gated(flow, admin_user):
    """``root -> confirm g -> card a`` started: the root is done and the confirm card ``g`` is open.
    Returns ``(run_id, key of g, key of a)``."""
    graph = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.gate("g"), flow_graph.card("a")],
                               [("r", "g"), ("g", "a")])
    run = flow_graph.start(flow, admin_user)
    return run["run_id"], graph["keys"]["g"], graph["keys"]["a"]


def set_card(client, flow, node_key, **values):
    for field, value in values.items():
        response = client.patch(f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/settings",
                                json={"field": field, "value": value})
        assert response.status_code == 200, response.json()


@pytest.fixture
def manual(client, flow, admin_user):
    """``root -> confirm g -> card a`` whose confirm card a person decides with no Git work (no automatic approval,
    ``merge_mode`` hold), started: ``g`` is open. Returns ``(run_id, key of g, key of a)``."""
    graph = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.gate("g"), flow_graph.card("a")],
                               [("r", "g"), ("g", "a")])
    set_card(client, flow, graph["keys"]["g"], auto_approve=False, merge_mode="hold")
    run = flow_graph.start(flow, admin_user)
    return run["run_id"], graph["keys"]["g"], graph["keys"]["a"]


def decide(client, run_id, node_key, **body):
    return client.post(f"/api/v1/runs/{run_id}/nodes/{node_key}/gate-decision", json=body)


def gate_status(gated):
    run_id, gate, _card = gated
    return flow_graph.node_states(run_id)[gate]


def test_the_confirm_card_is_open_after_the_start(gated):
    assert gate_status(gated) == "open"


def test_a_confirm_that_applies_to_git_in_a_flow_without_git_is_refused(client, gated):
    run_id, gate, _card = gated

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision",
                           json={"decision": "confirm", "comment": "Looks right", "request_id": "req-1"})

    assert response.status_code == 409, response.json()
    error = response.json()["error"]
    assert error["code"] == "gate_git_unavailable" and error["params"]["reason"] == "git_disabled"
    assert gate_status(gated) == "open"


def test_reject_is_removed_and_leaves_the_card_open(client, gated):
    run_id, gate, _card = gated

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision", json={"decision": "reject"})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "gate_reject_removed" and error["params"]["decision"] == "reject"
    assert gate_status(gated) == "open"


def test_a_decision_drawn_from_another_round_is_refused(client, gated):
    run_id, gate, _card = gated

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision",
                           json={"decision": "confirm", "expected_attempt_id": "att_other"})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "gate_context_changed" and error["params"]["reason"] == "attempt"
    assert gate_status(gated) == "open"


def test_a_decision_drawn_from_other_settings_is_refused(client, gated):
    run_id, gate, _card = gated

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision",
                           json={"decision": "confirm", "expected_settings_version": 9999})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "gate_context_changed" and error["params"]["reason"] == "settings_version"


def test_a_decision_on_a_card_that_is_no_confirm_card_is_refused(client, gated):
    run_id, _gate, card = gated

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{card}/gate-decision", json={"decision": "confirm"})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "node_not_gate" and error["params"]["node_type"] == "custom"


def test_a_confirm_card_not_reached_yet_is_not_open(client, flow, admin_user):
    graph = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a"), flow_graph.gate("g")],
                               [("r", "a"), ("a", "g")])
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    gate = graph["keys"]["g"]

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision", json={"decision": "confirm"})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "node_not_open" and error["params"]["status"] == flow_graph.node_states(run_id)[gate]
    assert error["params"]["status"] != "open"


@pytest.mark.parametrize("body, field", [
    ({}, "decision"),
    ({"decision": "maybe"}, "decision"),
    ({"decision": "confirm", "comment": 5}, "comment"),
    ({"decision": "confirm", "expected_settings_version": -1}, "expected_settings_version"),
    ("confirm", "body"),
])
def test_an_invalid_decision_body_is_refused(client, gated, body, field):
    run_id, gate, _card = gated

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision", json=body)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert field in [item["field"] for item in error["params"]["errors"]]
    assert gate_status(gated) == "open"


def test_a_decision_is_refused_without_credentials_or_write_permission(api_client, gated, outsider):
    run_id, gate, _card = gated
    body = {"decision": "confirm"}

    assert api_client().post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision", json=body).status_code == 401
    assert api_client(outsider).post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision", json=body).status_code == 403
    assert gate_status(gated) == "open"


def test_a_decision_on_a_missing_run_is_not_found(client, gated):
    run_id, gate, _card = gated

    response = client.post(f"/api/v1/runs/{run_id}x/nodes/{gate}/gate-decision", json={"decision": "confirm"})

    assert response.status_code == 404

def test_a_confirm_without_git_work_finishes_the_card_and_opens_the_next(client, manual):
    run_id, gate, card = manual
    assert flow_graph.node_states(run_id)[gate] == "open"

    response = decide(client, run_id, gate, decision="confirm", comment="Looks right", request_id="req-1")

    assert response.status_code == 200, response.json()
    decision = response.json()["decision"]
    assert (decision["status"], decision["decision"], decision["request_id"]) == ("succeeded", "confirm", "req-1")
    assert decision["comment"] == "Looks right" and decision["node_key"] == gate
    states = flow_graph.node_states(run_id)
    assert (states[gate], states[card]) == ("done", "open")
    assert card in response.json()["run"]["open_node_keys"]
    causes = [cause for key, _old, new, cause in flow_graph.run_events(run_id) if key == gate and new == "done"]
    assert causes == ["gate_confirmed"]


def test_the_same_request_sent_again_answers_the_stored_decision(client, manual):
    run_id, gate, _card = manual
    first = decide(client, run_id, gate, decision="confirm", comment="Once", request_id="req-1")
    assert first.status_code == 200, first.json()

    again = decide(client, run_id, gate, decision="confirm", comment="Once", request_id="req-1")

    assert again.status_code == 200, again.json()
    assert again.json()["decision"]["decision_id"] == first.json()["decision"]["decision_id"]
    confirmed = [cause for key, _old, _new, cause in flow_graph.run_events(run_id) if cause == "gate_confirmed"]
    assert confirmed == ["gate_confirmed"]


def test_a_request_id_reused_with_other_content_is_a_conflict(client, manual):
    run_id, gate, _card = manual
    first = decide(client, run_id, gate, decision="confirm", comment="First", request_id="req-1")

    response = decide(client, run_id, gate, decision="confirm", comment="Second", request_id="req-1")

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "gate_request_conflict"
    assert error["params"]["decision_id"] == first.json()["decision"]["decision_id"]


def test_a_new_decision_on_a_finished_confirm_card_is_not_open(client, manual):
    run_id, gate, _card = manual
    assert decide(client, run_id, gate, decision="confirm", request_id="req-1").status_code == 200

    response = decide(client, run_id, gate, decision="confirm", request_id="req-2")

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "node_not_open" and error["params"]["status"] == "done"


@pytest.mark.parametrize("change, code", [
    (lambda flow, user: groups.set_archive(flow["group_id"], True, user["user_id"]), "flow_archived"),
    (lambda flow, user: process.dispose_group(flow["group_id"], "other", "Dropped"), "flow_disposed"),
])
def test_a_decision_on_an_archived_or_disposed_flow_is_refused(client, flow, admin_user, manual, change, code):
    run_id, gate, _card = manual
    change(flow, admin_user)

    response = decide(client, run_id, gate, decision="confirm", request_id="req-1")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code
    assert flow_graph.node_states(run_id)[gate] == "open"
