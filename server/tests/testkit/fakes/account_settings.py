"""Stand-ins for the account/settings tests: server start file, signing key, policy assistant AI, settings stores.

Every swap of a server module attribute lives here (test folders only request the fixtures). The folder's
conftest.py re-exports them.
"""
from __future__ import annotations

import json
import threading

import pytest


# ── server start settings: the start-up file is redirected into the test's folder ─────────

@pytest.fixture
def startup_file(tmp_path, monkeypatch):
    """The start-up environment file lives in this test's folder; the host's file is never touched.
    Not in a container and not under a service manager: a restart is not supported."""
    import startup_env

    path = tmp_path / "startup" / ".env.startup"
    monkeypatch.setattr(startup_env, "_path", path)
    monkeypatch.setattr(startup_env, "in_container", lambda: False)
    for name in ("INVOCATION_ID", "FLOWGATE_SERVICE_MANAGED"):
        monkeypatch.delenv(name, raising=False)
    return path


@pytest.fixture
def container_host(startup_file, monkeypatch):
    """Like ``startup_file`` but the server runs in a container (port, host and data folder are fixed)."""
    import startup_env

    monkeypatch.setattr(startup_env, "in_container", lambda: True)
    return startup_file


@pytest.fixture
def unwritable_startup_file(tmp_path, startup_file, monkeypatch):
    """The start-up file cannot be written: its folder is a regular file."""
    import startup_env

    blocker = tmp_path / "blocker"
    blocker.write_text("not a folder", encoding="utf-8")
    monkeypatch.setattr(startup_env, "_path", blocker / ".env.startup")
    return blocker


@pytest.fixture
def signing_key_unset(startup_file, monkeypatch):
    """The evaluation signing key was never set (but stored evaluations exist)."""
    from flowgate.account.settings.system import startup_service

    monkeypatch.setattr(startup_service, "_current_secret", lambda key: "")
    monkeypatch.setattr(startup_service, "_signing_key_used", lambda: True)


@pytest.fixture
def signing_key_in_use(startup_file, monkeypatch):
    """The evaluation signing key is in force and stored evaluations were signed with it."""
    from flowgate.account.settings.system import startup_service

    monkeypatch.setattr(startup_service, "_current_secret", lambda key: "in-force")
    monkeypatch.setattr(startup_service, "_signing_key_used", lambda: True)


# ── help site: the build is looked for in the test's folder ──────────────────

@pytest.fixture
def help_dist(tmp_path, monkeypatch):
    """Where the server looks for the built help site (``manual/dist``). The folder does not exist yet."""
    from flowgate.account.settings.system import help_site

    dist = tmp_path / "manual_dist"
    monkeypatch.setattr(help_site, "DIST_DIR", dist)
    return dist


class HelpSources:
    """The ``manual`` folder of an installation in the test's folder; its ``build.sh`` really runs."""

    def __init__(self, folder):
        self.folder = folder

    def build_with(self, script: str) -> None:
        self.folder.mkdir(exist_ok=True)
        (self.folder / "build.sh").write_text(script, encoding="utf-8")


@pytest.fixture
def help_sources(tmp_path, monkeypatch):
    """A ``HelpSources`` whose build is looked for in ``dist`` below it. Nothing was built or tried yet."""
    from flowgate.account.settings.system import help_build, help_site

    sources = HelpSources(tmp_path / "manual")
    monkeypatch.setattr(help_build, "MANUAL_DIR", sources.folder)
    monkeypatch.setattr(help_build, "_reason", "")
    monkeypatch.setattr(help_site, "DIST_DIR", sources.folder / "dist")
    monkeypatch.delenv(help_build.SWITCH, raising=False)
    return sources


# ── policy assistant: the AI call is a stand-in ──────────────────────────────

GOOD_REPLY = {
    "message": "Which questions should the AI ask you?",
    "choices": [{"label": "UI only", "recommended": True}, {"label": "Everything"}],
    "policy": None,
}


class PolicyAssistantStandIn:
    """Stands in for ``policy_assistant._execute`` (the CLI or API call of the assistant thread).

    ``reply(...)`` queues what the next calls return: a string is the AI's text, an exception is raised.
    Unqueued calls return ``GOOD_REPLY``. ``hold()`` keeps the calls running until ``release()``.
    """

    HOLD_LIMIT_SECONDS = 10

    def __init__(self):
        self.calls: list[dict] = []
        self.default = json.dumps(GOOD_REPLY)
        self.good_reply = {
            "message": GOOD_REPLY["message"],
            "choices": [{"label": "UI only", "recommended": True}, {"label": "Everything", "recommended": False}],
            "policy": None,
        }
        self._script: list = []
        self._gate = threading.Event()
        self._gate.set()

    def reply(self, *items) -> "PolicyAssistantStandIn":
        self._script.extend(items)
        return self

    def always(self, item) -> "PolicyAssistantStandIn":
        self.default = item
        return self

    def hold(self) -> "PolicyAssistantStandIn":
        self._gate.clear()
        return self

    def release(self) -> None:
        self._gate.set()

    def execute(self, provider, text, user_id, request_id):
        self.calls.append({"provider": provider, "text": text, "user_id": user_id, "request_id": request_id})
        self._gate.wait(self.HOLD_LIMIT_SECONDS)
        item = self._script.pop(0) if self._script else self.default
        if isinstance(item, BaseException):
            raise item
        return item

    @property
    def prompts(self) -> list[str]:
        return [call["text"] for call in self.calls]


