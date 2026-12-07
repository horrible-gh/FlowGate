"""POST /me/ai-providers/{id}/test-provider of a user's own remote CLI and of a row that changed meanwhile.

The body names the row the screen showed (``exec_type`` / ``exec_location``); a saved connection that no longer
matches it is not run. A remote CLI runs one prompt on its Agent, a ``pull`` thread that answers the Job.
"""
import pytest

from testkit import seed
from testkit.fakes.ai_provider_probe import unreadable_own_rows  # noqa: F401  (fixture)
from testkit.fakes.ai_providers import completes, ends, refuses, rejects
from testkit.seed import ai_provider_probe as probe_seed
from testkit.seed import ai_providers as provider_seed

MINE = "/api/v1/me/ai-providers"
REMOTE_CLI = {"exec_type": "cli", "exec_location": "remote"}
LOCAL_CLI = {"exec_type": "cli", "exec_location": "local"}
LOCAL_API = {"exec_type": "api", "exec_location": "local"}


@pytest.fixture
def owner(store):
    return seed.users.create_user()


@pytest.fixture
def owner_client(api_client, owner):
    return api_client(owner)


def cli_row(name, **extra):
    return {"name": name, "exec_type": "cli", "kind": "custom", "enabled": True, "cli_command": "tool -p", **extra}


def save(caller, *rows):
    response = caller.put(MINE, json={"providers": list(rows)})
    assert response.status_code == 200, response.text
    return response.json()["providers"]


def remote_cli(caller, owner, name="Mine remote"):
    """``(agent, row)``: an own remote CLI on an online Agent of ``owner``."""
    agent = provider_seed.add_agent(owner=owner["user_id"])
    [row] = save(caller, cli_row(name, exec_location="remote", target_agent_id=agent["agent_id"]))
    return agent, row


def probe(caller, provider_id, shown=None):
    path = f"{MINE}/{provider_id}/test-provider"
    response = caller.post(path, json=shown) if shown is not None else caller.post(path)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("shown", [REMOTE_CLI, None], ids=["shown-as-remote-cli", "no-expectation"])
def test_an_unchanged_own_remote_cli_runs_once_on_its_agent(owner_client, owner, pull, shown):
    agent, row = remote_cli(owner_client, owner)
    worker = pull(agent, completes("pong"))

    body = probe(owner_client, row["id"], shown)

    assert (body["status"], body["launched"], body["exec_type"], body["exec_location"]) == ("ok", True, "cli", "remote")
    assert body["stdout_tail"] == "pong" and len(worker.received) == 1


@pytest.mark.parametrize("behaviour, reason", [
    (ends("FAILED", 2, duration=1.0), "remote_cli_failed"),
    (rejects("workspace does not exist"), "remote_agent_rejected"),
    (refuses("FAILED", {"end_reason": "failed_before_start"}), "remote_agent_failed_before_start"),
], ids=["unworded-failure", "rejected", "failed-before-start"])
def test_a_remote_cli_failure_is_worded_as_a_cli_failure_unless_the_agent_leg_has_its_own_code(
        owner_client, owner, pull, behaviour, reason):
    agent, row = remote_cli(owner_client, owner)
    pull(agent, behaviour)

    body = probe(owner_client, row["id"], REMOTE_CLI)

    assert (body["status"], body["reason"], body["launched"], body["exec_type"]) == (
        "command_failed", reason, False, "cli")
    assert body["message"].startswith("The Agent could not run the CLI: ")


def test_an_agent_that_stopped_reporting_keeps_the_offline_code(owner_client, owner, pull, agent_silence):
    agent, row = remote_cli(owner_client, owner)
    worker = pull(agent, completes())
    agent_silence.advance(3600)

    body = probe(owner_client, row["id"], REMOTE_CLI)

    assert (body["status"], body["reason"]) == ("command_failed", "remote_agent_offline")
    assert worker.received == []


def test_an_own_remote_cli_shown_as_an_api_row_is_provider_changed_and_not_run(owner_client, owner, pull):
    agent, row = remote_cli(owner_client, owner)
    worker = pull(agent, completes())

    body = probe(owner_client, row["id"], LOCAL_API)

    assert (body["status"], body["reason"], body["exec_type"], body["launched"]) == (
        "skipped", "provider_changed", "cli", False)
    assert worker.received == []


@pytest.mark.parametrize("shown", [REMOTE_CLI, LOCAL_API], ids=["shown-as-remote-cli", "shown-as-api"])
def test_an_own_row_saved_as_a_local_cli_meanwhile_is_provider_changed(owner_client, shown):
    [row] = save(owner_client, cli_row("Mine local"))

    body = probe(owner_client, row["id"], shown)

    assert (body["status"], body["reason"], body["exec_type"], body["launched"]) == (
        "skipped", "provider_changed", "cli", False)


def test_rows_that_did_not_change_or_are_not_mine_stay_unavailable(owner_client, owner, api_client):
    [local] = save(owner_client, cli_row("Mine local"))
    stranger = api_client(seed.users.create_user())
    [foreign] = save(stranger, cli_row("Foreign local"))
    _agent, remote = remote_cli(owner_client, owner, "Mine remote")
    assert probe_seed.clear_own_target_agent(owner, remote["id"])["target_agent_id"] is None

    answers = {
        "another user's row": probe(owner_client, foreign["id"], REMOTE_CLI),
        "my local CLI shown as local": probe(owner_client, local["id"], LOCAL_CLI),
        "my remote CLI without an Agent": probe(owner_client, remote["id"], REMOTE_CLI),
        "a missing row": probe(owner_client, "aip_missing", REMOTE_CLI),
        "no expectation": probe(owner_client, local["id"]),
    }

    for case, body in answers.items():
        assert (body["status"], body["reason"], body["exec_type"]) == ("skipped", "provider_unavailable", ""), case
        assert body["launched"] is False, case


def test_an_own_api_row_without_a_key_names_the_api_exec_type(owner_client):
    row = {"name": "Mine API", "exec_type": "api", "kind": "custom", "api_model": "m",
           "api_base_url": "https://8.8.8.8/v1"}
    [saved] = save(owner_client, row)

    body = probe(owner_client, saved["id"], LOCAL_API)

    assert (body["status"], body["reason"], body["exec_type"]) == ("skipped", "api_key_not_set", "api")


def test_an_own_row_that_cannot_be_read_is_an_internal_error_without_an_exec_type(owner_client, unreadable_own_rows):
    body = probe(owner_client, "aip_any", REMOTE_CLI)

    assert (body["status"], body["reason"], body["exec_type"]) == ("skipped", "internal_error", "")
    assert unreadable_own_rows.reads == ["aip_any"]
