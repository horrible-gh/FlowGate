"""Remote API connections in the AI settings: which Agent may serve one and which personal ones can run."""
import uuid

import pytest

from flowgate.account.settings.ai import service as ai_settings_service
from flowgate.ai.agents.registry import AgentService
from testkit.seed import ai_providers as provider_seed


@pytest.fixture(autouse=True)
def agent_pepper(monkeypatch, store):
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER", "test-only-pepper")


def add_agent(*, ai_api=True, register=True):
    """The id of a created Agent; registered and online (it just sent a heartbeat) unless ``register`` is False."""
    service = AgentService()
    agent_id = service.create({"name": "Agent " + uuid.uuid4().hex[:8]})["agent_id"]
    if register:
        token = service.issue(agent_id)["enrollment_token"]
        credential = service.enroll({"enrollment_token": token, "protocol_version": 1})["agent_credential"]
        service.heartbeat(credential, {
            "agent_id": agent_id, "protocol_version": 1, "agent_version": "test", "os": "linux",
            "architecture": "x86_64", "reported_capabilities": {"ai_cli": True, "ai_api": ai_api, "storage": False}})
    return agent_id


def refusal(provider_id, **fields):
    """The reasons of the validation error a save with ``fields`` ends in."""
    with pytest.raises(ai_settings_service.AiSettingsValidationError) as raised:
        provider_seed.update_provider(provider_id, **fields)
    return [error["reason"] for error in raised.value.errors]


@pytest.mark.parametrize("label, reason", [
    ("none", "required_for_remote_api"),
    ("missing", "invalid_target_agent"),
    ("unregistered", "target_agent_unavailable"),
    ("no_api", "target_agent_no_api"),
])
def test_save_of_a_remote_api_connection_refuses_an_agent_that_cannot_serve_it(api_provider, label, reason):
    targets = {"none": lambda: None, "missing": lambda: "agt_missing",
               "unregistered": lambda: add_agent(register=False), "no_api": lambda: add_agent(ai_api=False)}

    assert refusal(api_provider["id"], exec_location="remote", target_agent_id=targets[label]()) == [reason]


def test_save_of_a_remote_api_connection_keeps_an_agent_that_reports_ai_api(api_provider):
    agent_id = add_agent()

    saved = provider_seed.update_provider(api_provider["id"], exec_location="remote", target_agent_id=agent_id)

    assert (saved["exec_location"], saved["target_agent_id"]) == ("remote", agent_id)


def test_save_keeps_an_unchanged_assignment_after_its_agent_stopped_reporting_ai_api(api_provider):
    agent_id = add_agent()
    provider_seed.update_provider(api_provider["id"], exec_location="remote", target_agent_id=agent_id)
    AgentService().patch(agent_id, {"enabled": False})

    saved = provider_seed.update_provider(api_provider["id"], api_model="model-b")

    assert (saved["api_model"], saved["target_agent_id"]) == ("model-b", agent_id)


def test_save_of_a_remote_cli_connection_does_not_ask_for_ai_api(provider):
    agent_id = add_agent(ai_api=False)

    assert refusal(provider["id"], exec_location="remote") == ["required_for_remote_cli"]
    saved = provider_seed.update_provider(provider["id"], exec_location="remote", target_agent_id=agent_id)

    assert (saved["exec_location"], saved["target_agent_id"]) == ("remote", agent_id)


@pytest.mark.parametrize("fields, runnable", [
    ({"exec_type": "api", "exec_location": "remote", "target_agent_id": "agt_mine"}, True),
    ({"exec_type": "api", "exec_location": "remote", "target_agent_id": None}, False),
    ({"exec_type": "cli", "exec_location": "remote", "target_agent_id": "agt_mine"}, True),
    ({"exec_type": "cli", "exec_location": "remote", "target_agent_id": None}, False),
    ({"exec_type": "api", "exec_location": "local"}, True),
    ({"exec_type": "cli", "exec_location": "local"}, False),
    ({"exec_type": "api", "exec_location": "remote", "target_agent_id": "agt_mine", "enabled": 0}, False),
    ({"exec_type": "api", "exec_location": "remote", "target_agent_id": "agt_mine", "owner_scope": "system"}, False),
])
def test_personal_connection_is_runnable_only_with_a_place_to_run(fields, runnable):
    row = {"owner_scope": "user", "enabled": 1, **fields}

    assert ai_settings_service.is_personal_runnable(row) is runnable
