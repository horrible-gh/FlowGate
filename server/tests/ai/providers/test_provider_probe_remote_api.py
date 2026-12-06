"""POST /system/ai-settings/test-provider of a saved remote API connection: the call runs on its Agent.

The Agent is a ``pull`` thread that answers the Job like a real one; an Agent that cannot take the call ends the
probe with the reason the screen words (``remote_agent_*``, ``ai_*_capability_missing``, ``remote_api_curl_missing``).
"""
import json

import pytest

from testkit.fakes.ai_providers import answers_http, ok_chat, refuses, rejects
from testkit.seed import ai_providers as provider_seed

PROBE = "/api/v1/system/ai-settings/test-provider"
KEY = "sk-test-key-0001"
FAILED = "The Agent could not make the API call: "


def probe(client, row):
    response = client.post(PROBE, json={"exec_type": "api", "kind": "openai", "provider_id": row["id"]})
    assert response.status_code == 200, response.json()
    return response.json()


def test_the_call_of_a_remote_api_row_runs_on_its_agent_and_the_key_travels_only_in_the_job(client, pull):
    agent = provider_seed.add_agent()
    row = provider_seed.register_remote_api(agent)
    agent_thread = pull(agent, ok_chat("hello from the agent"))

    body = probe(client, row)

    assert (body["status"], body["launched"], body["exec_location"], body["message"]) == (
        "ok", True, "remote", "The API answered through its Agent.")
    [job] = agent_thread.received
    assert KEY in job["stdin_text"] and "https://api.example.test/v1/chat/completions" in job["stdin_text"]
    assert KEY not in json.dumps(body) and "hello from the agent" not in json.dumps(body)


@pytest.mark.parametrize("behaviour, reason", [
    (rejects("workspace does not exist"), "remote_agent_rejected"),
    (refuses("FAILED", {"end_reason": "failed_before_start"}), "remote_agent_failed_before_start"),
    (answers_http(None, curl_exit=127), "remote_api_curl_missing"),
])
def test_an_agent_that_cannot_make_the_call_is_named_by_the_reason_of_its_failure(client, pull, behaviour, reason):
    agent = provider_seed.add_agent()
    row = provider_seed.register_remote_api(agent)
    pull(agent, behaviour)

    body = probe(client, row)

    assert (body["status"], body["reason"], body["launched"], body["exec_location"]) == (
        "api_failed", reason, False, "remote")
    assert body["message"].startswith(FAILED + reason)
    assert KEY not in json.dumps(body)


@pytest.mark.parametrize("agent_fields, reason", [
    ({"ai_api": False}, "ai_api_capability_missing"),
    ({"ai_cli": False}, "ai_cli_capability_missing"),
    ({"register": False}, "remote_agent_unavailable"),
    ({"workdir": None}, "remote_agent_workdir_unset"),
    ({"workdir": "/tmp/${NOT_A_VARIABLE}"}, "remote_agent_failed"),
])
def test_an_agent_that_is_not_usable_ends_the_probe_before_any_job_is_sent(client, agent_fields, reason):
    row = provider_seed.register_remote_api(provider_seed.add_agent(**agent_fields))

    body = probe(client, row)

    assert (body["status"], body["reason"], body["launched"]) == ("api_failed", reason, False)
    assert body["message"].startswith(FAILED) and KEY not in json.dumps(body)


def test_an_agent_that_stopped_reporting_is_offline_and_the_probe_sends_no_job(client, agent_silence):
    row = provider_seed.register_remote_api(provider_seed.add_agent())
    agent_silence.advance(3600)

    body = probe(client, row)

    assert (body["status"], body["reason"], body["launched"], body["exec_location"]) == (
        "api_failed", "remote_agent_offline", False, "remote")
    assert body["message"].startswith(FAILED + "remote_agent_offline") and KEY not in json.dumps(body)
