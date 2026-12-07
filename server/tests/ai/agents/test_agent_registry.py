"""What the registry reports about an Agent: its registration, online state, capabilities, policy and load."""
import pytest

from flowgate.ai.agents.registry import AgentError, AgentService
from testkit.seed import ai_agents as agent_seed


def test_an_enrolled_agent_that_never_reported_is_registered_but_offline(client):
    created = agent_seed.create()
    agent_seed.enroll(created["agent_id"])

    seen = client.get(f"/api/v1/system/agents/{created['agent_id']}").json()

    assert (seen["registration_status"], seen["credential_status"], seen["enrollment_status"], seen["online_status"]) == (
        "registered", "active", "none", "offline")


def test_a_heartbeat_makes_the_agent_online_and_silence_makes_it_offline_again(client, agent, pass_time):
    online = client.get(f"/api/v1/system/agents/{agent['agent_id']}").json()["online_status"]
    pass_time(80)
    still = client.get(f"/api/v1/system/agents/{agent['agent_id']}").json()["online_status"]
    pass_time(11)
    silent = client.get(f"/api/v1/system/agents/{agent['agent_id']}").json()["online_status"]
    agent_seed.report_in(agent["agent_id"], agent["credential"])
    back = client.get(f"/api/v1/system/agents/{agent['agent_id']}").json()["online_status"]

    assert (online, still, silent, back) == ("online", "online", "offline", "online")


def test_a_disabled_agent_is_offline_whatever_its_last_heartbeat(client, agent):
    client.patch(f"/api/v1/system/agents/{agent['agent_id']}", json={"enabled": False})

    seen = client.get(f"/api/v1/system/agents/{agent['agent_id']}").json()

    assert (seen["enabled"], seen["online_status"], seen["registration_status"]) == (False, "offline", "registered")


def test_effective_capabilities_are_what_the_agent_reported_not_what_is_configured(client):
    without_cli = agent_seed.registered(ai_cli=False)

    seen = client.get(f"/api/v1/system/agents/{without_cli['agent_id']}").json()

    assert seen["configured_capabilities"]["ai_cli"] is True
    assert seen["reported_capabilities"] == {"ai_cli": False, "ai_api": False, "storage": False}
    assert seen["effective_capabilities"] == {"ai_cli": False, "ai_api": False, "storage": False}


def test_a_revoked_agent_is_offline_and_marked_revoked(client, agent):
    client.post(f"/api/v1/system/agents/{agent['agent_id']}/credential/revoke", json={})

    seen = client.get(f"/api/v1/system/agents/{agent['agent_id']}").json()

    assert (seen["registration_status"], seen["online_status"]) == ("revoked", "offline")


def test_the_running_and_queued_counts_follow_the_job_through_its_states(client, agent):
    path = f"/api/v1/system/agents/{agent['agent_id']}"
    agent_seed.enqueue(agent["agent_id"])
    queued = client.get(path).json()
    job = agent_seed.claim(agent["credential"])
    running = client.get(path).json()
    agent_seed.start(agent["credential"], job)
    agent_seed.report(agent["credential"], job, "DONE")
    done = client.get(path).json()

    assert [(row["queued_jobs"], row["running_jobs"]) for row in (queued, running, done)] == [(1, 0), (0, 1), (0, 0)]


@pytest.mark.parametrize("hours,enabled", [(1, True), (720, False), (24, False)])
def test_cleanup_policy_accepts_the_range_ends_and_keeps_the_hours_when_it_is_off(client, hours, enabled):
    created = agent_seed.create()

    response = client.patch(f"/api/v1/system/agents/{created['agent_id']}", json={
        "workspace_cleanup_enabled": enabled, "workspace_cleanup_retention_hours": hours})

    assert response.status_code == 200
    assert (response.json()["workspace_cleanup_enabled"], response.json()["workspace_cleanup_retention_hours"]) == (
        enabled, hours)


@pytest.mark.parametrize("fields", [
    {"max_concurrent_jobs": True},
    {"max_concurrent_jobs": 0},
    {"max_concurrent_jobs": 33},
    {"workspace_cleanup_enabled": 1},
    {"workspace_cleanup_retention_hours": 24.0},
    {"workspace_cleanup_retention_hours": 0},
    {"workspace_cleanup_retention_hours": 721},
])
def test_the_service_refuses_what_the_request_model_would_have_caught(fields):
    with pytest.raises(AgentError) as raised:
        AgentService().create({"name": "Direct", **fields})

    assert (raised.value.status, raised.value.code) == (422, "validation_failed")

