"""The tools FlowGate installed, as the running server uses them.

``tools_install`` downloads, installs and removes. This module makes the result usable:

* ``process_path``: the tool folders join the PATH of this process, which the server's own git uses;
* ``system_paths``: the same folders are registered for the commands of cards and chats. The id of a
  row added here starts with ``OWN_PATH``; a row added by a person is never deleted, also not one
  for the same folder;
* ``ai_providers``: an installed Claude, Codex or Gemini becomes an AI provider, once per tool. The mark
  ``provider_registered`` in ``installed.json`` keeps a provider deleted by a person deleted.

These steps run when the server starts and when an install started here has ended, always before the
next install starts. A step that fails is logged and listed in ``startup_errors``; it never stops the
server, and it is tried again when the tools are read and before the next install or removal. Every
step compares with the tools that are there, so a repeat also finishes what a server exit cut off.
Without an ``installed.json`` nothing is changed.

``tools_login`` signs Claude, Codex and Gemini in. This module gives it the executable and the environment
of an AI run, and ends a login before its tool is replaced or removed.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path

import startup_env
import tools_install
import tools_login
from flowgate.account.settings.ai import service as ai_settings
from flowgate.infra.db.connection import after_rollback, get_store
from flowgate.infra.process import process_runner
from flowgate.workspace.project.repository import system_paths
from flowgate.workspace.tools import providers

STEPS = ("process_path", "system_paths", "ai_providers")
AI_TOOLS = ("claude", "codex", "gemini")
LOGIN_TOOLS = ("claude", "codex", "gemini")
PROVIDER_FIELDS = ("id", "name", "kind", "exec_type", "cli_command")
PROVIDER_MARK = "provider_registered"
OWN_PATH = "sp-tools-"
FOLLOW_INTERVAL = 0.5
FOLLOW_THREAD = "tools-register"

_log = logging.getLogger(__name__)
_lock = threading.RLock()               # one registration, removal or start of an install or login at a time
_errors: set[str] = set()               # the steps whose last run failed
_unregistered = threading.Event()       # an install was started here and its result is not registered yet


def _installed_file() -> Path:
    return tools_install.default_data_dir().absolute() / "tools" / "installed.json"


def _step(code: str, action, *args) -> None:
    try:
        action(*args)
    except Exception:  # noqa: BLE001 -- a tool that cannot be used must not stop the server
        _log.exception("installed tools: step %s failed", code)
        _errors.add(code)
    else:
        _errors.discard(code)


# ── the three steps ──────────────────────────────────────────────────────────

def _apply_path() -> None:
    if not _installed_file().is_file():
        return
    data_dir = tools_install.default_data_dir()
    try:
        # Reading a job first puts back a tool folder whose replacement a server exit cut off.
        tools_install.get_install(data_dir, "")
    except tools_install.ToolsError:
        pass                            # no job has this id
    tools_install.apply_process_path(data_dir)


def _sync_system_paths() -> None:
    """Delete the own rows whose tool is gone and add the missing ones."""
    if not _installed_file().is_file():
        return
    folders = tools_install.path_dirs(tools_install.default_data_dir())
    for row in system_paths.list_paths():
        if row["path_id"].startswith(OWN_PATH) and row["dir"] not in folders:
            system_paths.delete(row["path_id"])
    for folder in folders:
        try:
            system_paths.add(folder, OWN_PATH + uuid.uuid4().hex[:12])
        except system_paths.DirTakenError:
            pass


def _provider_row(tool: str) -> dict:
    """The catalog command as it is. For Gemini that is the preset of its models, the only example there is;
    unlike the commands of Claude and Codex it skips the permission questions."""
    command = (providers.default_cli_command(ai_settings, tool)
               or ai_settings.compose_cli_preset(tool)["cli_command"])
    return {"exec_type": "cli", "kind": tool, "enabled": True, "cli_command": command}


@ai_settings.synchronized
def _register_provider(root: Path, tool: str) -> tuple:
    """Save the provider and its mark together; returns why the provider was refused.

    The mark is written before the commit: without it the provider is rolled back, and a commit that
    fails takes the mark away again. So no provider exists that a restart would not know about.
    Reading the chain and saving it again is one unit, as a save in the AI settings is.
    """
    with get_store().transaction():
        result = providers.register(ai_settings, _provider_row(tool))
        if not result.errors:
            after_rollback(lambda: tools_install._update_record(root, tool, **{PROVIDER_MARK: False}))
            tools_install._update_record(root, tool, **{PROVIDER_MARK: True})
    return result.errors


def _register_providers() -> None:
    path = _installed_file()
    if not path.is_file():
        return
    # A damaged file fails the step: it no longer says which tools were registered before.
    data = json.loads(path.read_text(encoding="utf-8"))
    tools = data.get("tools") if isinstance(data, dict) else None
    if not isinstance(tools, dict):
        raise ValueError("installed.json lists no tools")
    refused = []
    for tool in AI_TOOLS:
        entry = tools.get(tool)
        if not isinstance(entry, dict) or entry.get("managed") is not True or entry.get(PROVIDER_MARK):
            continue
        if not Path(entry.get("path") or "").is_file():
            continue
        errors = _register_provider(path.parent, tool)
        if errors:
            refused.append(f"{tool}: {errors}")
    if refused:
        raise ValueError("; ".join(refused))


# ── start of the server ──────────────────────────────────────────────────────

def apply_path_at_start() -> None:
    """Runs before everything else of the start, because the recovery there calls git. Uses no database."""
    _step("process_path", _apply_path)


def register_installed() -> None:
    """The steps that need the database."""
    with _lock:
        _step("system_paths", _sync_system_paths)
        _step("ai_providers", _register_providers)


def prepare_logins() -> None:
    """Finish the save a killed server was in, delete what its logins left, and create the folders the AI
    tools keep their login in where the environment names some. In a container Gemini's folder is kept in
    the data folder, as the environment does it for the other two."""
    tools_login.clear_leftovers(_login_folder())
    env = process_runner.child_env(policy=process_runner.CHILD_ENV_POLICY_CLI)
    tools_login.make_config_folders(env)
    if startup_env.in_container():
        tools_login.keep_gemini_folder(env, tools_install.default_data_dir().absolute() / "ai-login" / "gemini")


# ── the settings screen ──────────────────────────────────────────────────────

def _register_finished() -> None:
    """Register what an install that has ended left behind, and repeat steps that failed. While an
    install runs nothing is done: its start did this for the one before."""
    with _lock:
        if (_unregistered.is_set() or _errors) and not tools_install.is_busy():
            _unregistered.clear()
            _step("process_path", _apply_path)
            register_installed()


def _follow_install() -> None:
    """Nobody has to keep the screen open until the end of an install."""
    while tools_install.is_busy():
        time.sleep(FOLLOW_INTERVAL)
    _register_finished()


def _provider_view(registered: list[dict], tool: str) -> "dict | None":
    """The provider with FlowGate's command for this tool, else the first one of its kind."""
    found = providers.find_duplicate(registered, _provider_row(tool)) or next(
        (row for row in registered if row["exec_type"] == "cli" and row["kind"] == tool), None)
    return {key: found[key] for key in PROVIDER_FIELDS} if found else None


