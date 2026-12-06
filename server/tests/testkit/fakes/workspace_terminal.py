"""Stand-ins for the workspace/terminal tests: a pseudo-terminal that never starts a shell and a
``TerminalManager`` wired to it.

``terminal`` replaces the server's module-level terminal manager with one that opens ``FakePty`` objects,
reads a clock the test moves by hand and a card probe the test flips. Everything else (routes, tickets,
limits, the start folder, the start/end record) is the real server code. The original manager is put back
when the test ends.

``reopen_store`` is for the cleanup-snapshot tests: it replaces the bound ``FlowGateStore`` with a new one on the
same database, as after a server restart.
"""
from __future__ import annotations

import json
import queue
import threading
from typing import Any, Callable, Optional

import pytest


class FakePty:
    """A scripted shell: the test feeds its output and decides when and how it exits."""

    def __init__(self, argv, cwd, env, cols, rows):
        self.argv, self.cwd, self.env = list(argv), cwd, env
        self.size = (cols, rows)
        self.inputs: list[str] = []
        self.resizes: list[tuple[int, int]] = []
        self.children = False
        self.code: Optional[int] = None
        self.terminated = threading.Event()
        self.write_error: Optional[Exception] = None
        self._out: "queue.Queue[Optional[str]]" = queue.Queue()

    def read(self) -> Optional[str]:
        return self._out.get()

    def write(self, text: str) -> None:
        if self.write_error is not None:
            raise self.write_error
        self.inputs.append(text)
        if text.startswith("echo "):
            self._out.put(text[5:].rstrip("\r\n") + "\r\n")

    def resize(self, cols: int, rows: int) -> None:
        self.resizes.append((cols, rows))

    def has_children(self) -> bool:
        return self.children

    def exit_code(self) -> Optional[int]:
        return self.code

    def wait(self, timeout: float) -> Optional[int]:
        return self.code

    def terminate(self, grace: float = 0) -> None:
        self.terminated.set()
        self._out.put(None)

    def feed(self, text: str) -> None:
        """Shell output the relay will pass on."""
        self._out.put(text)

    def exit(self, code: Optional[int]) -> None:
        """The shell exits by itself."""
        self.code = code
        self._out.put(None)


class FakeMonotonicClock:
    """Seconds the manager reads instead of ``time.monotonic``."""

    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


class TerminalHarness:
    def __init__(self, sessions_module):
        self.sessions = sessions_module
        self.clock = FakeMonotonicClock()
        self.ptys: list[FakePty] = []
        self.records: list[tuple[str, str, Optional[str]]] = []
        self.card = False                       # what the card probe answers
        self.probe_error: Optional[Exception] = None
        self.start_error: Optional[Exception] = None
        self.terminate_error: Optional[Exception] = None
        self.before_open: Optional[Callable[[], None]] = None
        self.manager = sessions_module.TerminalManager(
            pty_factory=self._open, shell_argv=lambda: ["fake-shell"], clock=self.clock,
            card_probe=self._probe, recorder=self._record)
        self.manager.watch_interval = 0.02
        self.manager.card_poll = 0.0

    # -- the stand-ins the manager is built with -----------------------------------------

    def _open(self, argv, cwd, env, cols, rows) -> FakePty:
        if self.before_open is not None:
            self.before_open()
        if self.start_error is not None:
            raise self.start_error
        pty = FakePty(argv, cwd, env, cols, rows)
        if self.terminate_error is not None:
            error = self.terminate_error

            def failing_terminate(grace: float = 0) -> None:
                pty.terminated.set()
                raise error

            pty.terminate = failing_terminate
        self.ptys.append(pty)
        return pty

    def _probe(self, flow_id: str) -> bool:
        if self.probe_error is not None:
            raise self.probe_error
        return self.card

    def _record(self, event: str, session, reason: Optional[str] = None) -> None:
        self.records.append((event, session.session_id, reason))
        self.sessions.record_event(event, session, reason)      # the real record, into the real event log

    # -- driving a session ---------------------------------------------------------------

    def attach(self, user: dict, flow_id: str, cols: int = 80, rows: int = 24):
        """Create a session and redeem its ticket: ``(created, session)`` with the session ``attached``."""
        created = self.manager.create(user, flow_id, cols, rows)
        return created, self.manager.redeem(created["ticket"])

    def start(self, user: dict, flow_id: str, cols: int = 80, rows: int = 24):
        """Create, redeem and spawn: ``(created, session)`` with the session ``running``."""
        created, session = self.attach(user, flow_id, cols, rows)
        self.manager.spawn(session)
        return created, session

    def stored_events(self, project_id: str) -> list[dict]:
        """Terminal rows of the project's event log, oldest first, ``metadata`` decoded."""
        from flowgate.flow.workflow.repository import workflow_events

        rows = [row for row in workflow_events.list_by_project(project_id, limit=500)
                if str(row.get("event_type", "")).startswith("terminal_")]
        rows.sort(key=lambda row: row["id"])
        return [{**row, "metadata": json.loads(row["metadata"]) if isinstance(row["metadata"], str) else row["metadata"]}
                for row in rows]

    # -- the WebSocket ------------------------------------------------------------------

    def connect(self, client, ticket: str):
        """Open the terminal socket on the assembled app with ``client``'s transport."""
        return client.http.websocket_connect(client.url(f"/api/v1/terminal/ws?ticket={ticket}"))

    @staticmethod
    def until(ws, kind: str, limit: int = 200) -> tuple[dict, list[dict]]:
        """Read frames until one of ``kind``: ``(that frame, every frame read)``."""
        seen: list[dict] = []
        for _ in range(limit):
            frame = ws.receive_json()
            seen.append(frame)
            if frame["type"] == kind:
                return frame, seen
        raise AssertionError(f"no {kind!r} frame within {limit} frames: {seen[-5:]}")


@pytest.fixture
def terminal(store):
    """A ``TerminalHarness`` whose manager is the one the routes and the socket use during this test."""
    from flowgate.workspace.terminal import sessions

    harness = TerminalHarness(sessions)
    original = sessions.manager
    sessions.manager = harness.manager
    try:
        yield harness
    finally:
        harness.manager.shutdown()
        sessions.manager = original


@pytest.fixture
def reopen_store(store, monkeypatch):
    """``reopen()``: a new ``FlowGateStore`` on the same database replaces the bound one, as after a server restart."""
    from flowgate.infra.db import connection

    def reopen():
        fresh = connection.FlowGateStore()
        fresh._db = store._db
        monkeypatch.setattr(connection, "STORE", fresh)
        return fresh

    return reopen
