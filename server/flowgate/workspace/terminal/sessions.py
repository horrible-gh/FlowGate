"""Designer terminal sessions on the FlowGate server PC.

One session = one shell on a pseudo-terminal, owned by one administrator for one Flow (group). The terminal holder
(``holder.py``, a program of its own) keeps the shells, the list of them and how they ended. The server comes and
goes: this module keeps only the tickets and the current connections in memory, so the server runs one worker
(``FLOWGATE_WORKERS=1``).

Life of a session
-----------------
1. ``POST /terminal/sessions`` -> :meth:`TerminalManager.create` checks admin and gives a one-time ticket valid for
   30 seconds: for the live shell of this person and Flow, else for a new one, which counts towards the
   three-per-person limit from here on. A new shell starts in the group worktree, else the project branch checkout.
2. ``WS /terminal/ws?ticket=`` -> :func:`serve_websocket` redeems the ticket, starts the shell when it is new,
   attaches to it and relays input and output. Whoever attaches last has the shell; the earlier screen is told.
3. A closed socket, a server stop or a lost holder only detaches: the shell goes on, without a time limit.
4. The session ends with ``DELETE``, by the exit of its shell, or with the holder or the computer.

Keystrokes, commands and output are never recorded: only who, when, which folder and why it ended. Each start and end
is recorded once; one the event log does not have yet is recorded at the next contact with the holder.

The terminal is always available to administrators: there is no on/off setting (a
leftover ``terminal.enabled`` row in the DB is simply not read).
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional

import anyio
import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.workspace.terminal import pty as terminal_pty
from flowgate.workspace.terminal.holder_client import Attachment, HolderClient, HolderError

log = logging.getLogger("flowgate.terminal")
_e = tables.workflow_events.c

MAX_SESSIONS_PER_USER = 3
TICKET_TTL_SECONDS = 30
WATCH_INTERVAL_SECONDS = 1.0
CARD_POLL_SECONDS = 5.0
LOOK_TIMEOUT_SECONDS = 2.0          # how long a look at the shells may wait for a holder that hangs
REDRAW_PAUSE_SECONDS = 0.1          # how long a program may see the other size that makes it draw again
MAX_INPUT_CHARS = 1_000_000
MAX_DIMENSION = 1000

EXIT_REASONS = ("closed", "shell_exit", "error")
STARTED, ENDED = "terminal_session_started", "terminal_session_ended"


class TerminalError(Exception):
    def __init__(self, status: int, code: str, message: str, **details: Any):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details

    def body(self) -> dict:
        body: dict[str, Any] = {"ok": False, "error": {"code": self.code, "message": self.message,
                                                       "details": dict(self.details)}}
        body.update(self.details)
        return body


class ShellEnded(Exception):
    """The shell a ticket was given for does not live any more."""

    def __init__(self, reason: str, code: Optional[int]):
        super().__init__(reason)
        self.reason = reason
        self.code = code


def resolve_flow(flow_id: str) -> tuple[str, str]:
    """(project_id, start folder) for a Flow; the server decides, never the screen.

    Reuses the remote source tools' rule (``storage_paths.resolve_project_src_root``):
    the group's worktree when there is one, otherwise the project branch checkout.
    """
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.infra.storage import paths as storage_paths

    group = db_groups.get_by_id(flow_id)
    if not group or not group.get("project_id"):
        raise TerminalError(404, "terminal_flow_not_found", "Flow not found.", flow_id=flow_id)
    project_id = str(group["project_id"])
    root = storage_paths.resolve_project_src_root(project_id, "main", group_id=flow_id)
    if root is None or not root.is_dir():
        raise TerminalError(409, "terminal_cwd_unavailable",
                            "No working folder exists for this Flow on the server.", flow_id=flow_id)
    return project_id, str(root)


def flow_title(flow_id: str) -> str:
    """The name of a Flow; its id when it has none or is gone."""
    from flowgate.workspace.project.repository import groups as db_groups

    group = db_groups.get_by_id(flow_id) or {}
    return " ".join(str(group.get("title") or "").split()) or flow_id


def card_running(flow_id: str) -> bool:
    """Whether an AI card currently holds this group's run lease."""
    try:
        from flowgate.ai.invoke.repository import group_ai_leases

        return group_ai_leases.get_active(flow_id) is not None
    except Exception:  # noqa: BLE001 -- the banner is advisory; never fail the terminal on it
        return False