def snapshot(recheck: bool = False) -> dict:
    shot = tools_install.snapshot(tools_install.default_data_dir(), recheck)
    _register_finished()                # after the snapshot: a job it calls ended is registered below
    registered = ai_settings.get_system_settings(include_catalog=False)["providers"]
    for row in shot["tools"]:
        if row["tool"] in AI_TOOLS:
            row["provider"] = _provider_view(registered, row["tool"])
    shot["startup_errors"] = [code for code in STEPS if code in _errors]
    return shot


def start_install(tools: list[str], skipped: list[str], reinstall: bool) -> dict:
    with _lock:
        if tools_install.is_busy():
            raise tools_install.ToolsError("install_busy", 409)
        _register_finished()            # whoever still reads the job before this one finds it registered
        if reinstall:
            _end_logins_of(tools)
        job = tools_install.start_install(tools_install.default_data_dir(), tools, skipped, reinstall)
        _unregistered.set()
        if job["state"] == "running":
            threading.Thread(target=_follow_install, name=FOLLOW_THREAD, daemon=True).start()
        else:
            _register_finished()
        return job


def get_install(install_id: str) -> dict:
    job = tools_install.get_install(tools_install.default_data_dir(), install_id)
    if job["state"] != "running":
        _register_finished()
    return job


def cancel_install(install_id: str) -> dict:
    return tools_install.cancel_install(install_id)


def remove_tool(tool: str) -> None:
    """Remove the tool and FlowGate's row for its folder in ``system_paths``. Its AI provider stays."""
    with _lock:
        _register_finished()
        if not tools_install.is_busy():
            _end_logins_of([tool])
        tools_install.remove_tool(tools_install.default_data_dir(), tool)
        _step("system_paths", _sync_system_paths)


# ── signing in ───────────────────────────────────────────────────────────────

def _login_folder() -> Path:
    return _installed_file().parent / ".login"


def _end_logins_of(tools: list[str]) -> None:
    """Before FlowGate replaces or removes these tools. A tool of the computer is not touched by that."""
    for tool in LOGIN_TOOLS:
        if tool in tools and tools_install._managed_exe(_installed_file().parent, tool):
            if not tools_login.cancel_tool(tool):
                raise tools_install.ToolsError("in_use", 409)


def _login_env(tool: str) -> dict[str, str]:
    """The environment of an AI run, with the Node the installer uses for this tool first in PATH. Gemini
    needs no Node."""
    env = process_runner.child_env(policy=process_runner.CHILD_ENV_POLICY_CLI)
    if tool not in tools_install.NODE_MINIMUM:
        return env
    runtime = tools_install._node_runtime(_installed_file().parent, tools_install.NODE_MINIMUM[tool])
    if runtime:
        key = "PATH" if "PATH" in env else next((name for name in env if name.upper() == "PATH"), "PATH")
        env[key] = os.pathsep.join(filter(None, (str(Path(runtime[0]).parent), env.get(key))))
    return env


def start_login(tool: str) -> dict:
    if tool not in LOGIN_TOOLS:
        raise tools_install.ToolsError("unknown_tool", 422)
    with _lock:
        if tools_install.is_busy():
            raise tools_install.ToolsError("install_busy", 409)
        rows = tools_install.snapshot(tools_install.default_data_dir())["tools"]
        exe = next(row["path"] for row in rows if row["tool"] == tool)
        if not exe:
            raise tools_install.ToolsError("tool_missing", 409)
        return tools_login.start(tool, exe, _login_env(tool), _login_folder(), process_runner.WindowsProcessOwner)


def get_login(login_id: str) -> dict:
    return tools_login.get(login_id)


def send_login_code(login_id: str, code: str) -> dict:
    return tools_login.send_code(login_id, code)


def cancel_login(login_id: str) -> dict:
    return tools_login.cancel(login_id)


def end_logins() -> None:
    """Runs when the server stops."""
    tools_login.shutdown()
