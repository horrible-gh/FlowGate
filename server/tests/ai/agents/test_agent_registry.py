"""What the registry reports about an Agent (registration, online state, capabilities, policy, load), and that a
change whose transaction MySQL/MariaDB gave up runs again."""
from contextlib import nullcontext

import pytest

from flowgate.ai.agents.registry import AgentError, AgentService
from flowgate.infra.db import conflicts
from testkit import db
from testkit.fakes import infra_db
from testkit.seed import ai_agents as agent_seed

CHANGED = (1020, "Record has changed since last read in table 'agents'")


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


def lost_once(store, statement):
    return infra_db.refuse_in_driver(store, statement, *CHANGED, times=1)


def test_a_change_an_issue_a_heartbeat_and_a_revocation_start_over_on_mysql(store, agent, heartbeat_body):
    aid, service, counts = agent["agent_id"], AgentService(), []

    with infra_db.mysql_rules(store):
        for step, statement in (
                (lambda: service.patch(aid, {"name": "Renamed", "max_concurrent_jobs": 2}), "UPDATE agents"),
                (lambda: service.issue(aid), "UPDATE agent_enrollments"),
                (lambda: service.heartbeat(agent["credential"], heartbeat_body(aid, agent_version="9.9.9")),
                 "UPDATE agent_credentials"),
                (lambda: service.revoke(aid), "UPDATE agent_enrollments")):
            refused = lost_once(store, statement)
            step()
            counts.append(len(refused))

    seen = service.get(aid)
    assert counts == [1, 1, 1, 1]
    assert (seen["name"], seen["max_concurrent_jobs"], seen["agent_version"]) == ("Renamed", 2, "9.9.9")
    assert (seen["enrollment_status"], seen["credential_status"]) == ("none", "revoked")


def test_an_enrollment_that_starts_over_uses_its_token_once(store, enroll_body):
    aid = agent_seed.create()["agent_id"]
    body, service = enroll_body(AgentService().issue(aid)["enrollment_token"]), AgentService()

    with infra_db.mysql_rules(store):
        refused = lost_once(store, "UPDATE agent_credentials")
        enrolled = service.enroll(body)
        with pytest.raises(AgentError) as second:
            service.enroll(body)

    assert len(refused) == 1 and second.value.code == "enrollment_unavailable"
    assert service.authenticate(enrolled["agent_credential"])["agent_id"] == aid
    assert store._fetch_one("SELECT COUNT(*) AS n FROM agent_credentials WHERE agent_id = ?", [aid])["n"] == 1


def test_a_deletion_starts_over_on_mysql(store, agent):
    with infra_db.mysql_rules(store):
        refused = lost_once(store, "UPDATE agents")
        AgentService().delete(agent["agent_id"])

    assert len(refused) == 1
    with pytest.raises(AgentError, match="not found"):
        AgentService().get(agent["agent_id"])


@pytest.mark.parametrize("case, attempts", [
    ("conflict", conflicts.TRANSACTION_ATTEMPTS), ("callers-transaction", 1), ("another-database", 1)])
def test_a_change_that_stays_lost_is_raised_after_its_attempts(store, agent, case, attempts):
    if case == "another-database" and db.db_kind() == "mysql":
        pytest.skip("MySQL and MariaDB start over")
    rules = nullcontext() if case == "another-database" else infra_db.mysql_rules(store)
    outer = store.transaction if case == "callers-transaction" else nullcontext

    with rules:
        refused = infra_db.refuse_in_driver(store, "UPDATE agents", *CHANGED, times=attempts)
        with pytest.raises(Exception, match="Record has changed"), outer():
            AgentService().patch(agent["agent_id"], {"name": "Never stored"})

    assert len(refused) == attempts
    assert AgentService().get(agent["agent_id"])["name"] != "Never stored"


def test_a_refusal_is_an_answer_and_is_not_asked_again(store, agent):
    with infra_db.mysql_rules(store) as sent:
        with pytest.raises(AgentError, match="unavailable"):
            AgentService().enroll({"enrollment_token": "enr_unknown", "protocol_version": 1})

    assert len(sent) == 1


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

