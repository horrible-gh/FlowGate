"""The Agent's own routes: enrollment with a one-time token and the heartbeat that keeps it online."""
import pytest

from testkit.seed import ai_agents as agent_seed


def test_enrollment_exchanges_the_token_for_a_credential_and_the_wire_constants(anonymous_client, enroll_body):
    created = agent_seed.create()
    token = agent_seed.issue(created["agent_id"])

    response = anonymous_client.post("/api/v1/agent/enrollments", json=enroll_body(token))

    body = response.json()
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    assert body["agent_id"] == created["agent_id"] and body["agent_credential"].startswith("agc_")
    assert (body["protocol_version"], body["supported_protocol_versions"],
            body["heartbeat_interval_seconds"], body["online_ttl_seconds"]) == (1, [1], 30, 90)


def test_the_token_works_once_and_the_registration_shows_on_the_agent(anonymous_client, client, enroll_body):
    created = agent_seed.create()
    token = agent_seed.issue(created["agent_id"])
    anonymous_client.post("/api/v1/agent/enrollments", json=enroll_body(token))

    again = anonymous_client.post("/api/v1/agent/enrollments", json=enroll_body(token))

    assert again.status_code == 409 and again.json()["error"]["code"] == "enrollment_unavailable"
    seen = client.get(f"/api/v1/system/agents/{created['agent_id']}").json()
    assert (seen["registration_status"], seen["enrollment_status"]) == ("registered", "none")


def test_an_unknown_token_is_unavailable(anonymous_client, enroll_body):
    response = anonymous_client.post("/api/v1/agent/enrollments", json=enroll_body("enr_unknown"))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "enrollment_unavailable"


def test_a_token_is_unavailable_after_its_time_and_after_a_newer_one(anonymous_client, enroll_body, agent_silence):
    expired = agent_seed.create()
    old_token = agent_seed.issue(expired["agent_id"])
    replaced = agent_seed.create()
    first = agent_seed.issue(replaced["agent_id"])
    agent_seed.issue(replaced["agent_id"])
    agent_silence.advance(601)

    late = anonymous_client.post("/api/v1/agent/enrollments", json=enroll_body(old_token))
    stale = anonymous_client.post("/api/v1/agent/enrollments", json=enroll_body(first))

    assert (late.status_code, late.json()["error"]["code"]) == (409, "enrollment_unavailable")
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "enrollment_unavailable")


def test_a_token_of_a_disabled_agent_is_unavailable(anonymous_client, client, enroll_body):
    created = agent_seed.create()
    token = agent_seed.issue(created["agent_id"])
    client.patch(f"/api/v1/system/agents/{created['agent_id']}", json={"enabled": False})

    response = anonymous_client.post("/api/v1/agent/enrollments", json=enroll_body(token))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "enrollment_unavailable"


def test_an_unsupported_protocol_is_refused_and_keeps_the_token(anonymous_client, enroll_body):
    created = agent_seed.create()
    token = agent_seed.issue(created["agent_id"])

    refused = anonymous_client.post("/api/v1/agent/enrollments", json=enroll_body(token, protocol_version=2))
    accepted = anonymous_client.post("/api/v1/agent/enrollments", json=enroll_body(token))

    error = refused.json()["error"]
    assert refused.status_code == 409 and error["code"] == "protocol_incompatible"
    assert error["details"] == {"received_version": 2, "supported_versions": [1]}
    assert accepted.status_code == 201


def test_enrolling_again_replaces_the_credential(anonymous_client, api_client, enroll_body, heartbeat_body):
    created = agent_seed.create()
    first = anonymous_client.post(
        "/api/v1/agent/enrollments", json=enroll_body(agent_seed.issue(created["agent_id"]))).json()["agent_credential"]
    second = anonymous_client.post(
        "/api/v1/agent/enrollments", json=enroll_body(agent_seed.issue(created["agent_id"]))).json()["agent_credential"]

    old_client, new_client = api_client(token=first), api_client(token=second)
    refused = old_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(created["agent_id"]))
    accepted = new_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(created["agent_id"]))

    assert refused.status_code == 401 and accepted.status_code == 200


