"""The Self-check row of a Graph card: its status and the three controls that name one run."""
import pytest

from testkit import seed

CONTROLS = ("force-stop", "cancel-waiting", "mark-ended")


@pytest.fixture
def gate_card(project, admin_user):
    """A card that is not a work card (a gate) on a Flow of its own: Self-check does not apply to it."""
    other = seed.flows.create_flow(project)
    node = seed.cards.add_cards(other, admin_user, ["Gate"], node_type="gate")[0]
    return other, node["node_key"]


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    assert anonymous_client.get("/api/v1/flows/f/nodes/n/self-check").status_code == 401
    assert anonymous_client.post("/api/v1/flows/f/nodes/n/self-check/runs/r1/force-stop").status_code == 401
    assert anonymous_client.post("/api/v1/flows/f/nodes/n/self-check/runs/r1/cancel-waiting").status_code == 401
    assert anonymous_client.post("/api/v1/flows/f/nodes/n/self-check/runs/r1/mark-ended").status_code == 401


def test_a_card_without_a_run_shows_nothing(client, flow, card):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/self-check")

    assert response.status_code == 200, response.json()
    assert response.json()["verification"] == {
        "flow_id": flow["group_id"], "node_key": card, "visible": False, "state": "hidden",
        "run": None, "blocker": None, "actions": [], "stop_reason": None}


def test_a_card_that_is_not_a_work_card_shows_nothing(client, gate_card):
    other, node_key = gate_card

    response = client.get(f"/api/v1/flows/{other['group_id']}/nodes/{node_key}/self-check")

    assert response.status_code == 200
    assert response.json()["verification"]["state"] == "hidden"


def test_an_unknown_card_is_not_found(client, flow, card):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/missing/self-check")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "node_not_found"


@pytest.mark.parametrize("action", CONTROLS)
def test_a_control_of_an_unknown_run_is_not_found(client, flow, card, action):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/self-check/runs/missing/{action}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "selfcheck_run_not_found"


def test_a_control_of_a_card_that_is_not_a_work_card_is_refused(client, gate_card):
    other, node_key = gate_card
    base = f"/api/v1/flows/{other['group_id']}/nodes/{node_key}/self-check/runs/r1"

    stop = client.post(f"{base}/force-stop")
    waiting = client.post(f"{base}/cancel-waiting")
    ended = client.post(f"{base}/mark-ended")

    for response in (stop, waiting, ended):
        assert response.status_code == 409 and response.json()["error"]["code"] == "selfcheck_not_supported"


def test_a_control_of_an_unknown_card_is_not_found(client, flow, card):
    base = f"/api/v1/flows/{flow['group_id']}/nodes/missing/self-check/runs/r1"

    for action in CONTROLS:
        response = client.post(f"{base}/{action}")

        assert response.status_code == 404 and response.json()["error"]["code"] == "node_not_found"


def test_a_status_of_an_unknown_flow_is_not_found(client):
    assert client.get("/api/v1/flows/proj.none.9999/nodes/n/self-check").status_code == 404


def test_a_user_without_a_project_role_is_refused(outsider_client, flow, card):
    base = f"/api/v1/flows/{flow['group_id']}/nodes/{card}/self-check"

    responses = [outsider_client.get(base)] + [outsider_client.post(f"{base}/runs/r1/{action}") for action in CONTROLS]

    for response in responses:
        assert response.status_code == 403


def test_a_worker_token_cannot_use_the_card_row(api_client, worker_token, flow, card):
    client = api_client(token=worker_token())

    status = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/self-check")
    stop = client.post(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/self-check/runs/r1/force-stop")

    assert status.status_code == 403 and status.json()["error"]["code"] == "token_kind_not_allowed"
    assert stop.status_code == 403 and stop.json()["error"]["code"] == "token_kind_not_allowed"
