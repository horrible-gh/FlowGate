"""Stand-ins for the workspace/terminal tests: a pseudo-terminal that never starts a shell, a terminal holder that
keeps such shells in memory, and a ``TerminalManager`` wired to it.

``terminal`` replaces the server's module-level terminal manager with one that finds its shells in a ``FakeHolder``,
reads a clock the test moves by hand and a card probe the test flips. Everything else (routes, tickets,
limits, the start folder, the start/end record) is the real server code. ``restart_server`` puts a new manager on
the same holder. The original manager is put back when the test ends.

``reopen_store`` is for the cleanup-snapshot tests: it replaces the bound ``FlowGateStore`` with a new one on the
same database, as after a server restart.
"""
from __future__ import annotations

import json
import queue
import threading
from datetime import datetime, timezone
from typing import Callable, Optional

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


class FakeAttachment:
    """``holder_client.Attachment``: the frames of one shell for one connection."""

    def __init__(self, shell: "FakeShell"):
        self.shell = shell.row()
        self.over = False
        self._shell = shell
        self._frames: "queue.Queue[dict]" = queue.Queue()
        self.push({"type": "replay", "data": shell.recent})

    def push(self, frame: dict) -> None:
        self._frames.put(frame)

    def read(self, timeout: Optional[float] = None) -> Optional[dict]:
        if self.over:
            return None
        try:
            frame = self._frames.get(timeout=timeout)
        except queue.Empty:
            return None
        self.over = frame["type"] not in ("replay", "output")
        return frame

    def write(self, text: str) -> None:
        if self._shell.attachment is self:
            self._shell.pty.write(text)

    def resize(self, cols: int, rows: int) -> None:
        if self._shell.attachment is self:
            self._shell.cols, self._shell.rows = cols, rows
            self._shell.pty.resize(cols, rows)

    def detach(self) -> None:
        with self._shell.lock:
            if self._shell.attachment is self:
                self._shell.attachment = None
        self.push({"type": "detached"})


class FakeShell:
    def __init__(self, meta: dict, cols: int, rows: int, pty: FakePty):
        self.meta, self.cols, self.rows, self.pty = meta, cols, rows, pty
        self.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.recent = ""
        self.attachment: Optional[FakeAttachment] = None
        self.lock = threading.RLock()

    def row(self) -> dict:
        return {**self.meta, "cols": self.cols, "rows": self.rows, "started_at": self.started_at,
                "last_used_at": self.started_at, "running": self.pty.has_children(),
                "attached": self.attachment is not None}


