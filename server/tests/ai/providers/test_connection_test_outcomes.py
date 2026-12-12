"""A connection test from pending to its end: outcomes, staleness, a vanished provider and a server restart."""
import pytest

from flowgate.app import lifecycle
from testkit.seed import ai_providers as provider_seed


def test_a_test_is_pending_then_running_then_completed(client, base, provider, connection_transport, start,
                                                      running, settled):
    connection_transport.holds()
    started = start(provider)

    active = running(started["test_id"])

    assert started["lifecycle"] == "pending" and active["lifecycle"] == "running"
    assert active["started_at"] and active["finished_at"] is None and active["result"] is None
    connection_transport.release()
    done = settled(started["test_id"])
    assert (done["lifecycle"], done["result"], done["reason_code"]) == ("completed", "responded", None)
    assert done["finished_at"]


@pytest.mark.parametrize("kind, reason", [
    ("timeout", "timeout"),
    ("transport_failed", "transport_failed"),
    ("provider_launch_failed", "provider_launch_failed"),
    ("execution_failed", "execution_failed"),
    ("auth_failed", "auth_failed"),
    ("endpoint_not_found", "endpoint_not_found"),
    ("model_not_found", "model_not_found"),
    ("rate_limited", "rate_limited"),
    ("something_new", "internal_error"),
])
def test_a_failed_outcome_ends_the_test_with_its_public_reason(provider, connection_transport, start, settled,
                                                               kind, reason):
    connection_transport.fails(kind)

    done = settled(start(provider)["test_id"])

    assert (done["lifecycle"], done["result"], done["reason_code"]) == ("failed", None, reason)


def test_an_empty_answer_completes_the_test_as_no_response(provider, connection_transport, start, settled):
    connection_transport.answers("   ")

    done = settled(start(provider)["test_id"])

    assert (done["lifecycle"], done["result"], done["reason_code"]) == ("completed", "no_response", "empty_response")


def test_a_crashing_transport_ends_the_test_as_an_internal_error(provider, connection_transport, start, settled):
    connection_transport.raises(RuntimeError("boom"))

    done = settled(start(provider)["test_id"])

    assert (done["lifecycle"], done["reason_code"]) == ("failed", "internal_error")


def test_a_provider_switched_off_while_the_test_waits_fails_before_any_request(client, base, provider,
                                                                              connection_transport, start,
                                                                              running, settled):
    connection_transport.holds_before_check()
    started = start(provider)
    assert connection_transport.checked.wait(5)
    assert running(started["test_id"])["lifecycle"] == "running"

    provider_seed.update_provider(provider["id"], enabled=False)
    connection_transport.release()

    done = settled(started["test_id"])
    assert (done["lifecycle"], done["reason_code"]) == ("failed", "provider_became_unavailable")
    assert connection_transport.calls == []


def test_a_provider_removed_while_the_test_waits_fails_before_any_request(provider, second_provider,
                                                                         connection_transport, start, running,
                                                                         settled):
    connection_transport.holds_before_check()
    started = start(provider)
    assert connection_transport.checked.wait(5)

    provider_seed.remove_provider(provider["id"])
    connection_transport.release()

    done = settled(started["test_id"])
    assert (done["lifecycle"], done["reason_code"]) == ("failed", "provider_became_unavailable")


@pytest.mark.parametrize("change", [
    {"cli_command": "testkit-ai --changed"},
    {"kind": "claude"},
])
def test_a_changed_cli_setting_makes_the_earlier_result_stale(client, base, provider, connection_transport, start,
                                                              settled, change):
    started = start(provider)
    assert settled(started["test_id"])["is_stale"] is False

    provider_seed.update_provider(provider["id"], **change)

    assert client.get(f"{base}/{started['test_id']}").json()["is_stale"] is True


@pytest.mark.parametrize("change", [{"api_model": "model-b"}, {"api_base_url": "https://other.example.test/v1"},
                                    {"api_key": "sk-test-key-0002"}])
def test_a_changed_api_setting_or_key_makes_the_earlier_result_stale(client, base, api_provider,
                                                                     connection_transport, start, settled, change):
    started = start(api_provider)
    assert settled(started["test_id"])["is_stale"] is False

    provider_seed.update_provider(api_provider["id"], **change)

    assert client.get(f"{base}/{started['test_id']}").json()["is_stale"] is True


def test_a_rename_keeps_the_earlier_result_current(client, base, provider, connection_transport, start, settled):
    started = start(provider)
    settled(started["test_id"])

    provider_seed.update_provider(provider["id"], name="Renamed CLI")

    body = client.get(f"{base}/{started['test_id']}").json()
    assert body["is_stale"] is False and body["provider_name"] == "Probe CLI"


def test_a_new_test_after_a_settings_change_becomes_the_current_one(client, base, provider, connection_transport,
                                                                    start, settled):
    first = start(provider)
    settled(first["test_id"])
    provider_seed.update_provider(provider["id"], cli_command="testkit-ai --changed")

    second = start(provider)
    settled(second["test_id"])

    body = client.get(f"{base}/current", params={"provider_id": provider["id"]}).json()
    assert body["current"]["test_id"] == second["test_id"] and body["current"]["is_stale"] is False
    assert connection_transport.calls[1]["command"].endswith("--changed")


def test_a_server_restart_fails_the_tests_no_worker_owns_and_frees_their_providers(client, base, project, provider,
                                                                                  second_provider,
                                                                                  connection_transport):
    pending = provider_seed.connection_test_row(project, provider, lifecycle="pending")
    active = provider_seed.connection_test_row(project, second_provider, lifecycle="running")

    lifecycle.recover_ai_evaluations()

    for row in (pending, active):
        body = client.get(f"{base}/{row['evaluation_id']}").json()
        assert (body["lifecycle"], body["result"], body["reason_code"]) == ("failed", None, "internal_error")
        assert body["finished_at"] and body["diagnostic_summary"] == "Evaluation interrupted by server restart."
    assert client.post(base, json={"provider_id": provider["id"]}).status_code == 202
    assert client.post(base, json={"provider_id": second_provider["id"]}).status_code == 202


def test_a_server_restart_leaves_the_ended_tests_as_they_were(client, base, project, provider):
    row = provider_seed.connection_test_row(project, provider, lifecycle="completed", verdict="suitable")

    lifecycle.recover_ai_evaluations()

    body = client.get(f"{base}/{row['evaluation_id']}").json()
    assert (body["lifecycle"], body["result"], body["reason_code"]) == ("completed", "responded", None)
