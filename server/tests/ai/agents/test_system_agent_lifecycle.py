"""System Agent enrollment, credential revocation and deletion, and who may call the management routes."""
import pytest

from testkit.seed import ai_agents as agent_seed

ROUTES = [
    ("GET", "/api/v1/system/agents", None),
    ("POST", "/api/v1/system/agents", {"name": "x"}),
    ("GET", "/api/v1/system/agents/{aid}", None),
    ("PATCH", "/api/v1/system/agents/{aid}", {"name": "y"}),
    ("POST", "/api/v1/system/agents/{aid}/enrollments", {}),
    ("POST", "/api/v1/system/agents/{aid}/credential/revoke", {}),
    ("DELETE", "/api/v1/system/agents/{aid}", None),
]


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_a_user_without_the_system_permission_is_refused_on_every_route(worker_client, method, path, body):
    created = agent_seed.create(name="Guarded")

    response = worker_client.request(method, path.format(aid=created["agent_id"]), json=body)

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_an_anonymous_request_is_refused_on_every_route(anonymous_client, method, path, body):
    created = agent_seed.create(name="Guarded")

    response = anonymous_client.request(method, path.format(aid=created["agent_id"]), json=body)

    assert response.status_code == 401


def test_issue_answers_a_one_time_token_and_marks_the_enrollment_pending(client):
    created = agent_seed.create()

    response = client.post(f"/api/v1/system/agents/{created['agent_id']}/enrollments", json={})

    body = response.json()
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    assert body["agent_id"] == created["agent_id"] and body["enrollment_token"].startswith("enr_")
    seen = client.get(f"/api/v1/system/agents/{created['agent_id']}").json()
    assert (seen["enrollment_status"], seen["enrollment_expires_at"]) == ("pending", body["expires_at"])
    assert "enrollment_token" not in seen


def test_issue_for_a_disabled_agent_is_refused(client):
    created = agent_seed.create()
    client.patch(f"/api/v1/system/agents/{created['agent_id']}", json={"enabled": False})

    response = client.post(f"/api/v1/system/agents/{created['agent_id']}/enrollments", json={})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "enrollment_not_allowed"


def test_issue_for_an_unknown_agent_is_not_found(client):
    response = client.post("/api/v1/system/agents/agt_missing/enrollments", json={})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "agent_not_found"


def test_issue_with_a_body_field_is_refused(client):
    created = agent_seed.create()

    response = client.post(f"/api/v1/system/agents/{created['agent_id']}/enrollments", json={"ttl": 5})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"


def test_issue_without_the_server_secret_is_unavailable_and_says_which_setting(client, monkeypatch):
    created = agent_seed.create()
    monkeypatch.delenv("FLOWGATE_AGENT_PEPPER")

    response = client.post(f"/api/v1/system/agents/{created['agent_id']}/enrollments", json={})

    error = response.json()["error"]
    assert response.status_code == 503
    assert (error["code"], error["details"]["reason"]) == ("temporarily_unavailable", "agent_pepper_not_configured")
    assert client.get(f"/api/v1/system/agents/{created['agent_id']}").json()["enrollment_status"] == "none"


def test_revoke_ends_the_credential_and_keeps_the_registration_history(client, agent, api_client, heartbeat_body):
    response = client.post(f"/api/v1/system/agents/{agent['agent_id']}/credential/revoke", json={})

    body = response.json()
    assert response.status_code == 200
    assert (body["registration_status"], body["credential_status"], body["has_registration_history"]) == (
        "revoked", "revoked", True)
    machine_client = api_client(token=agent["credential"])
    refused = machine_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"]))
    assert refused.status_code == 401 and refused.json() == {"detail": "unauthorized"}


def test_revoke_also_cancels_a_pending_enrollment_token(client):
    created = agent_seed.create()
    agent_seed.issue(created["agent_id"])

    response = client.post(f"/api/v1/system/agents/{created['agent_id']}/credential/revoke", json={})

    assert response.status_code == 200
    assert (response.json()["enrollment_status"], response.json()["registration_status"]) == ("none", "unregistered")


def test_revoke_of_an_unknown_agent_is_not_found(client):
    response = client.post("/api/v1/system/agents/agt_missing/credential/revoke", json={})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "agent_not_found"


def test_delete_removes_the_agent_from_the_list_and_ends_its_credential(client, agent, api_client, heartbeat_body):
    response = client.delete(f"/api/v1/system/agents/{agent['agent_id']}")

    assert response.status_code == 204 and response.content == b""
    assert client.get(f"/api/v1/system/agents/{agent['agent_id']}").status_code == 404
    assert agent["agent_id"] not in [row["agent_id"] for row in client.get("/api/v1/system/agents").json()["agents"]]
    machine_client = api_client(token=agent["credential"])
    assert machine_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"])).status_code == 401


def test_delete_of_an_unknown_agent_is_not_found(client):
    response = client.delete("/api/v1/system/agents/agt_missing")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "agent_not_found"


def test_delete_of_an_agent_an_ai_connection_runs_on_is_refused(client):
    in_use = agent_seed.used_by_connection()

    response = client.delete(f"/api/v1/system/agents/{in_use['agent_id']}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "agent_in_use"
    assert client.get(f"/api/v1/system/agents/{in_use['agent_id']}").status_code == 200


@pytest.mark.parametrize("progress", ["queued", "claimed", "started"])
def test_delete_while_a_job_is_in_progress_is_refused(client, agent, progress):
    if progress == "queued":
        agent_seed.enqueue(agent["agent_id"])
    else:
        agent_seed.claimed(agent, start_it=progress == "started")

    response = client.delete(f"/api/v1/system/agents/{agent['agent_id']}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "agent_has_active_jobs"


def test_delete_after_the_jobs_finished_succeeds(client, agent):
    job = agent_seed.claimed(agent, start_it=True)
    agent_seed.report(agent["credential"], job, "DONE")

    response = client.delete(f"/api/v1/system/agents/{agent['agent_id']}")

    assert response.status_code == 204