def record_event(event: str, shell: dict, reason: Optional[str] = None) -> bool:
    """Start/end record: who, when, which Flow and folder, and why it ended. False when the event log already has it.

    ``shell`` is a row of ``HolderClient.shells()`` or an end record. Raises when the event log cannot be used.
    """
    from flowgate.flow.workflow.repository import workflow_events
    from flowgate.infra.db.connection import get_store

    # The column is nullable and ``== None`` would match a stored NULL: a missing Flow matches no row.
    in_flow = sa.null() if shell["flow_id"] is None else _e.group_id == shell["flow_id"]
    stored = get_store()._fetch_one(sa.select(_e.id).where(
        in_flow, _e.event_type == event, _e.metadata.like(f'%"session_id": {json.dumps(shell["session_id"])}%')))
    if stored is not None:
        return False
    meta = {key: shell.get(key) for key in ("session_id", "flow_id", "cwd", "started_at")}
    if reason is not None:
        meta["reason"] = reason
        meta["exit_code"] = shell.get("exit_code")
    workflow_events.create({
        "event_type": event,
        "project_id": shell["project_id"],
        "group_id": shell["flow_id"],
        "actor_user_id": shell["user_id"],
        "metadata": json.dumps(meta, ensure_ascii=False, sort_keys=True),
    })
    log.info("terminal %s user=%s flow=%s cwd=%s session=%s reason=%s", event, shell["user_id"],
             shell["flow_id"], shell["cwd"], shell["session_id"], reason)
    return True


def reach_holder(may_start: bool) -> HolderClient:
    """The way to the holder of the server's storage folder. ``may_start=False`` only looks at one that runs."""
    from flowgate.infra.storage import paths as storage_paths

    root = storage_paths.get_storage_root()
    if may_start:
        return HolderClient(root)
    return HolderClient(root, start_timeout=LOOK_TIMEOUT_SECONDS, may_start=False)


def _unavailable(exc: HolderError) -> TerminalError:
    log.warning("terminal holder not available: %s", exc)
    return TerminalError(503, "terminal_unavailable", "The terminal is not available right now.")


@contextmanager
def _holder_needed() -> Iterator[None]:
    """Answer 503 when the holder cannot be reached."""
    try:
        yield
    except HolderError as exc:
        raise _unavailable(exc) from exc


@dataclass
class NewShell:
    """The place of a shell that has a ticket but has not started yet."""
    session_id: str
    user_id: str
    flow_id: str
    project_id: str
    cwd: str
    cols: int
    rows: int
    expires: float = 0.0
    closed: bool = False


@dataclass
class Ticket:
    session_id: str
    flow_id: str
    client_id: Optional[str]
    take_over: bool
    expires: float
    new: Optional[NewShell]


