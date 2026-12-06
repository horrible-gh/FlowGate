"""F155-12 rework: an (AG) CLI probe failure is worded as a CLI failure, and my AI's probe does
not run a row whose saved connection changed since the screen loaded it."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("TESTING", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from flowgate.ai.invoke.engine import runtime as rt  # noqa: E402
from flowgate.ai.invoke.engine.providers import remote_prompt  # noqa: E402
from flowgate.ai.providers import provider_probe  # noqa: E402

REMOTE_CLI = {"id": "aip_r", "name": "R", "exec_type": "cli", "exec_location": "remote", "kind": "custom",
              "cli_command": "tool -p", "target_agent_id": "agt_a", "owner_scope": "user"}
LOCAL_CLI = {**REMOTE_CLI, "exec_location": "local", "target_agent_id": None}


def _cli_result(detail: str) -> dict:
    outcome = rt.ProbeOutcome(rt.PROBE_LAUNCH_FAILED, detail=detail)
    return provider_probe._remote_cli_probe_result({"ok": True}, outcome, time.monotonic())


def test_unworded_remote_cli_failure_is_not_the_api_wording():
    result = _cli_result("remote_job_refused: agent_job_forbidden")
    assert result["status"] == "command_failed" and result["reason"] == "remote_cli_failed"
    # Agent-leg causes the screen words on its own keep their code.
    assert _cli_result("remote_agent_offline")["reason"] == "remote_agent_offline"
    # The remote API path keeps its F130 wording.
    assert provider_probe._remote_probe_reason("remote_job_refused: agent_job_forbidden") == "remote_agent_failed"


@pytest.fixture
def saved(monkeypatch):
    from flowgate.account.settings.ai import service
    calls = []
    box = {"row": REMOTE_CLI}
    monkeypatch.setattr(service, "selectable_provider", lambda project, pid, user: dict(box["row"]))

    def complete(provider, prompt, **kw):
        calls.append(provider["id"])
        return rt.ProbeOutcome(rt.PROBE_OK, "pong")
    monkeypatch.setattr(remote_prompt, "complete_prompt", complete)
    return box, calls


def test_my_remote_cli_row_saved_as_local_is_not_run(saved):
    box, calls = saved
    box["row"] = LOCAL_CLI
    result = provider_probe.probe_user_api("usr_owner", "aip_r", {"exec_type": "cli", "exec_location": "remote"})
    assert result["status"] == "skipped" and result["reason"] == "provider_changed"
    assert calls == []


def test_my_remote_cli_row_unchanged_still_runs(saved):
    box, calls = saved
    result = provider_probe.probe_user_api("usr_owner", "aip_r", {"exec_type": "cli", "exec_location": "remote"})
    assert result["status"] == "ok" and calls == ["aip_r"]


def test_my_api_row_saved_as_remote_cli_is_not_run(saved):
    box, calls = saved
    result = provider_probe.probe_user_api("usr_owner", "aip_r", {"exec_type": "api", "exec_location": "local"})
    assert result["reason"] == "provider_changed" and calls == []


def test_without_an_expectation_the_old_answers_stay(saved):
    box, calls = saved
    box["row"] = LOCAL_CLI
    assert provider_probe.probe_user_api("usr_owner", "aip_r")["reason"] == "not_api"
    assert calls == []


def test_route_passes_the_row_the_screen_showed(monkeypatch):
    from flowgate.account.settings.ai import routes
    seen = []
    monkeypatch.setattr(routes._probe, "probe_user_api", lambda user, pid, expected=None: seen.append(expected) or {})
    routes.test_my_ai_provider("aip_r", routes.MyProviderProbeIn(exec_type="cli", exec_location="remote"),
                               user={"user_id": "usr_owner"})
    routes.test_my_ai_provider("aip_r", None, user={"user_id": "usr_owner"})
    assert seen == [{"exec_type": "cli", "exec_location": "remote"}, None]


# ── F155-12 re-rework: the real lookup, without a selectable_provider mock ──────
# selectable_provider leaves a personal local CLI out (is_personal_runnable), so the earlier mocked
# tests above never covered what the server really does with such a row.

@pytest.fixture
def real_rows(migrated_sqlite_db, monkeypatch):
    from flowgate.infra.db import _SqliteDbAdapter, connection
    store = connection.FlowGateStore()
    store._db = _SqliteDbAdapter(migrated_sqlite_db("provider-probe-0155.db"))
    monkeypatch.setattr(connection, "STORE", store)
    calls = []

    def complete(provider, prompt, **kw):
        calls.append(provider["id"])
        return rt.ProbeOutcome(rt.PROBE_OK, "pong")
    monkeypatch.setattr(remote_prompt, "complete_prompt", complete)
    for user in ("usr_owner", "usr_other"):
        store._execute("INSERT INTO users (user_id, username, email, password, created_at, updated_at) "
                       "VALUES (?,?,?,'x','t','t')", [user, user, user + "@example.test"])

    def save(pid, owner, exec_type, exec_location, agent=None):
        store._execute("INSERT INTO ai_providers (provider_id,name,exec_type,kind,enabled,cli_command,owner_scope,"
                       "owner_user_id,exec_location,target_agent_id,created_at,updated_at) "
                       "VALUES (?,?,?,'custom',1,'tool -p','user',?,?,?,'t','t')",
                       [pid, "name-" + pid, exec_type, owner, exec_location, agent])
    return save, calls


REMOTE_CLI_SHOWN = {"exec_type": "cli", "exec_location": "remote"}


def test_real_my_remote_cli_row_saved_as_local_cli_is_provider_changed(real_rows):
    from flowgate.account.settings.ai import service
    save, calls = real_rows
    save("aip_l", "usr_owner", "cli", "local")
    assert service.selectable_provider(None, "aip_l", "usr_owner") is None  # the path the bug took
    result = provider_probe.probe_user_api("usr_owner", "aip_l", REMOTE_CLI_SHOWN)
    assert result["status"] == "skipped" and result["reason"] == "provider_changed"
    # A row the screen showed as an API connection, saved as a local CLI, is the same case.
    result = provider_probe.probe_user_api("usr_owner", "aip_l", {"exec_type": "api", "exec_location": "local"})
    assert result["reason"] == "provider_changed"
    assert calls == []


def test_real_rows_that_did_not_change_or_are_not_mine_stay_unavailable(real_rows):
    save, calls = real_rows
    save("aip_l", "usr_owner", "cli", "local")
    save("aip_other", "usr_other", "cli", "local")
    save("aip_noagent", "usr_owner", "cli", "remote", agent=None)
    probe = provider_probe.probe_user_api
    # Another user's row: never reported as changed, never run.
    assert probe("usr_owner", "aip_other", REMOTE_CLI_SHOWN)["reason"] == "provider_unavailable"
    # My local CLI shown as a local CLI: nothing changed, it just cannot be probed here.
    assert probe("usr_owner", "aip_l", {"exec_type": "cli", "exec_location": "local"})["reason"] == "provider_unavailable"
    # My remote CLI with no Agent, shown as a remote CLI: unchanged, unavailable.
    assert probe("usr_owner", "aip_noagent", REMOTE_CLI_SHOWN)["reason"] == "provider_unavailable"
    # Missing row, and an older client that sends no expectation.
    assert probe("usr_owner", "aip_missing", REMOTE_CLI_SHOWN)["reason"] == "provider_unavailable"
    assert probe("usr_owner", "aip_l")["reason"] == "provider_unavailable"
    assert calls == []


# ── F155-12 follow-up: a skipped answer names the saved row's exec_type, not a fixed "api" ──────

def test_skipped_answer_carries_the_saved_rows_exec_type(saved):
    box, calls = saved
    # My API row saved as a remote CLI: the saved row is a CLI.
    result = provider_probe.probe_user_api("usr_owner", "aip_r", {"exec_type": "api", "exec_location": "local"})
    assert result["reason"] == "provider_changed" and result["exec_type"] == "cli"
    # A remote CLI that actually ran keeps cli.
    assert provider_probe.probe_user_api("usr_owner", "aip_r", REMOTE_CLI_SHOWN)["exec_type"] == "cli"
    # An API row without a key: the saved row is an API connection.
    box["row"] = {**REMOTE_CLI, "exec_type": "api", "exec_location": "local", "api_key_set": False}
    result = provider_probe.probe_user_api("usr_owner", "aip_r", {"exec_type": "api", "exec_location": "local"})
    assert result["reason"] == "api_key_not_set" and result["exec_type"] == "api"
    assert calls == ["aip_r"]


def test_skipped_answer_without_a_readable_own_row_has_no_exec_type(monkeypatch):
    from flowgate.account.settings.ai import service

    def broken(project, pid, user):
        raise RuntimeError("db down")
    monkeypatch.setattr(service, "selectable_provider", broken)
    result = provider_probe.probe_user_api("usr_owner", "aip_r", REMOTE_CLI_SHOWN)
    assert result["reason"] == "internal_error" and result["exec_type"] == ""
    monkeypatch.setattr(service, "selectable_provider", lambda project, pid, user: None)
    result = provider_probe.probe_user_api("usr_owner", "aip_r")
    assert result["reason"] == "provider_unavailable" and result["exec_type"] == ""


def test_real_provider_changed_names_the_saved_local_cli(real_rows):
    save, calls = real_rows
    save("aip_l", "usr_owner", "cli", "local")
    result = provider_probe.probe_user_api("usr_owner", "aip_l", {"exec_type": "api", "exec_location": "local"})
    assert result["reason"] == "provider_changed" and result["exec_type"] == "cli"
    assert provider_probe.probe_user_api("usr_owner", "aip_missing", REMOTE_CLI_SHOWN)["exec_type"] == ""
    assert calls == []