@pytest.fixture
def policy_ai(monkeypatch):
    """A ``PolicyAssistantStandIn`` in place of the assistant's AI call; no thread outlives the test."""
    from flowgate.workspace.question import policy_assistant

    stand_in = PolicyAssistantStandIn()
    monkeypatch.setattr(policy_assistant, "_execute", stand_in.execute)
    yield stand_in
    stand_in.release()
    for thread in threading.enumerate():
        if thread.name == "question-policy-assistant":
            thread.join(timeout=5)


# ── settings store: the second write of one save fails ───────────────────────

class FlakySettings:
    """Counts the writes of ``system_settings.set_value`` once armed; the second one fails."""

    def __init__(self):
        self.armed = False
        self.calls: list[str] = []

    def arm(self) -> None:
        self.armed = True
        self.calls.clear()


@pytest.fixture
def flaky_settings(monkeypatch):
    """``flaky_settings.arm()`` makes the second settings write after it raise (the first one really writes)."""
    from flowgate.account.settings.repository import system_settings

    state, original = FlakySettings(), system_settings.set_value

    def set_value(setting_key, *args, **kwargs):
        if state.armed:
            state.calls.append(setting_key)
            if len(state.calls) == 2:
                raise RuntimeError("simulated write failure")
        return original(setting_key, *args, **kwargs)

    monkeypatch.setattr(system_settings, "set_value", set_value)
    return state


# ── Designer view row: reading it fails ──────────────────────────────────────

@pytest.fixture
def unreadable_designer_view(monkeypatch):
    """Reading a user's Designer view row (tab visibility, start density, right-hand tabs) raises."""
    from flowgate.account.settings.repository import user_designer_view

    def get(_user_id):
        raise RuntimeError("simulated read failure")

    monkeypatch.setattr(user_designer_view, "get", get)


# ── connection tests of AI providers: the process and the HTTP wire are stand-ins ──────

class ProbeProcess:
    """Stands in for the process the system CLI connection test starts (``provider_probe._run_probe``).

    ``finish(...)`` queues what the next runs report; an unqueued run exits 0 without output. Nothing is started.
    """

    def __init__(self):
        self.calls: list[dict] = []
        self._script: list[tuple] = []

    def finish(self, *, exit_code=0, stdout="", stderr="", timed_out=False) -> "ProbeProcess":
        self._script.append((timed_out, None if timed_out else exit_code, stdout, stderr))
        return self

    def run(self, cmd, root, timeout, env, prompt):
        self.calls.append({"command": cmd, "timeout": timeout, "env": dict(env), "prompt": prompt})
        return self._script.pop(0) if self._script else (False, 0, "", "")


@pytest.fixture
def probe_process(monkeypatch):
    """A ``ProbeProcess`` in place of the CLI process of the system connection test."""
    from flowgate.ai.providers import provider_probe

    stand_in = ProbeProcess()
    monkeypatch.setattr(provider_probe, "_run_probe", stand_in.run)
    return stand_in


def http_error(status: int, body: str = ""):
    """The error a provider's HTTP API raises for ``status`` (``body`` is what its error page says)."""
    import io
    import urllib.error

    return urllib.error.HTTPError("https://api.example.test/v1", status, "provider answer", {}, io.BytesIO(body.encode()))


def chat_answer(text: str = "Yes, I can answer.") -> dict:
    """An OpenAI-style chat completion that carries ``text``."""
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


class ApiWire:
    """Stands in for the HTTP calls of API connection tests (``api._http_post_json`` / ``api.public_http_post``).

    ``answer(item)`` queues what the next calls get: a dict is the JSON answer, an exception is raised. An unqueued
    call gets ``chat_answer()``. ``calls`` keeps the address and body of every call; no socket is opened.
    """

    def __init__(self):
        self.calls: list[dict] = []
        self._script: list = []

    def answer(self, *items) -> "ApiWire":
        self._script.extend(items)
        return self

    def post(self, url, headers, body, timeout, handle=None):
        self.calls.append({"url": url, "headers": dict(headers), "body": body, "timeout": timeout})
        item = self._script.pop(0) if self._script else chat_answer()
        if isinstance(item, BaseException):
            raise item
        return item