class Connection:
    """One screen on one shell."""

    def __init__(self, ticket: Ticket, turn: threading.Lock, number: int):
        self.session_id = ticket.session_id
        self.flow_id = ticket.flow_id
        self.client_id = ticket.client_id
        self.take_over = ticket.take_over
        self.new = ticket.new
        self.turn = turn                    # one connection of a session at a time starts or attaches
        self.number = number                # a later one has a higher number
        self.fresh = False                  # it started the shell: nobody has seen any output yet
        self.attachment: Optional[Attachment] = None
        self.released = False
        self._size_lock = threading.Lock()
        self._size: Optional[tuple[int, int]] = None    # what the shell gets back after the other size
        self._detached = False

    def is_other_screen(self, client_id: Optional[str]) -> bool:
        return client_id is None or self.client_id != client_id

    def show_other_size(self, cols: int, rows: int) -> None:
        """Give the shell another size than this one, until ``resize`` or ``detach``."""
        with self._size_lock:
            if not self._detached:
                self._size = (cols, rows)
                self.attachment.resize(cols, rows - 1 if rows > 1 else rows + 1)

    def resize(self, cols: int, rows: int) -> None:
        if self._size is None:              # without the lock: a holder that hangs must not hold up ``detach``
            self.attachment.resize(cols, rows)
            return
        with self._size_lock:
            self._size = None
            self.attachment.resize(cols, rows)

    def detach(self) -> None:
        """Let go of the shell, with the size it had."""
        with self._size_lock:
            if self._detached:
                return
            self._detached = True
            if self.attachment is None:
                return
            if self._size is not None:
                self.attachment.resize(*self._size)
            self.attachment.detach()