class FakeHolder:
    """``HolderClient`` and the holder behind it: shells that stay when a manager goes away."""

    def __init__(self, open_pty: Callable[..., FakePty]):
        self.down = False                       # True: nobody answers
        self.lose_open_answer = False           # True: the next shell starts, but the answer does not arrive
        self.lose_attach = False                # True: the connection breaks when the next screen attaches
        self.lose_acknowledge = False           # True: the next acknowledgement does not arrive
        self.greeting = ""                      # what a new shell has written before anybody can attach
        self.live: dict[str, FakeShell] = {}
        self.records: dict[str, dict] = {}      # session_id -> end record with "acknowledged"
        self._open_pty = open_pty
        self._lock = threading.RLock()

    def _reach(self) -> None:
        from flowgate.workspace.terminal.holder_client import HolderError

        if self.down:
            raise HolderError("The terminal holder could not be started.")

    def open(self, *, session_id, user_id, flow_id, project_id, cwd, argv, env, cols, rows) -> dict:
        from flowgate.workspace.terminal.holder_client import HolderError

        self._reach()
        shell = FakeShell({"session_id": session_id, "user_id": user_id, "flow_id": flow_id,
                           "project_id": project_id, "cwd": cwd}, cols, rows,
                          self._open_pty(argv, cwd, env, cols, rows))
        shell.recent = self.greeting
        with self._lock:
            self.live[session_id] = shell
        threading.Thread(target=self._read, args=(shell,), daemon=True).start()
        if self.lose_open_answer:
            self.lose_open_answer = False
            raise HolderError("The terminal holder does not answer.")
        return shell.row()

    def _read(self, shell: FakeShell) -> None:
        while (chunk := shell.pty.read()) is not None:
            with shell.lock:
                shell.recent += chunk
                if shell.attachment is not None:
                    shell.attachment.push({"type": "output", "data": chunk})
        self.end(shell.meta["session_id"], "shell_exit")

    def end(self, session_id: str, reason: str) -> Optional[dict]:
        """The shell ends for ``reason``, once: recorded, and its connection is told."""
        with self._lock:
            shell = self.live.pop(session_id, None)
            if shell is not None:
                self.records[session_id] = {**shell.meta, "started_at": shell.started_at, "reason": reason,
                                            "exit_code": shell.pty.exit_code(), "acknowledged": False}
        if shell is not None:
            with shell.lock:
                if shell.attachment is not None:
                    shell.attachment.push({"type": "exit", "reason": reason, "code": shell.pty.exit_code()})
            shell.pty.terminate()
        return self.records.get(session_id)

    def shells(self) -> list[dict]:
        self._reach()
        with self._lock:
            return [shell.row() for shell in self.live.values()]

    def attach(self, session_id: str) -> FakeAttachment:
        from flowgate.workspace.terminal.holder_client import HolderError

        self._reach()
        if self.lose_attach:
            self.lose_attach = False
            raise HolderError("The terminal holder does not answer.")
        with self._lock:
            shell = self.live.get(session_id)
        if shell is None:
            raise HolderError("The session has no shell.", "not_found")
        with shell.lock:
            earlier, shell.attachment = shell.attachment, FakeAttachment(shell)
            if earlier is not None:
                earlier.push({"type": "moved"})
            return shell.attachment

    def close(self, session_id: str) -> Optional[dict]:
        self._reach()
        return self.end(session_id, "closed")

    def ended(self) -> list[dict]:
        self._reach()
        with self._lock:
            return [record for record in self.records.values() if not record["acknowledged"]]

    def acknowledge(self, session_ids: list[str]) -> None:
        from flowgate.workspace.terminal.holder_client import HolderError

        self._reach()
        if self.lose_acknowledge:
            self.lose_acknowledge = False
            raise HolderError("The terminal holder does not answer.")
        with self._lock:
            for session_id in session_ids:
                self.records[session_id] = {**self.records[session_id], "acknowledged": True}

    def end_record(self, session_id: str) -> Optional[dict]:
        self._reach()
        return self.records.get(session_id)

    def drop_connections(self) -> None:
        """Every connection to the holder breaks; the shells go on."""
        for shell in list(self.live.values()):
            with shell.lock:
                attachment, shell.attachment = shell.attachment, None
            if attachment is not None:
                attachment.push({"type": "lost"})

    def reboot(self) -> None:
        """The computer restarts: the shells are gone and the next holder knows why."""
        self.drop_connections()
        for session_id in list(self.live):
            self.end(session_id, "reboot")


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
        self.record_error: Optional[Exception] = None       # what writing to the event log raises
        self.before_open: Optional[Callable[[], None]] = None
        self.holder = FakeHolder(self._open)
        self.manager = self._new_manager()

    def _new_manager(self):
        manager = self.sessions.TerminalManager(
            holder_factory=lambda may_start: self.holder, shell_argv=lambda: ["fake-shell"], clock=self.clock,
            card_probe=self._probe, recorder=self._record)
        manager.watch_interval = 0.02
        manager.card_poll = 0.0
        return manager

    def restart_server(self, meanwhile: Optional[Callable[[], None]] = None) -> None:
        """The server stops, ``meanwhile`` happens, and a new one starts with an empty memory."""
        self.manager.shutdown()
        if meanwhile is not None:
            meanwhile()
        self.manager = self.sessions.manager = self._new_manager()

    # -- the stand-ins the manager is built with -----------------------------------------

    def _open(self, argv, cwd, env, cols, rows) -> FakePty:
        if self.before_open is not None:
            self.before_open()
        if self.start_error is not None:
            raise self.start_error
        pty = FakePty(argv, cwd, env, cols, rows)
        self.ptys.append(pty)
        return pty

    def _probe(self, flow_id: str) -> bool:
        if self.probe_error is not None:
            raise self.probe_error
        return self.card

    def _record(self, event: str, shell: dict, reason: Optional[str] = None) -> None:
        if self.record_error is not None:
            raise self.record_error
        if self.sessions.record_event(event, shell, reason):    # the real record, into the real event log
            self.records.append((event, shell["session_id"], reason))

    # -- driving a session ---------------------------------------------------------------

    def start(self, user: dict, flow_id: str, cols: int = 80, rows: int = 24, **fields):
        """Create, redeem and connect: ``(created, connection)`` with the shell running and attached."""
        created = self.manager.create(user, flow_id, cols, rows, **fields)
        conn = self.manager.redeem(created["ticket"])
        assert self.manager.connect(conn)
        return created, conn

    def open_count(self, user: dict) -> int:
        """How many of the person's three terminals are taken."""
        return self.manager.status(user, None)["active_sessions"]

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
        for pty in harness.ptys:
            pty.terminate()                     # ends the reading thread of the shell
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
