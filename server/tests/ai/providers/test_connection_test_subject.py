"""Connection test subject: its fingerprint and key, what a running test keeps frozen, and diagnostics redaction."""
import base64
from dataclasses import FrozenInstanceError

import pytest

from flowgate.ai.evaluation import fingerprint
from flowgate.ai.evaluation.repository import ai_evaluations
from flowgate.ai.invoke.engine import runtime as rt
from flowgate.ai.providers import connection_test
from testkit.seed import ai_providers as provider_seed


def hmac_key(letter):
    return base64.b64encode(letter.encode() * 32).decode()


def subject(**fields):
    values = dict(project_id="p", provider_id="a", scope="system", name="A", exec_type="api", kind="openai",
                  cli_command=None, api_base_url="https://example.test/v1", api_model="m", credential="secret",
                  fingerprint="a" * 64, version=1)
    return connection_test.ConnectionSubject(**{**values, **fields})


def test_a_fingerprint_is_stable_follows_the_credential_and_ignores_the_name(store, storage_root, monkeypatch):
    monkeypatch.setenv(fingerprint.KEY_ENV, hmac_key("A"))
    provider = {"exec_type": "api", "kind": "openai", "api_base_url": "https://example.test/v1", "api_model": "m"}
    given = dict(project_id="p", provider_id="a", scope="system", provider=provider, credential="secret")

    first = fingerprint.subject_fingerprint(**given)

    assert len(first) == 64 and fingerprint.subject_fingerprint(**given) == first
    assert fingerprint.subject_fingerprint(**{**given, "credential": "changed"}) != first
    assert fingerprint.subject_fingerprint(**{**given, "provider": {**provider, "name": "renamed"}}) == first
    assert fingerprint.subject_fingerprint(**{**given, "provider": {**provider, "api_model": "other"}}) != first


def test_a_key_that_changed_after_the_first_fingerprint_is_refused(store, storage_root, monkeypatch):
    provider = {"exec_type": "cli", "kind": "custom", "cli_command": "tool -p -"}
    given = dict(project_id="p", provider_id="a", scope="system", provider=provider, credential=None)
    monkeypatch.setenv(fingerprint.KEY_ENV, hmac_key("A"))
    fingerprint.subject_fingerprint(**given)

    monkeypatch.setenv(fingerprint.KEY_ENV, hmac_key("B"))

    with pytest.raises(fingerprint.FingerprintKeyError):
        fingerprint.subject_fingerprint(**given)


def test_a_rotated_key_does_not_block_a_new_test_but_makes_the_earlier_result_stale(
        client, base, provider, connection_transport, start, settled, monkeypatch):
    monkeypatch.setenv(fingerprint.KEY_ENV, hmac_key("A"))
    first = start(provider)
    assert settled(first["test_id"])["is_stale"] is False

    monkeypatch.setenv(fingerprint.KEY_ENV, hmac_key("B"))

    assert client.get(f"{base}/{first['test_id']}").json()["is_stale"] is True
    later = settled(start(provider)["test_id"])
    assert (later["lifecycle"], later["result"], later["is_stale"]) == ("completed", "responded", False)


def test_a_subject_cannot_be_changed_once_it_is_frozen():
    frozen = subject()

    with pytest.raises(FrozenInstanceError):
        frozen.api_model = "changed"

    assert frozen.api_model == "m"


def test_a_diagnostic_is_stored_without_secrets_and_cut_to_two_thousand_characters(client, base, project, provider):
    text = "Authorization: Bearer abcsecret api_key = xyz123 " + "x" * 3000
    row = provider_seed.connection_test_row(project, provider, lifecycle="failed", reason_code="internal_error",
                                            diagnostic_summary=text)

    stored = client.get(f"{base}/{row['evaluation_id']}").json()["diagnostic_summary"]

    assert len(stored) <= 2000 and "[redacted]" in stored
    assert "abcsecret" not in stored and "xyz123" not in stored
    assert ai_evaluations.redact(text, 2000) == stored


def test_a_setting_changed_while_the_test_waits_does_not_change_what_it_sends(
        client, base, api_provider, connection_transport, start, settled):
    connection_transport.holds_before_check()
    started = start(api_provider)
    assert connection_transport.checked.wait(5)

    provider_seed.update_provider(api_provider["id"], api_model="model-b", api_key="sk-test-key-0002",
                                  api_base_url="https://new.example.test/v1")
    connection_transport.release()

    done = settled(started["test_id"])
    call = connection_transport.calls[0]
    assert (done["lifecycle"], done["result"], done["is_stale"]) == ("completed", "responded", True)
    assert (call["model"], call["credential"], call["base_url"]) == (
        "model-a", "sk-test-key-0001", "https://api.example.test/v1")


def test_a_test_may_start_on_changed_settings_while_an_older_one_still_runs(
        client, base, provider, connection_transport, start, running, settled):
    connection_transport.holds()
    first = start(provider)
    running(first["test_id"])

    provider_seed.update_provider(provider["id"], cli_command="testkit-ai --changed")
    second = start(provider)

    assert second["test_id"] != first["test_id"]
    items = client.get(base, params={"provider_id": provider["id"]}).json()["items"]
    assert [item["test_id"] for item in items] == [second["test_id"], first["test_id"]]
    assert items[1]["is_stale"] is True
    current = client.get(f"{base}/current", params={"provider_id": provider["id"]}).json()
    assert current["current"]["test_id"] == second["test_id"]
    connection_transport.release()
    assert settled(first["test_id"])["lifecycle"] == "completed"
    assert settled(second["test_id"])["lifecycle"] == "completed"


def test_a_connection_of_an_unknown_kind_is_a_launch_failure_without_any_transport(connection_transport):
    outcome = connection_test.execute_prompt(subject(exec_type="other"), connection_test.BASELINE, rt.ProbeHandle(),
                                             connection_test.TIMEOUT_SEC)

    assert outcome.kind == rt.PROBE_LAUNCH_FAILED and connection_transport.calls == []


def test_the_two_kinds_of_connection_reach_their_own_transport_with_the_frozen_values(connection_transport):
    handle = rt.ProbeHandle()
    api = subject(kind="claude", api_base_url="https://api.example/v1")
    cli = subject(exec_type="cli", kind="custom", cli_command="tool -p -", api_base_url=None, api_model=None)

    answered = [connection_test.execute_prompt(chosen, connection_test.BASELINE, handle, connection_test.TIMEOUT_SEC)
                for chosen in (api, cli)]

    assert [outcome.text for outcome in answered] == ["pong", "pong"]
    api_call, cli_call = connection_transport.calls
    assert (api_call["transport"], api_call["kind"], api_call["base_url"], api_call["model"],
            api_call["credential"]) == ("api", "claude", "https://api.example/v1", "m", "secret")
    assert (cli_call["transport"], cli_call["project_id"], cli_call["command"]) == ("cli", "p", "tool -p -")
    assert api_call["handle"] is handle and cli_call["handle"] is handle