class TerminalManager:
    def __init__(
        self,
        *,
        holder_factory: Callable[[bool], Any] = reach_holder,
        shell_argv: Optional[Callable[[], list[str]]] = None,
        clock: Callable[[], float] = time.monotonic,
        flow_resolver: Optional[Callable[[str], tuple[str, str]]] = None,
        card_probe: Optional[Callable[[str], bool]] = None,
        recorder: Optional[Callable[..., None]] = None,
    ):
        self.holder_factory = holder_factory
        self.shell_argv = shell_argv or terminal_pty.default_shell_argv
        self.clock = clock
        self.flow_resolver = flow_resolver or resolve_flow
        self.card_probe = card_probe or card_running
        self.recorder = recorder or record_event
        self.max_sessions = MAX_SESSIONS_PER_USER
        self.ticket_ttl = TICKET_TTL_SECONDS
        self.watch_interval = WATCH_INTERVAL_SECONDS
        self.card_poll = CARD_POLL_SECONDS
        self.redraw_pause = REDRAW_PAUSE_SECONDS
        self._lock = threading.RLock()      # never held during a call to the holder
        self._holders: dict[bool, Any] = {}
        self._tickets: dict[str, Ticket] = {}
        self._new: dict[str, NewShell] = {}
        self._started = 0                   # how many places became shells
        self._redeemed = 0
        self._open: set[Connection] = set()             # from the ticket on, until released or taken over
        self._connections: dict[str, Connection] = {}   # the one that is attached to each shell
        self._turns: dict[str, threading.Lock] = {}
        self._record_lock = threading.Lock()            # one thread at a time looks and records
        self._recorded: set[tuple[str, str]] = set()    # (event, session_id) known to be in the event log
        self._look_lock = threading.Lock()
        self._running: set[str] = set()
        self._look_again = 0.0

    # -- the holder ------------------------------------------------------------------

    def _holder(self, may_start: bool = True) -> Any:
        with self._lock:
            if may_start not in self._holders:
                self._holders[may_start] = self.holder_factory(may_start)
            return self._holders[may_start]

    def _shells(self, user_id: str, may_start: bool = True) -> list[dict]:
        """The live shells of one person. ``HolderError`` when the holder cannot be reached."""
        holder = self._holder(may_start)
        self.record_ends(holder)
        shells = holder.shells()
        with self._lock:
            for shell in shells:
                self._became_shell(shell["session_id"])
        for shell in shells:                # the answer to a start may have been lost, or its record
            self._record(STARTED, shell)
        return [shell for shell in shells if shell["user_id"] == user_id]

    def record_ends(self, holder: Any = None) -> None:
        """Record every end the holder has not been told is recorded, and tell it which ones are now."""
        holder = holder or self._holder()
        records = holder.ended()
        with self._lock:
            for record in records:
                self._became_shell(record["session_id"])
                self._turns.pop(record["session_id"], None)
        stored = [record["session_id"] for record in records
                  if self._record(STARTED, record) and self._record(ENDED, record, record["reason"])]
        if stored:
            holder.acknowledge(stored)
            with self._record_lock:
                self._recorded.difference_update((event, known) for event in (STARTED, ENDED) for known in stored)

    def _record(self, event: str, shell: dict, reason: Optional[str] = None) -> bool:
        """Whether the event log has the start or end of a shell, after recording it when it had not."""
        key = (event, shell["session_id"])
        with self._record_lock:
            if key not in self._recorded:
                try:
                    self.recorder(event, shell, reason)
                except Exception:  # noqa: BLE001 -- never keeps a shell alive or blocks one; tried again later
                    log.warning("terminal %s record failed for session %s", *key, exc_info=True)
                    return False
                self._recorded.add(key)
        return True

    def _became_shell(self, session_id: str) -> None:
        """The holder has or had a shell for this place (the caller has the lock)."""
        if self._new.pop(session_id, None) is not None:
            self._started += 1

    def running(self, session_id: str) -> bool:
        """Whether a program runs in the shell. All connections share one look per interval."""
        with self._look_lock:
            if time.monotonic() >= self._look_again:
                shells = self._holder(may_start=False).shells()
                self._running = {shell["session_id"] for shell in shells if shell["running"]}
                self._look_again = time.monotonic() + self.watch_interval / 2
            return session_id in self._running

    # -- queries ---------------------------------------------------------------------

    def _own(self, user_id: str, shells: list[dict]) -> dict[str, dict]:
        """``{session_id: {flow_id, cwd, new}}``: the shells and the places of one person (the caller has the lock)."""
        own = {new.session_id: {"flow_id": new.flow_id, "cwd": new.cwd, "new": new}
               for new in self._new.values() if new.user_id == user_id}
        own.update({shell["session_id"]: {"flow_id": shell["flow_id"], "cwd": shell["cwd"], "new": None}
                    for shell in shells})
        return own

    def status(self, user: dict, flow_id: Optional[str]) -> dict:
        is_admin = bool(user.get("is_admin"))
        reason = None if is_admin else "not_admin"
        active, flow_session = 0, None
        if is_admin:
            self.reap_expired()
            user_id = str(user.get("user_id") or "")
            with self._lock:                # before the shells: a place may become a shell meanwhile
                own = self._own(user_id, [])
            try:
                shells = self._shells(user_id, may_start=False)
            except HolderError:             # none runs or answers; opening a terminal says so
                shells = []
            flows = {**{session_id: entry["flow_id"] for session_id, entry in own.items()},
                     **{shell["session_id"]: shell["flow_id"] for shell in shells}}
            active = len(flows)
            if flow_id:
                flow_session = next((session_id for session_id, flow in flows.items() if flow == flow_id), None)
        return {
            "enabled": True,            # kept for older screens; the terminal has no off switch
            "allowed": reason is None,
            "reason": reason,
            "max_sessions": self.max_sessions,
            "active_sessions": active,
            "flow_session_id": flow_session,
        }

    def sessions(self, user: dict) -> dict:
        """The caller's own live shells."""
        user_id = self._gate(user)
        with _holder_needed():
            shells = self._shells(user_id)
        return {"max_sessions": self.max_sessions, "sessions": [
            {"session_id": shell["session_id"], "flow_id": shell["flow_id"], "flow_name": flow_title(shell["flow_id"]),
             "busy": bool(shell["running"]), "attached": bool(shell["attached"]),
             "last_used_at": shell["last_used_at"]} for shell in shells]}

    # -- create / close --------------------------------------------------------------

    def _gate(self, user: dict) -> str:
        user_id = str(user.get("user_id") or "")
        if not user.get("is_admin") or not user_id:
            raise TerminalError(403, "terminal_not_admin", "Administrator access required.")
        return user_id

    def create(self, user: dict, flow_id: str, cols: int, rows: int, *, client_id: Optional[str] = None,
               take_over: bool = True, session_id: Optional[str] = None) -> dict:
        """A ticket for the person's shell of this Flow (``resumed``) or, without one, for a new shell.

        ``session_id`` asks for that shell only: a new one never takes its place.
        """
        user_id = self._gate(user)
        flow_id = str(flow_id or "").strip()
        if not flow_id:
            raise TerminalError(422, "terminal_invalid_request", "flow_id is required.")
        self.reap_expired()
        start: Optional[tuple[str, str]] = None
        while True:
            with self._lock:
                started = self._started
            with _holder_needed():
                shells = self._shells(user_id)
            with self._lock:
                if started != self._started:        # a place became a shell: it may be missing in both
                    continue
                own = self._own(user_id, shells)
                found = next((known for known, entry in own.items()
                              if entry["flow_id"] == flow_id and session_id in (None, known)), None)
                if found is not None:
                    if not take_over and self._in_use(found, client_id):
                        raise TerminalError(409, "terminal_session_in_use", "The terminal is open on another screen.")
                    return self._issue(found, own[found], client_id, take_over)
                if session_id is None:
                    if len(own) >= self.max_sessions:
                        raise TerminalError(409, "terminal_session_limit",
                                            f"Up to {self.max_sessions} terminals can be open at once.",
                                            max_sessions=self.max_sessions)
                    if start is not None:
                        new = NewShell("ts_" + uuid.uuid4().hex, user_id, flow_id, *start,
                                       cols=_dimension(cols, 80), rows=_dimension(rows, 24))
                        self._new[new.session_id] = new
                        return self._issue(new.session_id, {"flow_id": flow_id, "cwd": new.cwd, "new": new},
                                           client_id, take_over)
            if session_id is not None:
                raise self._ended(user_id, session_id)
            start = self.flow_resolver(flow_id)     # DB/filesystem: outside the lock, then look again

    def _in_use(self, session_id: str, client_id: Optional[str]) -> bool:
        """Whether another screen than ``client_id`` is connected or about to be (the caller has the lock)."""
        return any(conn.session_id == session_id and conn.is_other_screen(client_id) for conn in self._open)

    def _issue(self, session_id: str, entry: dict, client_id: Optional[str], take_over: bool) -> dict:
        """A new ticket (the caller has the lock). Several may be out for one session."""
        ticket, new = secrets.token_urlsafe(32), entry["new"]
        expires = self.clock() + self.ticket_ttl
        if new is not None:
            new.expires = expires
        self._tickets[ticket] = Ticket(session_id, entry["flow_id"], client_id, take_over, expires, new)
        return {"session_id": session_id, "cwd": entry["cwd"], "ticket": ticket,
                "ticket_expires_in": self.ticket_ttl, "resumed": new is None}

    def _ended(self, user_id: str, session_id: str) -> TerminalError:
        with _holder_needed():
            record = self._holder().end_record(session_id)
        if record is None or record["user_id"] != user_id:
            record = {"reason": "error", "exit_code": None}
        return TerminalError(409, "terminal_session_ended", "The terminal has ended.",
                             reason=record["reason"], exit_code=record["exit_code"])

    def close(self, user: dict, session_id: str) -> None:
        """End a shell of the caller and everything below it, or give up its place when it has not started."""
        user_id = self._gate(user)
        with self._lock:
            new = self._new.get(session_id)
            given_up = new is not None and new.user_id == user_id
            if given_up:
                self._give_up(new)
        try:
            lives = any(shell["session_id"] == session_id for shell in self._shells(user_id))
            if lives:
                self._holder().close(session_id)
                self.record_ends()
        except HolderError as exc:
            if not given_up:
                raise _unavailable(exc) from exc
            return
        if not (lives or given_up):
            raise TerminalError(404, "terminal_session_not_found", "Terminal session not found.")

    def _give_up(self, new: NewShell) -> None:
        """Free the place of a shell that has not started (the caller has the lock)."""
        new.closed = True                   # a start that is under way ends the shell again
        self._new.pop(new.session_id, None)
        self._turns.pop(new.session_id, None)
        for ticket, entry in list(self._tickets.items()):
            if entry.new is new:
                del self._tickets[ticket]

    # -- tickets and connections -----------------------------------------------------

    def redeem(self, ticket: str) -> Optional[Connection]:
        """The connection a ticket opens, consuming the ticket. None when unknown/expired/used.

        A screen that has the shell keeps it until ``connect`` has attached the new one.
        """
        with self._lock:
            entry = self._tickets.pop(ticket, None)
            if entry is None or self.clock() > entry.expires:
                return None
            self._redeemed += 1
            conn = Connection(entry, self._turns.setdefault(entry.session_id, threading.Lock()), self._redeemed)
            self._open.add(conn)
            return conn

    def _is_starting(self, new: NewShell) -> bool:
        """Whether a used ticket is about to start the shell, however long that takes (the caller has the lock)."""
        turn = self._turns.get(new.session_id)
        return (turn is not None and turn.locked()) or any(conn.new is new for conn in self._open)

    def reap_expired(self) -> None:
        """Forget tickets nobody used, and free the places they kept. A shell that lives or starts is not touched."""
        now = self.clock()
        with self._lock:
            for ticket, entry in list(self._tickets.items()):
                if now > entry.expires:
                    del self._tickets[ticket]
            for new in list(self._new.values()):
                if now > new.expires and not self._is_starting(new):
                    self._give_up(new)

    def connect(self, conn: Connection) -> bool:
        """Start the shell when it is new and attach to it (blocking; run off the event loop).

        False when another screen has the shell. ``ShellEnded`` when it does not live any more, ``PtyError`` when it
        does not start, ``HolderError`` when the holder cannot be reached (``internal``: it could not start the shell).
        """
        with conn.turn:
            with self._lock:
                if conn.released:           # the socket is gone, or the server stops
                    raise HolderError("The connection was given up.")
                # Another screen may have come since the ticket was given. It keeps the shell when it used its own
                # ticket later than this one, or when this one must not take over.
                current = self._connections.get(conn.session_id)
                if current is not None:
                    allowed = conn.take_over or not current.is_other_screen(conn.client_id)
                    if current.number > conn.number or not allowed:
                        return False
                if conn.new is not None and conn.new.closed:
                    raise ShellEnded("closed", None)
                start = conn.new is not None and conn.session_id in self._new
            holder = self._holder()
            if start:
                self._start(holder, conn.new)
                conn.fresh = True
            try:
                attachment = holder.attach(conn.session_id)
            except HolderError as exc:
                if exc.code != "not_found":
                    raise
                record = holder.end_record(conn.session_id) or {"reason": "error", "exit_code": None}
                self.record_ends(holder)
                raise ShellEnded(record["reason"], record["exit_code"]) from exc
            with self._lock:
                conn.attachment = attachment
                released = conn.released
                if not released:
                    self._open.discard(self._connections.get(conn.session_id))
                    self._connections[conn.session_id] = conn
        if released:                        # meanwhile: the relay finds a connection that is gone
            attachment.detach()
        return True

    def _start(self, holder: Any, new: NewShell) -> None:
        try:
            shell = holder.open(session_id=new.session_id, user_id=new.user_id, flow_id=new.flow_id,
                                project_id=new.project_id, cwd=new.cwd, argv=list(self.shell_argv()),
                                env=terminal_pty.shell_env(), cols=new.cols, rows=new.rows)
        except (terminal_pty.PtyError, HolderError) as exc:
            # Without an answer from the holder the place stays until it expires: the screen connects again.
            if isinstance(exc, terminal_pty.PtyError) or exc.code == "internal":
                with self._lock:
                    self._give_up(new)
            raise
        self._record(STARTED, shell)
        with self._lock:
            self._became_shell(new.session_id)
        if new.closed:                      # closed while starting: do not leak the shell
            holder.close(new.session_id)

    def release(self, conn: Connection) -> None:
        """Let go of the shell; it goes on."""
        with self._lock:
            if conn.new is not None and not conn.released:
                conn.new.expires = self.clock() + self.ticket_ttl       # when it did not start: time to come back
            conn.released = True
            self._open.discard(conn)
            if self._connections.get(conn.session_id) is conn:
                del self._connections[conn.session_id]
        conn.detach()

    def shutdown(self) -> None:
        """Server stop: only the connections to the holder end. The shells stay with it."""
        with self._lock:
            connections = list(self._open)
        for conn in connections:
            self.release(conn)


