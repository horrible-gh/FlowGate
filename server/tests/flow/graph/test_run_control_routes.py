"""Run control routes: ``POST /runs/{run_id}/pause``, ``/stop`` and ``/resume`` — the contract of each route
(success, refusals, input errors and the route's own error codes)."""
import pytest

from flowgate.workspace.project.repository import groups
from testkit.seed import flow_graph


@pytest.fixture
def line(flow, admin_user, held_ai):
    return flow_graph.working_line(flow, admin_user, 2)


@pytest.fixture
def run(flow, admin_user, line):
    return flow_graph.start(flow, admin_user)


@pytest.fixture
def paused(client, run):
    response = client.post(f"/api/v1/runs/{run['run_id']}/pause", json={})
    assert response.status_code == 200, response.json()
    return run


# ── pause ────────────────────────────────────────────────────────────────────

def test_pause_holds_a_running_run_with_its_open_cards(client, run):
    response = client.post(f"/api/v1/runs/{run['run_id']}/pause", json={"reason": "Lunch break"})

    assert response.status_code == 200, response.json()
    assert response.json()["run"]["status"] == "paused"
    assert response.json()["run"]["open_node_keys"] == run["open_node_keys"]
    assert flow_graph.run_row(run["run_id"])["status"] == "paused"


def test_pause_of_a_paused_run_is_refused(client, paused):
    response = client.post(f"/api/v1/runs/{paused['run_id']}/pause", json={})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "run_not_running" and error["params"]["status"] == "paused"


# ── stop ─────────────────────────────────────────────────────────────────────

def test_stop_leaves_the_run_idle_stopped(client, run):
    response = client.post(f"/api/v1/runs/{run['run_id']}/stop", json={"reason": "Wrong input"})

    assert response.status_code == 200, response.json()
    row = flow_graph.run_row(run["run_id"])
    assert (row["status"], row["idle_reason"]) == ("idle", "stopped")
    assert response.json()["run"]["status"] == "idle"


def test_stop_of_a_stopped_run_is_refused(client, run):
    client.post(f"/api/v1/runs/{run['run_id']}/stop", json={})

    response = client.post(f"/api/v1/runs/{run['run_id']}/stop", json={})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "run_not_running"


# ── resume ───────────────────────────────────────────────────────────────────

def test_resume_lets_a_paused_run_go_on(client, paused):
    response = client.post(f"/api/v1/runs/{paused['run_id']}/resume", json={})

    assert response.status_code == 200, response.json()
    assert response.json()["run"]["status"] == "running"


def test_resume_with_a_mode_records_a_new_command(client, paused):
    response = client.post(f"/api/v1/runs/{paused['run_id']}/resume", json={"mode": "step"})

    assert response.status_code == 200, response.json()
    assert response.json()["run"]["mode"] == "step"


def test_resume_of_a_running_run_is_refused(client, run):
    response = client.post(f"/api/v1/runs/{run['run_id']}/resume", json={})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "run_not_stopped" and error["params"]["status"] == "running"


def test_resume_while_an_ai_answers_a_cards_question_is_refused(client, paused, line, admin_user):
    card = line["keys"]["a"]
    execution = flow_graph.running_execution(paused["run_id"], card)
    flow_graph.ai_question(line["root_binding"]["doc_id"], admin_user, execution["ai_run_id"])

    response = client.post(f"/api/v1/runs/{paused['run_id']}/resume", json={})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "qa_responding" and error["params"]["node_keys"] == [card]
    assert flow_graph.run_row(paused["run_id"])["status"] == "paused"


def test_resume_on_an_archived_flow_is_refused(client, paused, flow, admin_user):
    groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    response = client.post(f"/api/v1/runs/{paused['run_id']}/resume", json={})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_archived"


# ── shared refusals and input errors ─────────────────────────────────────────

def test_pause_without_credentials_is_refused(api_client, run):
    response = api_client().post(f"/api/v1/runs/{run['run_id']}/pause", json={})

    assert response.status_code == 401


def test_stop_without_credentials_is_refused(api_client, run):
    response = api_client().post(f"/api/v1/runs/{run['run_id']}/stop", json={})

    assert response.status_code == 401
    assert flow_graph.run_row(run["run_id"])["status"] == "running"


def test_resume_without_credentials_is_refused(api_client, paused):
    response = api_client().post(f"/api/v1/runs/{paused['run_id']}/resume", json={})

    assert response.status_code == 401


def test_pause_by_an_outsider_is_refused(api_client, outsider, run):
    response = api_client(outsider).post(f"/api/v1/runs/{run['run_id']}/pause", json={})

    assert response.status_code == 403
    assert flow_graph.run_row(run["run_id"])["status"] == "running"


def test_stop_by_an_outsider_is_refused(api_client, outsider, run):
    response = api_client(outsider).post(f"/api/v1/runs/{run['run_id']}/stop", json={})

    assert response.status_code == 403
    assert flow_graph.run_row(run["run_id"])["status"] == "running"


def test_resume_by_an_outsider_is_refused(api_client, outsider, paused):
    response = api_client(outsider).post(f"/api/v1/runs/{paused['run_id']}/resume", json={})

    assert response.status_code == 403
    assert flow_graph.run_row(paused["run_id"])["status"] == "paused"


@pytest.mark.parametrize("body", [{"reason": 5}, {"reason": "x" * 501}, ["stop"]])
def test_pause_with_an_invalid_body_is_refused(client, run, body):
    response = client.post(f"/api/v1/runs/{run['run_id']}/pause", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("body", [{"reason": 5}, {"reason": "x" * 501}])
def test_stop_with_an_invalid_body_is_refused(client, run, body):
    response = client.post(f"/api/v1/runs/{run['run_id']}/stop", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert flow_graph.run_row(run["run_id"])["status"] == "running"


@pytest.mark.parametrize("body", [{"mode": "all"}, {"reason": ["x"]}])
def test_resume_with_an_invalid_body_is_refused(client, paused, body):
    response = client.post(f"/api/v1/runs/{paused['run_id']}/resume", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_pause_of_an_unknown_run_is_not_found(client, store):
    response = client.post("/api/v1/runs/run_missing/pause", json={})

    assert response.status_code == 404


def test_stop_of_an_unknown_run_is_not_found(client, store):
    response = client.post("/api/v1/runs/run_missing/stop", json={})

    assert response.status_code == 404


def test_resume_of_an_unknown_run_is_not_found(client, store):
    response = client.post("/api/v1/runs/run_missing/resume", json={})

    assert response.status_code == 404
