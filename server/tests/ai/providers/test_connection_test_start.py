"""POST /projects/{id}/ai-connection-tests: admission of a connection test and its refusals."""
import pytest

from flowgate.ai.providers import connection_test
from testkit.seed import ai_providers as provider_seed

PROJECT = "/api/v1/projects/{}/ai-connection-tests"


def test_start_accepts_a_cli_test_and_sends_the_baseline_prompt(client, base, project, provider,
                                                                connection_transport, settled):
    response = client.post(f"/api/v1/projects/{project['project_id']}/ai-connection-tests",
                           json={"provider_id": provider["id"]})

    assert response.status_code == 202
    started = response.json()
    assert started["test_id"].startswith("aiev_") and started["project_id"] == project["project_id"]
    assert (started["provider_id"], started["provider_name"]) == (provider["id"], "Probe CLI")
    assert (started["lifecycle"], started["result"], started["reason_code"]) == ("pending", None, None)
    assert started["is_stale"] is False and started["started_at"] is None and started["finished_at"] is None
    done = settled(started["test_id"])
    assert (done["lifecycle"], done["result"], done["reason_code"]) == ("completed", "responded", None)
    call = connection_transport.calls[0]
    assert call["transport"] == "cli" and call["kind"] == "custom" and "testkit-ai" in call["command"]
    assert call["prompt"] == connection_test.BASELINE and call["project_id"] == project["project_id"]


def test_start_of_an_api_test_sends_the_stored_key_model_and_address(client, base, api_provider,
                                                                     connection_transport, settled):
    response = client.post(base, json={"provider_id": api_provider["id"]})

    assert response.status_code == 202
    settled(response.json()["test_id"])
    call = connection_transport.calls[0]
    assert call["transport"] == "api" and call["kind"] == "openai" and call["model"] == "model-a"
    assert call["base_url"] == "https://api.example.test/v1" and call["credential"] == "sk-test-key-0001"
    assert call["prompt"] == connection_test.BASELINE and call["timeout"] == connection_test.TIMEOUT_SEC


def test_start_without_a_session_is_refused(api_client, base, provider, connection_transport):
    response = api_client().post(base, json={"provider_id": provider["id"]})

    assert response.status_code == 401
    assert connection_transport.calls == []


@pytest.mark.parametrize("member", ["viewer", "outsider"])
def test_start_by_a_user_without_edit_permission_is_refused(api_client, base, provider, connection_transport,
                                                            request, member):
    response = api_client(request.getfixturevalue(member)).post(base, json={"provider_id": provider["id"]})

    assert response.status_code == 403 and response.json() == {"detail": "Forbidden"}
    assert connection_transport.calls == []


@pytest.mark.parametrize("body", [{}, {"provider_id": None}, {"provider_id": 7}, {"provider": "x"}])
def test_start_with_an_invalid_body_is_refused(client, base, connection_transport, body):
    response = client.post(base, json=body)

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "provider_id"]
    assert connection_transport.calls == []


def test_start_in_an_unknown_project_is_not_found(client, provider):
    response = client.post(PROJECT.format("noproject"), json={"provider_id": provider["id"]})

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_start_of_an_unknown_provider_is_not_found(client, base, provider):
    response = client.post(base, json={"provider_id": "aip_nosuch"})

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "provider_not_found", "message": "Provider not found."}}


def test_start_of_a_disabled_provider_is_refused(client, base, provider, connection_transport):
    provider_seed.update_provider(provider["id"], enabled=False)

    response = client.post(base, json={"provider_id": provider["id"]})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "provider_disabled"
    assert connection_transport.calls == []


def test_start_of_a_removed_provider_is_not_found(client, base, provider, second_provider):
    provider_seed.remove_provider(provider["id"])

    response = client.post(base, json={"provider_id": provider["id"]})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "provider_not_found"


def test_start_of_an_api_provider_without_a_key_is_refused(client, base, connection_transport):
    keyless = provider_seed.register_api_provider(name="Keyless API", api_key=None)

    response = client.post(base, json={"provider_id": keyless["id"]})

    assert response.status_code == 409
    assert response.json()["error"] == {"code": "provider_unavailable", "message": "Provider unavailable."}
    assert connection_transport.calls == []


def test_start_of_a_remote_cli_provider_is_refused(client, base, remote_provider, connection_transport):
    response = client.post(base, json={"provider_id": remote_provider["id"]})

    assert response.status_code == 409
    assert response.json()["error"] == {"code": "remote_cli_unsupported", "message": "Remote cli unsupported."}
    assert connection_transport.calls == []


def test_start_while_the_same_provider_is_being_tested_names_the_running_test(client, base, provider,
                                                                              connection_transport, start,
                                                                              settled):
    connection_transport.holds()
    first = start(provider)

    second = client.post(base, json={"provider_id": provider["id"]})

    assert second.status_code == 409
    error = second.json()["error"]
    assert error["code"] == "connection_test_already_running" and error["test_id"] == first["test_id"]
    connection_transport.release()
    assert settled(first["test_id"])["lifecycle"] == "completed"
    assert len(connection_transport.calls) == 1


def test_start_after_the_earlier_test_ended_is_accepted_again(client, base, provider, connection_transport,
                                                              start, settled):
    first = start(provider)
    settled(first["test_id"])

    second = client.post(base, json={"provider_id": provider["id"]})

    assert second.status_code == 202 and second.json()["test_id"] != first["test_id"]
    assert settled(second.json()["test_id"])["lifecycle"] == "completed"


def test_start_of_two_providers_runs_both_tests_at_once(client, base, provider, second_provider,
                                                        connection_transport, start, settled):
    connection_transport.holds()
    first = start(provider)

    second = client.post(base, json={"provider_id": second_provider["id"]})

    assert second.status_code == 202 and second.json()["test_id"] != first["test_id"]
    connection_transport.release()
    assert settled(first["test_id"])["provider_id"] == provider["id"]
    assert settled(second.json()["test_id"])["provider_id"] == second_provider["id"]


def test_start_whose_worker_cannot_run_answers_500_fails_the_test_and_allows_a_new_start(
        client, base, provider, connection_transport, worker_start, settled):
    worker_start.failing = True

    refused = client.post(base, json={"provider_id": provider["id"]})

    assert refused.status_code == 500
    assert refused.json() == {"error": {"code": "internal_error", "message": "Internal error."}}
    [row] = client.get(base, params={"provider_id": provider["id"]}).json()["items"]
    assert (row["lifecycle"], row["result"], row["reason_code"]) == ("failed", None, "internal_error")
    assert row["finished_at"] is not None and worker_start.refused == 1 and connection_transport.calls == []
    worker_start.failing = False
    again = client.post(base, json={"provider_id": provider["id"]})
    assert again.status_code == 202 and again.json()["test_id"] != row["test_id"]
    assert settled(again.json()["test_id"])["lifecycle"] == "completed"