def _dimension(value: Any, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(MAX_DIMENSION, number))


manager = TerminalManager()


# -- WebSocket relay ------------------------------------------------------------------


def _exit_frame(reason: str, code: Optional[int], message: Optional[str] = None) -> dict:
    frame: dict[str, Any] = {"type": "exit", "reason": reason if reason in EXIT_REASONS else "error", "code": code}
    if message:
        frame["message"] = message
    return frame


async def serve_websocket(websocket, ticket: str, mgr: Optional[TerminalManager] = None) -> None:
    """Relay one terminal WebSocket (the frame shapes agreed with the screen card).

    ``exit`` is sent only when the shell has ended and ``detached`` only when another screen has it. A socket that
    closes without either lost its connection: the shell lives and the screen connects again.
    """
    mgr = mgr or manager
    conn = mgr.redeem(ticket)
    if conn is None:
        await websocket.close(code=1008)
        return
    try:
        await websocket.accept()
        send_lock = asyncio.Lock()

        async def send(frame: dict) -> None:
            async with send_lock:
                await websocket.send_text(json.dumps(frame, ensure_ascii=False))

        last = await _connect(conn, mgr)
        if conn.attachment is not None and last is None:
            last = await _relay(websocket, send, conn, mgr)
        try:
            if last is not None:
                await send(last)
            await websocket.close(code=1011 if last is None else 1000)
        except Exception:  # noqa: BLE001 -- the socket may already be gone
            pass
    finally:
        mgr.release(conn)


