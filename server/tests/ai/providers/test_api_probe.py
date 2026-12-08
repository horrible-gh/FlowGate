"""Execution check of a saved API connection: one baseline prompt with its stored key, over the scripted transport.

System connections are tried through POST /system/ai-settings/test-provider (``provider_id`` in the form), a
user's own through POST /me/ai-providers/{id}/test-provider. Nothing is stored and neither the key nor the
answer comes back.
"""
import json

import pytest

from flowgate.ai.invoke.engine.providers import api as provider_api
from flowgate.ai.providers import connection_test, endpoint_guard, provider_probe
from testkit.seed import ai_providers as provider_seed

PROBE = "/api/v1/system/ai-settings/test-provider"
MINE = "/api/v1/me/ai-providers"
SYSTEM_KEY = "sk-test-key-0001"
MY_KEY = "sk-mine-0001"
HOST = "api.example.test"
PUBLIC = "93.184.216.34"


def probe_saved(client, provider, kind="openai"):
    response = client.post(PROBE, json={"exec_type": "api", "kind": kind, "provider_id": provider["id"]})
    assert response.status_code == 200, response.json()
    return response.json()


def test_saved_api_row_answers_ok_with_its_key_model_and_address(client, api_provider, connection_transport):
    connection_transport.answers("Yes, I can answer.")

    body = probe_saved(client, api_provider)

    assert (body["status"], body["launched"], body["timed_out"]) == ("ok", True, False)
    assert (body["message"], body["kind"], body["exec_type"], body["exec_location"]) == (
        "The API answered.", "openai", "api", "local")
    assert (body["permission_skip"], body["exit_code"]) == (False, None) and isinstance(body["duration_ms"], int)
    call = connection_transport.calls[0]
    assert (call["transport"], call["kind"], call["model"], call["credential"]) == ("api", "openai", "model-a",
                                                                                    SYSTEM_KEY)
    assert call["base_url"] == "https://api.example.test/v1" and call["prompt"] == connection_test.BASELINE
    assert (call["timeout"], call["max_tokens"], call["post"]) == (provider_probe.API_PROBE_TIMEOUT_SEC, 100, None)
    assert SYSTEM_KEY not in json.dumps(body) and "Yes, I can answer" not in json.dumps(body)


def test_claude_row_is_tried_as_a_claude_connection(client, connection_transport):
    row = provider_seed.register_api_provider(name="Claude row", kind="claude")

    body = probe_saved(client, row, kind="claude")

    assert body["status"] == "ok" and body["kind"] == "claude"
    assert connection_transport.calls[0]["kind"] == "claude"


def test_trailing_slash_of_the_saved_address_is_dropped(client, connection_transport):
    row = provider_seed.register_api_provider(name="Slash row", api_base_url="https://api.example.test/v1/")

    probe_saved(client, row)

    assert connection_transport.calls[0]["base_url"] == "https://api.example.test/v1"


def test_probe_reads_the_current_saved_settings(client, api_provider, connection_transport):
    provider_seed.update_provider(api_provider["id"], api_model="model-b")

    probe_saved(client, api_provider)

    assert connection_transport.calls[0]["model"] == "model-b" and connection_transport.calls[0]["credential"] == SYSTEM_KEY


@pytest.mark.parametrize("outcome, reason", [
    ("auth_failed", "auth_failed"),
    ("endpoint_not_found", "endpoint_not_found"),
    ("model_not_found", "model_not_found"),
    ("rate_limited", "rate_limited"),
    ("transport_failed", "transport_failed"),
    ("timeout", "timeout"),
    ("provider_launch_failed", "provider_launch_failed"),
    ("execution_failed", "execution_failed"),
    ("cancelled", "transport_failed"),
])
def test_failed_call_names_its_cause(client, api_provider, connection_transport, outcome, reason):
    connection_transport.fails(outcome)

    body = probe_saved(client, api_provider)

    assert (body["status"], body["reason"], body["launched"]) == ("api_failed", reason, False)
    assert body["timed_out"] is (outcome == "timeout") and reason in body["message"]
    assert SYSTEM_KEY not in json.dumps(body)


@pytest.mark.parametrize("text", ["", "  \n"])
def test_answer_without_text_is_an_empty_response(client, api_provider, connection_transport, text):
    connection_transport.answers(text)

    body = probe_saved(client, api_provider)

    assert (body["status"], body["reason"], body["launched"]) == ("api_failed", "empty_response", False)


@pytest.mark.parametrize("reason", ["output_limit_reached", "reasoning_only"])
def test_answer_without_text_names_the_cause_the_wire_found(client, api_provider, connection_transport, reason):
    connection_transport.answers_without_text(reason, "finish_reason=length")

    body = probe_saved(client, api_provider)

    assert (body["status"], body["reason"], body["launched"]) == ("api_failed", reason, False)


