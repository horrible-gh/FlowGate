"""The main server on the computer of the ``installer`` fixture: its start and its tools screen.

Replaced attributes: ``routers.main._bootstrap`` (only notes the PATH it finds), ``system_paths.add`` and ``delete``
(only by ``refuse_system_paths``), ``tools_install._update_record`` (only by ``refuse_provider_mark``),
``tools_install.get_install`` (only by ``when_an_ended_job_is_read``), ``startup_env.in_container`` (off unless
``enter_container`` is called) and the state ``flowgate.workspace.tools.service`` and ``tools_install`` keep per
process.
"""
from __future__ import annotations

import asyncio
import threading

import pytest


class ToolsServer:
    def __init__(self, world, patch):
        from flowgate.workspace.project.repository import system_paths
        from flowgate.workspace.tools import service
        from routers import main

        self.world, self.service, self._main, self._patch = world, service, main, patch
        self._paths = system_paths
        self._path_writers = {name: getattr(system_paths, name) for name in ("add", "delete")}
        self._update_record = world.engine._update_record
        self.path_at_bootstrap: "list[str] | None" = None
        patch.setattr(main, "_bootstrap", self._bootstrap)
        self.enter_container(False)
        self._new_process()

    def _bootstrap(self) -> None:
        import os

        self.path_at_bootstrap = os.environ["PATH"].split(os.pathsep)

    def _new_process(self) -> None:
        self._patch.setattr(self.service, "_errors", set())
        self._patch.setattr(self.service, "_unregistered", threading.Event())
        self._patch.setattr(self.world.engine, "_current", None)
        self._patch.setattr(self.world.engine, "_versions", {})
        self._patch.setattr(self.world.engine, "_added_folders", frozenset())
        self._patch.setenv(self.world.engine.tools_extra.PYTHON_PATH_VARIABLE, "")
        self._patch.setenv("PATH", str(self.world.bin))

    def enter_container(self, inside: bool = True) -> None:
        import startup_env

        self._patch.setattr(startup_env, "in_container", lambda: inside)

    def restart(self) -> None:
        """A new process with the PATH of the computer goes through the start of ``lifespan``."""
        from fastapi import FastAPI

        self.settle()
        self._new_process()

        async def start():
            starting = self._main.lifespan(FastAPI())
            await starting.__aenter__()
            await starting.gen.aclose()         # no shutdown: other tests use the same managers

        asyncio.run(start())

    def refuse_system_paths(self, refused: bool = True) -> None:
        def refuse(*args):
            raise RuntimeError("the table is locked")

        for name, writer in self._path_writers.items():
            self._patch.setattr(self._paths, name, refuse if refused else writer)

    def refuse_provider_mark(self, refused: "str | None") -> None:
        """Noting a registered provider in ``installed.json`` fails ``before`` or ``after`` the file is written."""
        def update(root, tool, **fields):
            marks = fields.get(self.service.PROVIDER_MARK) is True
            if not marks or refused != "before":
                self._update_record(root, tool, **fields)
            if marks and refused:
                raise OSError("the disk is full")

        self._patch.setattr(self.world.engine, "_update_record", update)

    def end_unseen(self, *tools: str) -> str:
        """The id of an install that has ended a moment ago: nobody has read it and nothing is registered."""
        self.world.install(*tools)
        self.service._unregistered.set()
        return self.world.engine._current.id

    def when_an_ended_job_is_read(self, action) -> None:
        """Call ``action`` once, between reading an ended job and what the server does next."""
        read, actions = self.world.engine.get_install, [action]

        def get_install(data_dir, install_id):
            job = read(data_dir, install_id)
            if job["state"] != "running" and actions:
                actions.pop()()
            return job

        self._patch.setattr(self.world.engine, "get_install", get_install)

    def settle(self) -> None:
        """Wait until the thread that registers a finished install is gone."""
        for thread in threading.enumerate():
            if thread.name == self.service.FOLLOW_THREAD:
                thread.join(30)

    def close(self) -> None:
        self.world.server.gate.set()
        job = self.world.engine._current
        if job is not None and job.thread is not None:
            job.cancel.set()
            job.thread.join(20)
        self.settle()


@pytest.fixture
def tools_server(installer, app, store, monkeypatch):
    """A ``ToolsServer`` whose data folder is the one of ``installer``, with a home folder of its own."""
    monkeypatch.setenv("FLOWGATE_STORAGE_DIR", str(installer.data_dir))
    monkeypatch.setenv("HOME", str(installer.folder / "home"))
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        monkeypatch.delenv(name, raising=False)
    server = ToolsServer(installer, monkeypatch)
    try:
        yield server
    finally:
        server.close()
