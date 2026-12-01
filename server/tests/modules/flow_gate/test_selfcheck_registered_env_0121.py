"""F121-4: registered variables reach the chat command and Self-check environment."""
from __future__ import annotations

import pytest

from flowgate.delivery.report.self_check import policy, proof
from flowgate.interaction.chat.runtime import command_policy as runtime_command_policy
from flowgate.interaction.chat.session import command_policy as session_command_policy
from flowgate.workspace.project.repository import env_vars

REGISTERED = {
    "MY_TOOL_HOME": "/opt/tool",
    "PYTEST_ADDOPTS": "-p no:cacheprovider",
    # server secrets (child_env rule) never pass
    "FLOWGATE_TOKEN": "leak", "flowgate_lower": "leak", "DB_PASSWORD": "leak", "SECRET_KEY": "leak",
    # isolation keys scrubbed_env fixes never change, whatever the spelling
    "PATH": "/evil/bin", "Path": "/evil/bin", "HOME": "/evil/home", "tmp": "/evil/tmp",
    "XDG_CACHE_HOME": "/evil/cache", "PIP_CACHE_DIR": "/evil/pip", "PIP_REQUIRE_VIRTUALENV": "0",
    # a value a child process cannot carry is dropped
    "BROKEN": "a\0b",
}


@pytest.fixture
def registered(monkeypatch):
    calls = []

    def fake():
        calls.append(1)
        return dict(REGISTERED)

    monkeypatch.setattr(env_vars, "get_all_as_map", fake)
    return calls


def _baseline(tmp_path, monkeypatch):
    monkeypatch.setattr(env_vars, "get_all_as_map", lambda: {})
    return policy.scrubbed_env("/controlled/bin", tmp_path / "baseline")


def test_registered_variables_applied_without_touching_secrets_or_fixed_keys(tmp_path, monkeypatch, registered):
    runtime = tmp_path / "runtime"
    env = policy.scrubbed_env("/controlled/bin", runtime)
    assert env["MY_TOOL_HOME"] == "/opt/tool"
    assert env["PYTEST_ADDOPTS"] == "-p no:cacheprovider"
    for name in ("FLOWGATE_TOKEN", "flowgate_lower", "DB_PASSWORD", "SECRET_KEY", "BROKEN", "Path", "tmp"):
        assert name not in env
    assert "leak" not in env.values()
    assert env["PATH"] == "/controlled/bin"
    assert env["HOME"] == str(runtime / "home")
    assert env["TMP"] == str(runtime / "tmp")
    assert env["XDG_CACHE_HOME"] == str(runtime / "cache")
    assert env["PIP_CACHE_DIR"] == str(runtime / "cache" / "pip")
    assert env["PIP_REQUIRE_VIRTUALENV"] == "1"
    assert sum(1 for key in env if key.upper() == "PATH") == 1


def test_registered_variable_overrides_inherited_host_key_one_spelling(tmp_path, monkeypatch):
    monkeypatch.setenv("LANG", "C")
    monkeypatch.setattr(env_vars, "get_all_as_map", lambda: {"lang": "ko_KR.UTF-8"})
    env = policy.scrubbed_env("/controlled/bin", tmp_path / "runtime")
    assert [key for key in env if key.upper() == "LANG"] == ["lang"]
    assert env["lang"] == "ko_KR.UTF-8"


def test_explicit_host_keeps_previous_behaviour(tmp_path, registered):
    env = policy.scrubbed_env("/controlled/bin", tmp_path / "runtime", {"LANG": "C.UTF-8", "MY_TOOL_HOME": "x"})
    assert registered == []
    assert "MY_TOOL_HOME" not in env
    assert env["LANG"] == "C.UTF-8"


def test_lookup_failure_falls_back_to_previous_behaviour(tmp_path, monkeypatch):
    baseline = _baseline(tmp_path, monkeypatch)

    def boom():
        raise RuntimeError("store not ready")

    monkeypatch.setattr(env_vars, "get_all_as_map", boom)
    env = policy.scrubbed_env("/controlled/bin", tmp_path / "baseline")
    assert env == baseline


@pytest.mark.parametrize("module", [session_command_policy, runtime_command_policy])
def test_chat_command_environment_carries_registered_variables(tmp_path, module, registered):
    runtime = tmp_path / "runtime"
    env = module.environment("/controlled/bin", runtime)
    assert env["MY_TOOL_HOME"] == "/opt/tool"
    assert env["PATH"] == "/controlled/bin"
    assert env["HOME"] == str(runtime / "home")
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert "FLOWGATE_TOKEN" not in env


CALLER_CONFLICT = {"git_terminal_prompt": "1", "Git_Terminal_Prompt": "1", "GIT_TERMINAL_PROMPT": "1",
                   "fg_selfcheck_run_id": "forged", "MY_TOOL_HOME": "/opt/tool"}


@pytest.mark.parametrize("module", [session_command_policy, runtime_command_policy])
def test_chat_command_environment_fixed_prompt_wins_over_registered_spelling(tmp_path, module, monkeypatch):
    # Windows treats environment names case-insensitively: a registered git_terminal_prompt must
    # not survive next to the GIT_TERMINAL_PROMPT=0 the caller sets.
    monkeypatch.setattr(env_vars, "get_all_as_map", lambda: dict(CALLER_CONFLICT))
    env = module.environment("/controlled/bin", tmp_path / "runtime")
    assert [key for key in env if key.upper() == "GIT_TERMINAL_PROMPT"] == ["GIT_TERMINAL_PROMPT"]
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["MY_TOOL_HOME"] == "/opt/tool"


def test_caller_keys_take_no_registered_value(tmp_path, monkeypatch):
    assert proof.MARKER_ENV in policy.CALLER_KEYS
    monkeypatch.setattr(env_vars, "get_all_as_map", lambda: dict(CALLER_CONFLICT))
    env = policy.scrubbed_env("/controlled/bin", tmp_path / "runtime")
    assert not [key for key in env if key.upper() in {"GIT_TERMINAL_PROMPT", "FG_SELFCHECK_RUN_ID"}]
    assert env["MY_TOOL_HOME"] == "/opt/tool"


def test_only_listed_xdg_keys_are_fixed(tmp_path, monkeypatch):
    # scrubbed_env fixes XDG_CACHE_HOME, XDG_CONFIG_HOME and XDG_DATA_HOME only; any other XDG_*
    # name is an ordinary registered variable.
    monkeypatch.setattr(env_vars, "get_all_as_map", lambda: {
        "XDG_CONFIG_HOME": "/evil/config", "xdg_data_home": "/evil/data", "XDG_RUNTIME_DIR": "/run/user/1000"})
    runtime = tmp_path / "runtime"
    env = policy.scrubbed_env("/controlled/bin", runtime)
    assert env["XDG_CONFIG_HOME"] == str(runtime / "config")
    assert env["XDG_DATA_HOME"] == str(runtime / "data")
    assert "xdg_data_home" not in env
    assert env["XDG_RUNTIME_DIR"] == "/run/user/1000"