def test_crashing_transport_is_reported_not_raised(client, api_provider, connection_transport):
    connection_transport.raises(RuntimeError("socket gone"))

    body = probe_saved(client, api_provider)

    assert (body["status"], body["reason"]) == ("api_failed", "transport_failed")
    assert "socket gone" not in json.dumps(body)


@pytest.mark.parametrize("case, reason", [
    ("unknown", "provider_not_found"),
    ("disabled", "provider_disabled"),
    ("keyless", "provider_unavailable"),
    ("provider", "not_api"),
    ("remote_provider", "remote_cli_unsupported"),
])
def test_connection_that_cannot_be_tried_is_skipped_and_nothing_is_called(client, connection_transport, request,
                                                                          case, reason):
    targets = {"unknown": lambda: "aip_nosuch",
               "disabled": lambda: provider_seed.register_api_provider(name="Off API", enabled=False)["id"],
               "keyless": lambda: provider_seed.register_api_provider(name="Keyless API", api_key=None)["id"]}
    target = targets[case]() if case in targets else request.getfixturevalue(case)["id"]

    response = client.post(PROBE, json={"exec_type": "api", "kind": "openai", "provider_id": target})

    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["reason"]) == ("skipped", reason)
    assert body["message"] and (body["launched"], body["permission_skip"]) == (False, False)
    assert connection_transport.calls == []


def save_mine(caller, **fields):
    row = {"name": "My API", "exec_type": "api", "kind": "openai", "enabled": True, "api_base_url": f"https://{HOST}/v1",
           "api_model": "mine-1", "api_key": MY_KEY, **fields}
    response = caller.put(MINE, json={"providers": [row]})
    assert response.status_code == 200, response.json()
    return response.json()["providers"][0]


def probe_mine(caller, provider_id):
    response = caller.post(f"{MINE}/{provider_id}/test-provider")
    assert response.status_code == 200, response.json()
    return response.json()


def test_own_api_connection_is_called_with_its_key_over_the_public_only_wire(client, endpoint_lookup,
                                                                              connection_transport):
    endpoint_lookup.resolves(HOST, PUBLIC)
    mine = save_mine(client)

    body = probe_mine(client, mine["id"])

    assert (body["status"], body["message"], body["kind"], body["exec_location"]) == (
        "ok", "The API answered.", "openai", "local")
    call = connection_transport.calls[0]
    assert (call["kind"], call["model"], call["credential"], call["base_url"]) == (
        "openai", "mine-1", MY_KEY, f"https://{HOST}/v1")
    assert (call["prompt"], call["timeout"], call["max_tokens"]) == (connection_test.BASELINE,
                                                                       provider_probe.API_PROBE_TIMEOUT_SEC, 100)
    assert call["post"] is provider_api.public_http_post
    assert MY_KEY not in json.dumps(body)


@pytest.mark.parametrize("outcome", ["auth_failed", "rate_limited", "model_not_found"])
def test_own_api_connection_failure_names_its_cause(client, endpoint_lookup, connection_transport, outcome):
    endpoint_lookup.resolves(HOST, PUBLIC)
    mine = save_mine(client)
    connection_transport.fails(outcome)

    body = probe_mine(client, mine["id"])

    assert (body["status"], body["reason"]) == ("api_failed", outcome)


def test_own_api_connection_that_now_resolves_to_a_private_address_is_not_called(client, endpoint_lookup):
    endpoint_lookup.resolves(HOST, PUBLIC)
    mine = save_mine(client)
    endpoint_lookup.resolves(HOST, "10.0.0.5")

    body = probe_mine(client, mine["id"])

    assert (body["status"], body["reason"]) == ("api_failed", endpoint_guard.CODE_BLOCKED)
    assert "not a public internet address" in body["message"] and HOST in endpoint_lookup.lookups


@pytest.mark.parametrize("case, reason", [
    ("foreign", "provider_unavailable"),
    ("system", "provider_unavailable"),
    ("unknown", "provider_unavailable"),
    ("disabled", "provider_unavailable"),
    ("keyless", "api_key_not_set"),
])
def test_own_connection_that_cannot_be_tried_is_skipped_and_nothing_is_called(
        client, api_client, outsider, endpoint_lookup, connection_transport, request, case, reason):
    endpoint_lookup.resolves(HOST, PUBLIC)
    caller, target = client, "aip_nosuch"
    if case == "foreign":
        caller, target = api_client(outsider), save_mine(client)["id"]
    elif case == "system":
        target = request.getfixturevalue("api_provider")["id"]
    elif case in ("disabled", "keyless"):
        fields = {"enabled": False} if case == "disabled" else {"api_key": None}
        target = save_mine(client, **fields)["id"]

    body = probe_mine(caller, target)

    assert (body["status"], body["reason"]) == ("skipped", reason)
    assert body["message"] and body["launched"] is False
    assert connection_transport.calls == []


def test_own_probe_without_a_session_is_refused(api_client, connection_transport):
    response = api_client().post(f"{MINE}/aip_any/test-provider")

    assert response.status_code == 401
    assert connection_transport.calls == []