@pytest.fixture
def api_wire(monkeypatch):
    """An ``ApiWire`` in place of the HTTP calls that test a saved API connection."""
    from flowgate.ai.invoke.engine.providers import api

    wire = ApiWire()
    monkeypatch.setattr(api, "_http_post_json", wire.post)
    monkeypatch.setattr(api, "public_http_post", wire.post)
    return wire


# ── restart: the stop signal and its timer are recorded ──────────────────────

class ImmediateTimer:
    """A ``threading.Timer`` that runs its function when started instead of after the delay."""

    def __init__(self, interval, function):
        self.interval, self.function, self.daemon = interval, function, False

    def start(self):
        self.function()


class ServerStop:
    """What ``startup_service.restart`` did to this process: the signals it sent (none are really sent)."""

    def __init__(self):
        self.signals: list[tuple[int, int]] = []


@pytest.fixture
def server_stop(monkeypatch):
    """The restart stops nothing: ``os.kill`` is recorded in ``server_stop.signals`` and the timer fires at once."""
    import os
    import threading

    from flowgate.account.settings.system import startup_service

    stop = ServerStop()

    class Os:
        def __getattr__(self, name):
            return getattr(os, name)

        def kill(self, pid, sig):
            stop.signals.append((pid, sig))

    class Threading:
        Timer = ImmediateTimer

        def __getattr__(self, name):
            return getattr(threading, name)

    monkeypatch.setattr(startup_service, "os", Os())
    monkeypatch.setattr(startup_service, "threading", Threading())
    return stop


# ── interface settings rows: in memory, unreachable, or SQL recorded ─────────

class MemoryUiSettings:
    """A one-row interface settings store with the surface ``ui.service`` calls (``get`` / ``upsert``).

    ``row`` is what ``get`` answers (set it to put any value in storage, valid or not); ``writes`` lists the
    columns of every ``upsert``.
    """

    def __init__(self, row=None):
        self.row = row
        self.writes: list[dict] = []

    def get(self, user_id):
        return self.row

    def upsert(self, user_id, *, columns, unset_columns, updated_at):
        self.writes.append(dict(columns))
        base = self.row or {"user_id": user_id, **unset_columns, "created_at": updated_at}
        base = {key: value for key, value in base.items() if key != "updated_at"}
        base.update(columns)
        base["updated_at"] = updated_at
        self.row = base


@pytest.fixture
def memory_ui_settings(monkeypatch):
    """A ``MemoryUiSettings`` in place of the retention settings row. The Designer sizes, the font sizes and the
    Designer view have rows of their own; each gets an empty one, so they answer their defaults."""
    from flowgate.account.settings.ui import service

    memory = MemoryUiSettings()
    monkeypatch.setattr(service, "ui_settings_store", memory)
    monkeypatch.setattr(service, "designer_layout_store", MemoryUiSettings())
    monkeypatch.setattr(service, "font_scale_store", MemoryUiSettings())
    monkeypatch.setattr(service, "designer_view_store", MemoryUiSettings())
    return memory


@pytest.fixture
def unreachable_ui_settings(monkeypatch):
    """Reading the retention settings row raises (the store is down); the other rows are the real ones."""
    from flowgate.account.settings.ui import service

    class Unreachable:
        @staticmethod
        def get(_user_id):
            raise RuntimeError("ui settings store is down")

    monkeypatch.setattr(service, "ui_settings_store", Unreachable)


def _sent(sql, params) -> tuple:
    """``(sql, params)``; a SQLAlchemy statement is recorded as the SQLite text and values it compiles to."""
    if isinstance(sql, str):
        return sql, params
    from flowgate.infra.db.core_sql import finished_sql
    from flowgate.infra.db.dialect import SQLITE

    assert params is None
    return finished_sql(sql, SQLITE)


class RecordedSql:
    """Stands in for the database store of ``repository.user_ui_settings``: the SQL is kept, nothing runs.

    ``fetched`` / ``executed`` list ``(sql, params)`` of every read / write; a read answers ``row``.
    """

    def __init__(self, row=None):
        self.row = row
        self.fetched: list[tuple] = []
        self.executed: list[tuple] = []

    def _fetch_one(self, sql, params=None):
        self.fetched.append(_sent(sql, params))
        return self.row

    def _execute(self, sql, params=None):
        self.executed.append(_sent(sql, params))


@pytest.fixture
def recorded_ui_settings_sql(monkeypatch):
    """A ``RecordedSql`` behind ``repository.user_ui_settings`` (its ``get_store()`` answers it)."""
    from flowgate.account.settings.repository import user_ui_settings

    recorded = RecordedSql()
    monkeypatch.setattr(user_ui_settings, "get_store", lambda: recorded)
    return recorded
