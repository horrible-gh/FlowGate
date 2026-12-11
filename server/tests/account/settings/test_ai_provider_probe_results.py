"""POST .../test-provider when a connection is really tried: the system CLI process and the saved API connections.

The process and the HTTP wire are stand-ins (``probe_process``, ``api_wire``); the answers that the server builds from
what they report are checked: success, the failure causes and that nothing leaks or is saved.
"""
import urllib.error

import pytest

from flowgate.ai.providers import endpoint_guard
from testkit.fakes.account_settings import chat_answer, http_error

SECRET = "sk-secret-1234"
SYSTEM_URL = "https://api.example.test/v1"
OWN_URL = "https://8.8.8.8/v1"
# What one API call ends in -> (status of the answer, reason). ``None`` for the reason: the call succeeded.
API_OUTCOMES = [
    pytest.param(lambda: chat_answer(), "ok", None, id="answered"),
    pytest.param(lambda: chat_answer(""), "api_failed", "empty_response", id="empty-answer"),
    pytest.param(lambda: http_error(401), "api_failed", "auth_failed", id="key-refused"),
    pytest.param(lambda: http_error(403), "api_failed", "auth_failed", id="key-forbidden"),
    pytest.param(lambda: http_error(429), "api_failed", "rate_limited", id="rate-limited"),
    pytest.param(lambda: http_error(404, '{"error": {"message": "model not found"}}'), "api_failed", "model_not_found", id="model-unknown"),
    pytest.param(lambda: http_error(404, "not here"), "api_failed", "endpoint_not_found", id="address-unknown"),
    pytest.param(lambda: http_error(500), "api_failed", "transport_failed", id="server-error"),
    pytest.param(lambda: TimeoutError(), "api_failed", "timeout", id="no-answer-in-time"),
    pytest.param(lambda: urllib.error.URLError("connection refused"), "api_failed", "transport_failed", id="connection-refused"),
    pytest.param(lambda: ValueError("not json"), "api_failed", "endpoint_not_found", id="answer-is-not-json"),
    pytest.param(lambda: urllib.error.URLError(endpoint_guard.BlockedAddressError()), "api_failed", "api_base_url_blocked",
                 id="address-is-not-public"),
]


def cli_form(**extra):
    return {"exec_type": "cli", "kind": "custom", "cli_command": "echo hi", **extra}


def saved_connection(scope, client, user_client):
    """``(caller, test path)`` of a saved API connection that has a key: a system one or the caller's own."""
    if scope == "system":
        row = {"name": "Shared", "exec_type": "api", "kind": "openai", "api_model": "gpt-x", "api_base_url": SYSTEM_URL, "api_key": SECRET}
        saved = client.put("/api/v1/system/ai-settings", json={"providers": [row]}).json()["providers"][0]
        return client, "/api/v1/system/ai-settings/test-provider", {"exec_type": "api", "provider_id": saved["id"]}
    row = {"name": "Mine", "exec_type": "api", "kind": "custom", "api_model": "m", "api_base_url": OWN_URL, "api_key": SECRET}
    saved = user_client.put("/api/v1/me/ai-providers", json={"providers": [row]}).json()["providers"][0]
    return user_client, f"/api/v1/me/ai-providers/{saved['id']}/test-provider", None


def run_test(caller, path, body):
    return caller.post(path, json=body) if body is not None else caller.post(path)


def test_a_command_that_exits_cleanly_is_reported_as_working(client, probe_process):
    # F143-5: exit 0 counts only with a model answer; with a prompt of the form, any output is that answer.
    probe_process.finish(exit_code=0, stdout="hello")

    response = client.post("/api/v1/system/ai-settings/test-provider", json=cli_form(prompt="Say hello"))

    body = response.json()
    assert response.status_code == 200 and body["ok"] is True
    assert body["status"] == "ok" and body["launched"] is True and body["timed_out"] is False
    assert body["exit_code"] == 0 and body["stdout_tail"] == "hello" and body["stderr_tail"] == ""
    assert len(probe_process.calls) == 1 and probe_process.calls[0]["command"] == "echo hi"


def test_a_command_that_exits_cleanly_without_answering_the_probe_token_is_not_a_connection(client, probe_process):
    probe_process.finish(exit_code=0, stdout="usage: tool [options]")

    body = client.post("/api/v1/system/ai-settings/test-provider", json=cli_form()).json()

    assert body["status"] == "command_failed" and body["reason"] == "no_response" and body["launched"] is True


def test_the_command_gets_the_prompt_of_the_form_and_no_credentials(client, probe_process):
    response = client.post("/api/v1/system/ai-settings/test-provider", json=cli_form(prompt="ping"))

    assert response.status_code == 200
    call = probe_process.calls[0]
    assert "ping" in call["prompt"]
    assert call["env"]["FLOWGATE_TOKEN"] == ""


def test_a_command_that_exits_with_an_error_is_reported_with_its_error_output(client, probe_process):
    probe_process.finish(exit_code=3, stderr="unsupported sandbox")

    response = client.post("/api/v1/system/ai-settings/test-provider", json=cli_form())

    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "command_failed" and body["reason"] == "command_failed" and body["launched"] is False
    assert body["exit_code"] == 3 and body["stderr_tail"] == "unsupported sandbox"


def test_a_command_that_is_still_running_when_the_time_is_up_counts_as_launched(client, probe_process):
    probe_process.finish(timed_out=True, stdout="thinking")

    response = client.post("/api/v1/system/ai-settings/test-provider", json=cli_form())

    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "launched" and body["launched"] is True and body["timed_out"] is True
    assert body["exit_code"] is None and body["stdout_tail"] == "thinking"


@pytest.mark.parametrize("scope", ["system", "own"])
@pytest.mark.parametrize("answer,status,reason", API_OUTCOMES)
def test_a_saved_api_connection_is_reported_by_how_its_call_ended(client, user_client, api_wire, scope, answer, status, reason):
    caller, path, body = saved_connection(scope, client, user_client)
    api_wire.answer(answer())

    response = run_test(caller, path, body)

    result = response.json()
    assert response.status_code == 200 and result["ok"] is True
    assert result["status"] == status and result.get("reason") == reason
    assert result["launched"] is (status == "ok") and result["exec_type"] == "api"
    assert SECRET not in response.text


@pytest.mark.parametrize("scope,url", [("system", SYSTEM_URL), ("own", OWN_URL)])
def test_the_stored_key_is_sent_to_the_connections_own_address(client, user_client, api_wire, scope, url):
    caller, path, body = saved_connection(scope, client, user_client)

    response = run_test(caller, path, body)

    call = api_wire.calls[0]
    assert response.status_code == 200 and len(api_wire.calls) == 1
    assert call["url"] == url + "/chat/completions"
    assert call["headers"]["Authorization"] == f"Bearer {SECRET}"


@pytest.mark.parametrize("scope", ["system", "own"])
def test_trying_a_connection_never_changes_what_is_saved(client, user_client, api_wire, scope):
    caller, path, body = saved_connection(scope, client, user_client)
    listing = "/api/v1/system/ai-settings" if scope == "system" else "/api/v1/me/ai-providers"
    before = caller.get(listing).json()
    api_wire.answer(http_error(401))

    run_test(caller, path, body)

    assert caller.get(listing).json() == before