@pytest.mark.parametrize("body", [
    {},
    {"enrollment_token": "enr_x"},
    {"enrollment_token": "enr_x", "protocol_version": "one", "agent_version": "1", "os": "linux", "architecture": "x"},
    {"enrollment_token": "enr_x", "protocol_version": 1, "agent_version": "1", "os": "linux", "architecture": "x",
     "extra": 1},
])
def test_enrollment_with_an_invalid_body_is_refused_without_echoing_it(anonymous_client, body):
    response = anonymous_client.post("/api/v1/agent/enrollments", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"
    assert "enr_x" not in response.text


def test_heartbeat_reports_the_agent_online_and_returns_its_policy(agent, agent_client, client, heartbeat_body):
    response = agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(
        agent["agent_id"], agent_version="2.0.1", os="darwin", architecture="arm64",
        reported_capabilities={"ai_cli": True, "ai_api": True, "storage": False}))

    body = response.json()
    assert response.status_code == 200
    assert (body["accepted"], body["agent_id"], body["protocol_version"]) == (True, agent["agent_id"], 1)
    assert (body["heartbeat_interval_seconds"], body["online_ttl_seconds"]) == (30, 90)
    assert body["workspace_cleanup"] == {"enabled": True, "retention_hours": 24} and body["max_concurrent_jobs"] == 4
    seen = client.get(f"/api/v1/system/agents/{agent['agent_id']}").json()
    assert (seen["online_status"], seen["agent_version"], seen["os"], seen["architecture"]) == (
        "online", "2.0.1", "darwin", "arm64")
    assert seen["effective_capabilities"] == {"ai_cli": True, "ai_api": True, "storage": False}


def test_heartbeat_returns_the_latest_stored_policy(agent, agent_client, client, heartbeat_body):
    client.patch(f"/api/v1/system/agents/{agent['agent_id']}", json={
        "workspace_cleanup_enabled": False, "workspace_cleanup_retention_hours": 72, "max_concurrent_jobs": 2})

    response = agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"]))

    assert response.json()["workspace_cleanup"] == {"enabled": False, "retention_hours": 72}
    assert response.json()["max_concurrent_jobs"] == 2


@pytest.mark.parametrize("token", [None, "agc_unknown", "not-a-credential"])
def test_heartbeat_without_a_valid_credential_is_refused(api_client, agent, heartbeat_body, token):
    machine_client = api_client(token=token)

    response = machine_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"]))

    assert response.status_code == 401


def test_heartbeat_of_another_agents_identity_is_refused(agent_client, heartbeat_body):
    other = agent_seed.create()

    response = agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(other["agent_id"]))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "agent_identity_mismatch"


def test_heartbeat_of_a_disabled_agent_is_refused(agent, agent_client, client, heartbeat_body):
    client.patch(f"/api/v1/system/agents/{agent['agent_id']}", json={"enabled": False})

    response = agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"]))

    assert response.status_code == 403
    assert response.json() == {"detail": "agent_disabled"}


def test_heartbeat_with_an_unsupported_protocol_marks_the_agent_incompatible_until_a_good_one(
        agent, agent_client, client, heartbeat_body):
    refused = agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"], protocol_version=2))
    marked = client.get(f"/api/v1/system/agents/{agent['agent_id']}").json()
    recovered = agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"]))
    after = client.get(f"/api/v1/system/agents/{agent['agent_id']}").json()

    assert refused.status_code == 409 and refused.json()["error"]["code"] == "protocol_incompatible"
    assert refused.json()["error"]["details"] == {"received_version": 2, "supported_versions": [1]}
    assert (marked["protocol_compatibility"], marked["online_status"], marked["last_rejected_protocol_version"]) == (
        "incompatible", "offline", 2)
    assert recovered.status_code == 200
    assert (after["protocol_compatibility"], after["online_status"], after["last_rejected_protocol_version"]) == (
        "compatible", "online", None)


@pytest.mark.parametrize("body", [
    {"agent_id": "agt_x"},
    {"agent_id": "agt_x", "protocol_version": 1, "agent_version": "1", "os": "linux", "architecture": "x",
     "reported_capabilities": {"ai_cli": True}},
    {"agent_id": "agt_x", "protocol_version": 1, "agent_version": "1", "os": "linux", "architecture": "x",
     "reported_capabilities": {"ai_cli": True, "ai_api": True, "storage": True, "gpu": True}},
])
def test_heartbeat_with_an_invalid_body_is_refused(agent_client, body):
    response = agent_client.post("/api/v1/agent/heartbeat", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"
