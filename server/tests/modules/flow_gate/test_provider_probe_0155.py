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
