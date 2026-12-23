"""The server's side of the terminal holder (``holder.py``): find or start it, open shells, attach to them.

``HolderClient`` is safe to use from several threads: every request has a connection of its own. All calls block;
never make one on the event loop. A call starts the holder when none runs and raises ``HolderError`` when that does
not work within ``start_timeout`` seconds. With ``may_start=False`` it only uses a holder that runs.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from concurrent.futures import Future
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, answer_challenge, deliver_challenge
from pathlib import Path
from typing import Optional

from flowgate.workspace.terminal import pty as terminal_pty
from flowgate.workspace.terminal.holder import PROTOCOL, Channel, HolderFiles, configured_storage

START_TIMEOUT_SECONDS = 15.0
REQUEST_TIMEOUT_SECONDS = 30.0
IDLE_EXIT_SECONDS = 60.0
START_AGAIN_SECONDS = 3.0
# The links ``systemctl enable`` makes for the holder's unit: system service, user service.
SERVICE_LINKS = ("/etc/systemd/system/multi-user.target.wants/flowgate-terminal.service",
                 "~/.config/systemd/user/default.target.wants/flowgate-terminal.service")
_SYSTEMD_RUNS = "/run/systemd/system"
_POLL_SECONDS = 0.05
_SERVER_ROOT = Path(__file__).resolve().parents[3]


class HolderError(Exception):
    """The holder cannot be reached or refused the request (``code``)."""

    def __init__(self, message: str, code: str = "unavailable"):
        super().__init__(message)
        self.code = code


class Attachment:
    """This server's hold on one shell. One thread reads; any thread may write, resize or detach."""

    def __init__(self, channel: Channel, shell: dict):
        self.shell = shell
        self.over = False
        self._channel = channel
        self._detached = False

    def read(self, timeout: Optional[float] = None) -> Optional[dict]:
        """The next frame. The first is ``{"type": "replay", "data": ...}``: all the recent output, once, also when it
        is empty. What the shell writes after that comes as ``{"type": "output", "data": ...}``.

        The last frame is ``exit`` (``reason``, ``code``), ``moved`` (another connection took the shell over),
        ``detached`` or ``lost`` (the connection broke, or this side read too slowly: attach again). Only these two
        can come without a replay before them. None when ``timeout`` passes first, and after the last frame.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.over:
            step = 1.0 if deadline is None else max(0.0, min(1.0, deadline - time.monotonic()))
            try:
                frame = self._channel.receive(step)
            except (EOFError, OSError, ValueError):
                return self._end({"type": "detached" if self._detached else "lost"})
            if frame is not None:
                return frame if frame.get("type") in ("replay", "output") else self._end(frame)
            if deadline is not None and time.monotonic() >= deadline:
                return None
        return None

    def _end(self, frame: dict) -> dict:
        self.over = True
        self._channel.close()
        return frame

    def write(self, text: str) -> None:
        self._send({"op": "input", "data": text})

    def resize(self, cols: int, rows: int) -> None:
        self._send({"op": "resize", "cols": cols, "rows": rows})

    def _send(self, message: dict) -> None:
        try:
            self._channel.send(message)
        except (OSError, ValueError):       # ``read`` reports the broken connection
            pass

    def detach(self) -> None:
        """Let go of the shell; it goes on."""
        self._detached = True
        self._channel.sever()


class HolderClient:
    def __init__(self, storage_dir: "str | os.PathLike", *, idle_exit: float = IDLE_EXIT_SECONDS,
                 start_timeout: float = START_TIMEOUT_SECONDS, may_start: bool = True):
        self.files = HolderFiles(storage_dir)
        self.idle_exit = idle_exit
        self.start_timeout = start_timeout
        self.may_start = may_start
        self.service_links = SERVICE_LINKS if os.path.isdir(_SYSTEMD_RUNS) else ()
        self._start_lock = threading.Lock()
        self._start_after = 0.0

    # -- requests --------------------------------------------------------------------

    def connect(self) -> int:
        """Make sure a holder of this protocol version runs. Returns its process id."""
        channel, pid = self._connect()
        channel.close()
        return pid

    def open(self, *, session_id: str, user_id: str, flow_id: str, project_id: str, cwd: str, argv: list[str],
             env: dict, cols: int, rows: int) -> dict:
        """Start a shell and return its row of ``shells()``. ``env`` comes from ``pty.shell_env()``.

        ``PtyError`` with the reason when the shell does not start.
        """
        session = {"session_id": session_id, "user_id": user_id, "flow_id": flow_id, "project_id": project_id,
                   "cwd": cwd}
        return self._request({"op": "open", "session": session, "argv": argv, "env": env, "cols": cols,
                              "rows": rows})["shell"]

    def shells(self) -> list[dict]:
        """The live shells: who, where, size, ``pid``, start and last use, ``running`` (a program runs in it),
        ``attached`` (a connection has it)."""
        return self._request({"op": "list"})["shells"]

    def attach(self, session_id: str) -> Attachment:
        """Take the shell over. ``HolderError`` with code ``not_found`` when it does not live any more."""
        channel, reply = self._exchange({"op": "attach", "session_id": session_id})
        return Attachment(channel, reply["shell"])

    def close(self, session_id: str) -> Optional[dict]:
        """End a shell and everything below it. Returns its end record; None when it has no shell."""
        return self._request({"op": "close", "session_id": session_id})["record"]

    def ended(self) -> list[dict]:
        """End records (``reason``, ``exit_code``, ``ended_at``) that are not acknowledged yet, oldest first."""
        return self._request({"op": "ended"})["records"]

    def acknowledge(self, session_ids: list[str]) -> None:
        self._request({"op": "acknowledge", "session_ids": list(session_ids)})

    def end_record(self, session_id: str) -> Optional[dict]:
        """How one shell ended; None when it lives or is not known (any more)."""
        return self._request({"op": "end_record", "session_id": session_id})["record"]

    def stop_holder(self) -> None:
        """End the holder and its shells (recorded as ``error``) and wait for that. Nothing to do when none runs."""
        deadline = time.monotonic() + self.start_timeout
        found = self._reach(deadline)
        if found is not None:
            self._shut_down(found[0], deadline)

    def _request(self, message: dict) -> dict:
        channel, reply = self._exchange(message)
        channel.close()
        return reply

    def _exchange(self, message: dict) -> tuple[Channel, dict]:
        """Send one request. A holder that goes away meanwhile took its shells with it, so asking again is safe."""
        for _attempt in range(3):
            channel, _pid = self._connect()
            try:
                channel.send(message)
                reply = channel.receive(REQUEST_TIMEOUT_SECONDS)
            except (EOFError, OSError, ValueError):
                channel.close()
                continue
            if reply is not None and reply.get("ok"):
                return channel, reply
            channel.close()
            if reply is None:
                raise HolderError("The terminal holder does not answer.")
            if reply.get("error") == "pty":
                raise terminal_pty.PtyError(reply.get("message") or "shell start failed")
            if reply.get("error") != "stopping":
                raise HolderError(reply.get("message") or "The terminal holder refused the request.",
                                  str(reply.get("error")))
            time.sleep(_POLL_SECONDS)
        raise HolderError("The terminal holder stopped during the request.")

    # -- finding and starting the holder ---------------------------------------------

    def _connect(self) -> tuple[Channel, int]:
        deadline = time.monotonic() + self.start_timeout
        while True:
            found = self._reach(deadline)
            if found is not None:
                channel, hello = found
                if hello.get("protocol") == PROTOCOL:
                    with self._start_lock:
                        self._start_after = 0.0
                    return channel, int(hello["pid"])
                if self.may_start:
                    self._shut_down(channel, deadline)
                else:
                    channel.close()
            if not self.may_start:
                raise HolderError("No terminal holder of this version runs.")
            if time.monotonic() >= deadline:
                raise HolderError("The terminal holder could not be started.")
            if found is None:
                self._start_when_due(deadline)
                time.sleep(_POLL_SECONDS)

    def _reach(self, deadline: float) -> Optional[tuple[Channel, dict]]:
        """An authenticated connection and the holder's hello; None when no holder answers."""
        try:
            key = self.files.key.read_bytes()
            conn = self._dial(deadline)
        except OSError:
            return None
        channel = Channel(conn)
        guard = threading.Timer(max(0.1, deadline - time.monotonic()), channel.sever)   # a holder that hangs
        guard.daemon = True
        guard.start()
        try:
            answer_challenge(conn, key)
            deliver_challenge(conn, key)
            channel.send({"op": "hello", "protocol": PROTOCOL})
            return channel, channel.receive()
        except AuthenticationError as exc:
            channel.close()
            raise HolderError("The terminal holder refused the key.", "refused") from exc
        except (EOFError, OSError, ValueError):
            channel.close()
            return None
        finally:
            guard.cancel()

    def _dial(self, deadline: float):
        """A connection, not authenticated yet; OSError when there is no holder or ``deadline`` passes.

        ``Client`` has no time limit of its own choice: it waits while no pipe is free or the queue of the socket is
        full. It runs in a thread, which closes a connection that comes too late.
        """
        dialled: Future = Future()

        def dial() -> None:
            conn = failure = None
            try:
                with self.files.address() as address:
                    conn = Client(address, family=self.files.family)
            except Exception as exc:  # noqa: BLE001 -- raised again where the result is read
                failure = exc
            if not dialled.set_running_or_notify_cancel():
                if conn is not None:
                    conn.close()
            elif failure is not None:
                dialled.set_exception(failure)
            else:
                dialled.set_result(conn)

        threading.Thread(target=dial, name="holder-dial", daemon=True).start()
        try:
            return dialled.result(max(0.0, deadline - time.monotonic()))
        except TimeoutError:
            if dialled.cancel():
                raise
            return dialled.result()         # it came at the last moment

    @staticmethod
    def _shut_down(channel: Channel, deadline: float) -> None:
        try:
            channel.send({"op": "shutdown"})
            while channel.receive(max(0.1, deadline - time.monotonic())) is not None:
                pass                        # the connection breaks when the process has ended
        except (EOFError, OSError, ValueError):
            pass
        channel.close()

    def _in_service(self) -> bool:
        """Whether systemd looks after the holder of this storage folder: its unit is installed and enabled, whatever
        the state of the holder is right now."""
        for link in self.service_links:
            try:
                with open(os.path.expanduser(link), encoding="utf-8") as handle:
                    lines = handle.read().splitlines()
            except (OSError, ValueError):
                continue
            values = dict(line.removeprefix("Environment=").split("=", 1) for line in lines
                          if line.startswith(("WorkingDirectory=", "Environment=FLOWGATE_STORAGE_DIR=")))
            storage = configured_storage(values.get("FLOWGATE_STORAGE_DIR"))
            if (os.path.realpath(values.get("WorkingDirectory", os.sep)) == str(_SERVER_ROOT) and storage
                    and HolderFiles(storage).digest == self.files.digest):
                return True
        return False

    def _start_when_due(self, deadline: float) -> None:
        """Start a holder, unless one was started a moment ago or systemd does it.

        A holder started from here lives in the server's own service: it would keep the unit's holder out and end with
        the next restart of the server. So with the unit installed the server only waits.
        """
        with self._start_lock:
            now = time.monotonic()
            if now < self._start_after:
                return
            self._start_after = now + START_AGAIN_SECONDS
        if self._in_service():
            return
        argv = [sys.executable, "-m", "flowgate.workspace.terminal.holder",
                "--storage", str(self.files.folder.parent), "--idle-exit", str(self.idle_exit)]
        try:
            terminal_pty.spawn_detached(argv, str(_SERVER_ROOT), terminal_pty.shell_env(),
                                        timeout=max(0.1, deadline - now))
        except OSError as exc:
            raise HolderError(f"The terminal holder could not be started: {exc.__class__.__name__}") from exc