async def _connect(conn: Connection, mgr: TerminalManager) -> Optional[dict]:
    """Attach ``conn``. Returns the frame that ends the socket at once; None when attached or the holder is lost."""
    try:
        attached = await anyio.to_thread.run_sync(mgr.connect, conn)
    except ShellEnded as exc:
        return _exit_frame(exc.reason, exc.code)
    except terminal_pty.PtyError as exc:
        # e.g. pywinpty missing on Windows: a start failure with the fix, never a crash.
        log.warning("terminal session %s: shell start failed: %s", conn.session_id, exc)
        return _exit_frame("error", None, str(exc))
    except HolderError as exc:
        log.warning("terminal session %s: not connected: %s", conn.session_id, exc)
        return _exit_frame("error", None) if exc.code == "internal" else None
    return None if attached else {"type": "detached"}


async def _relay(websocket, send, conn: Connection, mgr: TerminalManager) -> Optional[dict]:
    """Pass frames both ways until one side ends. Returns the last frame for the screen; None when there is none."""
    loop = asyncio.get_running_loop()
    attachment = conn.attachment
    replayed = asyncio.Event()
    over: asyncio.Future = loop.create_future()

    def finish(frame: Optional[dict]) -> None:
        if not over.done():
            over.set_result(frame)

    def reader() -> None:                                       # worker thread
        last = None
        try:
            while True:
                frame = attachment.read()
                kind = frame["type"] if frame is not None else None
                if kind not in ("replay", "output"):
                    break
                early = frame["data"] if kind == "replay" and conn.fresh else ""
                if early:                                       # a new shell has nothing to replay: this is output
                    frame = {"type": "replay", "data": ""}
                # back-pressure: the next read waits for this send
                asyncio.run_coroutine_threadsafe(send(frame), loop).result()
                if early:
                    asyncio.run_coroutine_threadsafe(send({"type": "output", "data": early}), loop).result()
                if kind == "replay":
                    loop.call_soon_threadsafe(replayed.set)
            if kind == "exit":
                last = _exit_frame(frame["reason"], frame["code"])
            elif kind == "moved":
                last = {"type": "detached"}
        except Exception:  # noqa: BLE001 -- socket gone; the receive side lets go of the shell
            pass
        try:
            loop.call_soon_threadsafe(finish, last)
        except RuntimeError:                                    # the server stops: no loop any more
            pass
        conn.detach()
        while attachment.read() is not None:                    # the reading side closes the connection
            pass
        if last is not None and last["type"] == "exit":
            try:
                mgr.record_ends()
            except HolderError:                                 # recorded at the next contact
                pass

    async def receive() -> None:
        first_size = (attachment.shell["cols"], attachment.shell["rows"])
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                return
            raw = message.get("text")
            if raw is None and message.get("bytes") is not None:
                raw = message["bytes"].decode("utf-8", "replace")
            frame = _parse_frame(raw)
            if frame is None:
                continue
            if frame["type"] == "input":
                await anyio.to_thread.run_sync(attachment.write, frame["data"])
            elif frame["type"] == "resize":
                cols, rows = frame["cols"], frame["rows"]
                if first_size == (cols, rows):
                    # The same size again is no signal for the program: another one for a moment is.
                    await anyio.to_thread.run_sync(conn.show_other_size, cols, rows)
                    await asyncio.sleep(mgr.redraw_pause)
                first_size = None
                await anyio.to_thread.run_sync(conn.resize, cols, rows)

    async def watch() -> None:
        await replayed.wait()                                   # the replay is the first frame
        busy = False
        card = bool(await anyio.to_thread.run_sync(mgr.card_probe, conn.flow_id))
        await send({"type": "card_running", "value": card})
        last_card_poll = mgr.clock()
        while True:
            await asyncio.sleep(mgr.watch_interval)
            try:
                now_busy = await anyio.to_thread.run_sync(mgr.running, conn.session_id)
            except HolderError:                                 # the reader notices a lost connection
                now_busy = busy
            if now_busy != busy:
                busy = now_busy
                await send({"type": "busy", "value": busy})
            if mgr.clock() - last_card_poll >= mgr.card_poll:
                last_card_poll = mgr.clock()
                now_card = bool(await anyio.to_thread.run_sync(mgr.card_probe, conn.flow_id))
                if now_card != card:
                    card = now_card
                    await send({"type": "card_running", "value": card})

    threading.Thread(target=reader, name=f"terminal-{conn.session_id}", daemon=True).start()
    tasks = [asyncio.ensure_future(receive()), asyncio.ensure_future(watch())]
    try:
        await asyncio.wait({over, *tasks}, return_when=asyncio.FIRST_COMPLETED)
        if over.done():
            return over.result()
        failure = next((task.exception() for task in tasks if task.done() and task.exception()), None)
        if failure is not None:
            log.warning("terminal session %s: relay failed", conn.session_id, exc_info=failure)
        return None
    finally:
        over.cancel()
        for task in tasks:
            task.cancel()
        with anyio.CancelScope(shield=True):
            await asyncio.gather(*tasks, return_exceptions=True)
            await anyio.to_thread.run_sync(conn.detach)         # it may write to the holder: not on the event loop


def _parse_frame(raw: Optional[str]) -> Optional[dict]:
    if not raw:
        return None
    try:
        frame = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(frame, dict):
        return None
    kind = frame.get("type")
    if kind == "input":
        data = frame.get("data")
        if not isinstance(data, str) or not data:
            return None
        return {"type": "input", "data": data[:MAX_INPUT_CHARS]}
    if kind == "resize":
        cols, rows = frame.get("cols"), frame.get("rows")
        if not (isinstance(cols, int) and isinstance(rows, int)) or isinstance(cols, bool) or isinstance(rows, bool):
            return None
        if not (1 <= cols <= MAX_DIMENSION and 1 <= rows <= MAX_DIMENSION):
            return None
        return {"type": "resize", "cols": cols, "rows": rows}
    return None
