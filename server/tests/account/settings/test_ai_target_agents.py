"""Target Agent of a remote connection: a registered Agent is saved, replaced and read back; other people's are not disclosed."""
import itertools

import pytest

from testkit import seed

_numbers = itertools.count(1)
SCOPES = {
    "own": ("/api/v1/me/ai-providers", "/api/v1/me/agents"),
    "system": ("/api/v1/system/ai-settings", "/api/v1/system/agents"),
}
ENROLMENT = {"protocol_version": 1, "agent_version": "1.4.2", "os": "linux", "architecture": "amd64"}


@pytest.fixture(autouse=True)
def agent_pepper(set_env):
    """Agent secrets are keyed with a server pepper; a test host has none configured."""
    set_env("FLOWGATE_AGENT_PEPPER", "pepper-for-the-target-agent-tests")


def remote_cli(name="Remote", **extra):
    return {"name": name, "exec_type": "cli", "kind": "custom", "enabled": True, "cli_command": "test-cli",
            "exec_location": "remote", **extra}


def register(owner, agents_path, anon_client, *, enrolled=True) -> str:
    """An Agent of ``owner`` (created through its route) that has enrolled, unless ``enrolled`` is false."""
    created = owner.post(agents_path, json={"name": f"agent-{next(_numbers)}"})
    assert created.status_code == 201, created.text
    agent_id = created.json()["agent_id"]
    if enrolled:
        issued = owner.post(f"{agents_path}/{agent_id}/enrollments", json={})
        assert issued.status_code == 201, issued.text
        done = anon_client.post("/api/v1/agent/enrollments", json={"enrollment_token": issued.json()["enrollment_token"], **ENROLMENT})
        assert done.status_code == 201, done.text
    return agent_id


def reasons(response):
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "validation_failed"
    return {(error.get("index"), error["field"], error["reason"]) for error in detail["errors"]}


@pytest.mark.parametrize("scope", sorted(SCOPES))
def test_a_registered_agent_is_saved_as_the_target_replaced_and_read_back(client, anon_client, scope):
    listing, agents = SCOPES[scope]
    first, second = register(client, agents, anon_client), register(client, agents, anon_client)

    saved = client.put(listing, json={"providers": [remote_cli(target_agent_id=first)]})
    row = client.get(listing).json()["providers"][0]
    replaced = client.put(listing, json={"providers": [{**row, "target_agent_id": second}]})

    assert saved.status_code == 200 and saved.json()["providers"][0]["target_agent_id"] == first
    assert row["target_agent_id"] == first and row["exec_location"] == "remote"
    assert replaced.status_code == 200
    assert client.get(listing).json()["providers"][0]["target_agent_id"] == second


@pytest.mark.parametrize("scope", sorted(SCOPES))
def test_an_agent_that_never_enrolled_is_refused_as_a_new_target_and_nothing_is_saved(client, anon_client, scope):
    listing, agents = SCOPES[scope]
    waiting = register(client, agents, anon_client, enrolled=False)
    client.put(listing, json={"providers": [{**remote_cli("Local"), "exec_location": "local"}]})
    before = client.get(listing).json()["providers"]

    response = client.put(listing, json={"providers": [remote_cli(target_agent_id=waiting)]})

    assert reasons(response) == {(0, "target_agent_id", "target_agent_unavailable")}
    assert client.get(listing).json()["providers"] == before


def test_somebody_elses_agent_a_system_agent_and_a_missing_one_share_one_error(client, user_client, api_client, anon_client):
    stranger = api_client(seed.users.create_user())
    foreign = register(stranger, SCOPES["own"][1], anon_client)
    shared = register(client, SCOPES["system"][1], anon_client)

    answers = [user_client.put(SCOPES["own"][0], json={"providers": [remote_cli(target_agent_id=agent_id)]})
               for agent_id in ("agt_missing", foreign, shared)]

    assert all(reasons(answer) == {(0, "target_agent_id", "invalid_target_agent")} for answer in answers)
    assert user_client.get(SCOPES["own"][0]).json()["providers"] == []


def test_a_shared_connection_cannot_use_a_personal_agent(client, anon_client):
    personal = register(client, SCOPES["own"][1], anon_client)

    response = client.put(SCOPES["system"][0], json={"providers": [remote_cli(target_agent_id=personal)]})

    assert reasons(response) == {(0, "target_agent_id", "invalid_target_agent")}
    assert client.get(SCOPES["system"][0]).json()["providers"] == []
