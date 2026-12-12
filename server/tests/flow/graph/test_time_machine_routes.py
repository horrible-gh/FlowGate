"""``POST /runs/{run_id}/nodes/{node_key}/time-machine``: a done card and what followed it go back to pending (the run
stays idle until the next command opens them with new attempts); every refusal leaves the run and its cards as they
were."""
import pytest

from flowgate.flow.graph.store import run_store

from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from testkit.seed import flow_graph


@pytest.fixture
def waiting(flow, admin_user):
    """``root -> card a`` started with no AI roles: the run is idle and card ``a`` waits open for a person.
    Returns ``(run_id, key of a)``."""
    graph = flow_graph.linear(flow, admin_user, 1)
    run = flow_graph.start(flow, admin_user)
    return run["run_id"], graph["keys"]["a"]


@pytest.fixture
def decided(client, flow, admin_user):
    """``root -> confirm g -> card a`` started; a person confirmed ``g`` (no Git work: no automatic approval,
    ``merge_mode`` hold), so ``g`` is done and ``a`` waits open. Returns ``(run_id, key of g, key of a)``."""
    graph = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.gate("g"), flow_graph.card("a")],
                               [("r", "g"), ("g", "a")])
    gate, card = graph["keys"]["g"], graph["keys"]["a"]
    for field, value in (("auto_approve", False), ("merge_mode", "hold")):
        response = client.patch(f"/api/v1/flows/{flow['group_id']}/nodes/{gate}/settings",
                                json={"field": field, "value": value})
        assert response.status_code == 200, response.json()
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    response = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision",
                           json={"decision": "confirm", "request_id": "req-1"})
    assert response.status_code == 200, response.json()
    return run_id, gate, card


def test_a_done_card_and_what_followed_go_back_to_pending(client, decided):
    run_id, gate, card = decided

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/time-machine")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["time_machine"]["operation_status"] == "completed"
    assert body["time_machine"]["impact"]["node_keys"] == sorted([gate, card])
    assert body["time_machine"]["reverts"] == []
    rewound = {attempt["node_key"] for attempt in body["time_machine"]["impact"]["attempts"]}
    assert gate in rewound and set(body["time_machine"]["invalidated_attempt_ids"])
    states = flow_graph.node_states(run_id)
    assert (states[gate], states[card]) == ("pending", "pending")
    assert flow_graph.run_row(run_id)["status"] == "idle"


def test_the_next_command_after_a_rewind_opens_the_card_with_a_new_attempt(client, flow, admin_user, decided):
    run_id, gate, card = decided
    rewound = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/time-machine").json()["time_machine"]
    before = next(a["attempt_id"] for a in rewound["impact"]["attempts"] if a["node_key"] == gate)

    run = flow_graph.start(flow, admin_user)

    assert run["run_id"] == run_id and run["open_node_keys"] == [gate]
    assert flow_graph.node_states(run_id)[card] == "pending"
    after = run_store.active_attempt_id(run_id, gate)
    assert after is not None and after != before


def test_a_card_rewound_already_cannot_be_rewound_again(client, decided):
    run_id, gate, _card = decided
    assert client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/time-machine").status_code == 200

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/time-machine")

    assert response.status_code == 409
    codes = [reason["code"] for reason in response.json()["error"]["params"]["reasons"]]
    assert "node_not_done" in codes


def test_a_card_that_is_not_done_cannot_be_rewound(client, waiting):
    run_id, key = waiting
    before = flow_graph.node_states(run_id)

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{key}/time-machine")

    assert response.status_code == 409, response.json()
    error = response.json()["error"]
    assert error["code"] == "graph_time_machine_blocked"
    assert error["params"]["allowed"] is False
    reasons = {reason["code"]: reason for reason in error["params"]["reasons"]}
    assert "node_not_done" in reasons and reasons["node_not_done"]["message"]
    assert flow_graph.node_states(run_id) == before


def test_a_card_outside_the_run_scope_cannot_be_rewound(client, waiting):
    run_id, _key = waiting

    response = client.post(f"/api/v1/runs/{run_id}/nodes/gn_nowhere/time-machine", json={})

    assert response.status_code == 409
    codes = [reason["code"] for reason in response.json()["error"]["params"]["reasons"]]
    assert "node_outside_run_scope" in codes


def test_a_running_run_is_locked(client, flow, admin_user, held_ai):
    key = flow_graph.working_line(flow, admin_user, 1)["keys"]["a"]
    run_id = flow_graph.start(flow, admin_user)["run_id"]

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{key}/time-machine")

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "graph_run_locked" and error["params"]["run_id"] == run_id
    assert flow_graph.run_row(run_id)["status"] == "running"


@pytest.mark.parametrize("body, field, reason", [
    ({"node_key": "x"}, "node_key", "unknown_field"),
    ([1], "body", "not_an_object"),
])
def test_a_body_with_fields_is_refused(client, waiting, body, field, reason):
    run_id, key = waiting

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{key}/time-machine", json=body)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["params"]["errors"] == [{"field": field, "reason": reason}]


def test_time_machine_is_refused_without_credentials_or_write_permission(api_client, waiting, outsider):
    run_id, key = waiting

    assert api_client().post(f"/api/v1/runs/{run_id}/nodes/{key}/time-machine").status_code == 401
    assert api_client(outsider).post(f"/api/v1/runs/{run_id}/nodes/{key}/time-machine").status_code == 403


def test_time_machine_on_a_missing_run_is_not_found(client, waiting):
    run_id, key = waiting

    response = client.post(f"/api/v1/runs/{run_id}x/nodes/{key}/time-machine")

    assert response.status_code == 404


@pytest.mark.parametrize("change, code", [
    (lambda flow, user: groups.set_archive(flow["group_id"], True, user["user_id"]), "flow_archived"),
    (lambda flow, user: process.dispose_group(flow["group_id"], "other", "Dropped"), "flow_disposed"),
])
def test_time_machine_on_an_archived_or_disposed_flow_is_refused(client, flow, admin_user, waiting, change, code):
    run_id, key = waiting
    change(flow, admin_user)

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{key}/time-machine")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code
