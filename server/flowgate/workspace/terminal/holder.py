"""The terminal holder: a small program of its own that keeps the shells of the Designer terminal.

    python -m flowgate.workspace.terminal.holder        (working folder: ``server/``)

The FlowGate server connects to it (``holder_client.py``) and goes away again; the shells stay. One storage
folder has one holder. It loads no server settings, no database and no web framework.

* Output is read all the time, connected or not, and the latest part is kept in memory only: an unread
  pseudo-terminal fills up and stops the program that writes to it. Output and input never reach a file or a log.
* One connection at a time is attached to a shell. It gets the recent output in one ``replay`` message and everything
  after it as ``output``, without a gap or an overlap. A new one takes the shell over and the earlier one is told so.
* A shell ends on ``close``, by its own exit, or with the holder. How it ended is kept until the server has
  acknowledged it, across a restart of the holder.
* ``state.json`` lists the live shells without any output. A holder that finds live shells there on its start knows
  that they are gone: ``reboot`` when the computer was restarted since, else ``error``. A holder that is told to stop
  therefore leaves its list as it is.

Messages are JSON objects over ``multiprocessing.connection`` (a Unix socket or a Windows pipe, no network port).
``hello`` and ``shutdown`` keep their form in every protocol version; raise ``PROTOCOL`` when anything else changes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import secrets
import signal
import socket
import stat
import sys
import tempfile
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from multiprocessing import AuthenticationError
from multiprocessing.connection import Listener, answer_challenge, deliver_challenge
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from flowgate.workspace.terminal import pty as terminal_pty

log = logging.getLogger("flowgate.terminal.holder")

PROTOCOL = 2
RECENT_LIMIT = 1_000_000            # characters kept per shell
FRAME_CHARS = 65_536                # characters per output message
BLOCK_CHARS = 4_096                 # small pieces of output are joined up to this size
DRAIN_SECONDS = 1.0                 # how long the output of a shell that has ended may still arrive
ACKNOWLEDGED_KEPT = 100
MAX_DIMENSION = 1000
MAX_SOCKET_PATH = 100               # bytes; the systems allow 104 to 108
FINAL_FRAME_SECONDS = 10.0          # how long a last message may wait for a receiver that does not read
META_KEYS = ("session_id", "user_id", "flow_id", "project_id", "cwd")
_OPEN_FILES = "/proc/self/fd"
_SHORT_FOLDERS = ("/tmp", "/var/tmp")
_FILE_ALL_ACCESS = 0x1F01FF         # Windows


def _iso(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).isoformat(timespec="seconds")


def _dimension(value: Any) -> int:
    return max(1, min(MAX_DIMENSION, int(value)))


# -- files and address ----------------------------------------------------------------


class HolderFiles:
    """Where the holder of one storage folder keeps its files and listens."""

    def __init__(self, storage_dir: "str | os.PathLike"):
        root = os.path.normcase(os.path.realpath(storage_dir))
        self.digest = hashlib.sha256(os.fsencode(root)).hexdigest()[:16]
        self.folder = Path(root) / ".terminal"
        self.key = self.folder / "authkey"
        self.state = self.folder / "state.json"
        self.lock = self.folder / "holder.lock"
        self.socket = self.folder / "holder.sock"
        self.place = self.folder / "address"        # the socket path, when the socket is outside ``folder``
        self.family = "AF_PIPE" if terminal_pty.IS_WINDOWS else "AF_UNIX"
        # Where the system shows this process its open files; None when it does not.
        self.open_files: Optional[str] = _OPEN_FILES if os.path.isdir(_OPEN_FILES) else None

    @contextmanager
    def address(self) -> Iterator[str]:
        """Where the holder listens, valid inside the ``with`` block. OSError when no holder was ever there."""
        if self.family == "AF_PIPE":
            yield rf"\\.\pipe\flowgate-terminal-{self.digest}"
        elif len(os.fsencode(self.socket)) <= MAX_SOCKET_PATH:
            yield str(self.socket)
        elif self.open_files:               # the same file under a short name: through the open folder
            folder = os.open(self.folder, os.O_RDONLY)
            try:
                yield f"{self.open_files}/{folder}/{self.socket.name}"
            finally:
                os.close(folder)
        else:
            yield self.place.read_text(encoding="utf-8")

    def prepare(self) -> Optional[Path]:
        """Close the folder to other accounts and return the folder of the socket when that is another one.

        Only the running holder (it has the lock) calls this and ``load_key``.
        """
        # The key is looked at first: on Windows it takes over the access that the folder is given.
        kept = self.key.exists() and _is_private(self.key)
        if not _make_private(self.folder) or not kept:
            self.key.unlink(missing_ok=True)        # another account may have read it
        if self.family == "AF_PIPE" or len(os.fsencode(self.socket)) <= MAX_SOCKET_PATH or self.open_files:
            return None
        return self._outside()

    def _outside(self) -> Path:
        """For a storage path too long for a socket on a system without ``/proc``: a private folder with a short path.
        The path is written down because the server may see another temp folder."""
        for place in (tempfile.gettempdir(), *_SHORT_FOLDERS):
            outside = Path(place) / f"fgt-{self.digest}"
            if len(os.fsencode(outside / "s")) > MAX_SOCKET_PATH:
                continue
            try:
                outside.mkdir(mode=0o700, exist_ok=True)
                _make_private(outside)
            except OSError:                 # not writable, or taken by another account
                continue
            write_private(self.place, os.fsencode(outside / "s"))
            return outside
        raise OSError("no folder with a path short enough for the terminal socket")

    def load_key(self) -> bytes:
        """The authentication key, created once."""
        try:
            key = self.key.read_bytes()
        except FileNotFoundError:
            key = b""
        if len(key) < 32:
            key = secrets.token_hex(32).encode("ascii")
            write_private(self.key, key)
        return key


def _windows_access() -> tuple[Any, Any, list]:
    """(``win32security``, this account, every account that may open the files: this one, the system and the
    administrators)."""
    import win32api
    import win32security

    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    account = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    others = [win32security.ConvertStringSidToSid(sid) for sid in ("S-1-5-18", "S-1-5-32-544")]
    return win32security, account, [account, *others]


def _is_private(path: Path) -> bool:
    """Whether ``path`` belongs to this account and is closed to the others."""
    if not terminal_pty.IS_WINDOWS:
        info = os.lstat(path)
        return info.st_uid == os.getuid() and not info.st_mode & 0o077
    security, _account, allowed = _windows_access()
    found = security.GetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT,
                                          security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION)
    access = found.GetSecurityDescriptorDacl()      # None: open to everybody
    return (access is not None and found.GetSecurityDescriptorOwner() in allowed
            and all(access.GetAce(at)[-1] in allowed for at in range(access.GetAceCount())))


def _make_private(path: Path) -> bool:
    """Close the folder ``path`` to other accounts. Returns whether it already was; an error when it stays open."""
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        raise PermissionError(f"{path} is not a folder")
    if _is_private(path):
        return True
    if terminal_pty.IS_WINDOWS:
        security, account, allowed = _windows_access()
        access = security.ACL()
        inherited = security.OBJECT_INHERIT_ACE | security.CONTAINER_INHERIT_ACE
        for sid in allowed:
            access.AddAccessAllowedAceEx(security.ACL_REVISION, inherited, _FILE_ALL_ACCESS, sid)
        # Protected: nothing comes from the storage folder any more. The access is first: it allows the new owner.
        only_these = security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION
        security.SetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT, only_these, None, None, access, None)
        security.SetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT, security.OWNER_SECURITY_INFORMATION,
                                      account, None, None, None)
    else:
        os.chmod(path, 0o700)
    if not _is_private(path):
        raise PermissionError(f"{path} stays open to other accounts")
    return False


def write_private(path: Path, data: bytes) -> None:
    """Replace ``path`` in one step with a file only this account can read."""
    fresh = path.with_name(path.name + ".new")
    fresh.unlink(missing_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(fresh, flags, 0o600), "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(fresh, path)


def _take_lock(path: Path) -> Optional[int]:
    """The lock of the one holder of a storage folder; None when another process has it."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if terminal_pty.IS_WINDOWS:
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


# -- messages -------------------------------------------------------------------------


class Channel:
    """JSON messages over one connection. One thread receives and closes; any thread may send or sever."""

    def __init__(self, conn):
        self._conn = conn
        self._send_lock = threading.Lock()
        self._fd_lock = threading.Lock()

    def send(self, message: dict) -> None:
        data = json.dumps(message).encode("ascii")
        with self._send_lock:
            self._conn.send_bytes(data)

    def receive(self, timeout: Optional[float] = None) -> Optional[dict]:
        """The next message, or None when ``timeout`` passes first. EOFError/OSError: the connection is gone."""
        if timeout is not None and not self._conn.poll(timeout):
            return None
        message = json.loads(self._conn.recv_bytes())
        if not isinstance(message, dict):
            raise ValueError("a message is a JSON object")
        return message

    def sever(self) -> None:
        """Break the connection so that a thread blocked on it returns."""
        with self._fd_lock:
            try:
                if terminal_pty.IS_WINDOWS:
                    self._conn.close()
                else:
                    with socket.socket(fileno=os.dup(self._conn.fileno())) as raw:
                        raw.shutdown(socket.SHUT_RDWR)
            except OSError:         # already closed, or the other side is gone
                pass

    def close(self) -> None:
        self.sever()
        with self._send_lock, self._fd_lock:
            try:
                self._conn.close()
            except OSError:
                pass


# -- one shell ------------------------------------------------------------------------


class RecentOutput:
    """The latest output of a shell: at most ``limit`` characters, from the start of a line on.

    It starts inside a line only when no line starts in what is kept: one endless line would leave nothing.
    """

    def __init__(self, limit: int = RECENT_LIMIT):
        self.limit = limit
        self._blocks: deque[str] = deque()
        self._size = 0

    def append(self, text: str) -> None:
        if not text:
            return
        if self._blocks and len(self._blocks[-1]) + len(text) <= BLOCK_CHARS:
            self._blocks[-1] += text
        else:
            self._blocks.append(text)
        self._size += len(text)
        if self._size > self.limit and self._drop(self._size - self.limit) != "\n":
            self._drop_to_line()

    def _drop(self, count: int) -> str:
        """Remove the oldest ``count`` characters and return the last one of them."""
        self._size -= count
        while count > len(self._blocks[0]):
            count -= len(self._blocks.popleft())
        block = self._blocks.popleft()
        if count < len(block):
            self._blocks.appendleft(block[count:])
        return block[count - 1]

    def _drop_to_line(self) -> None:
        """Remove the rest of the line the kept output starts in, unless nothing comes after it."""
        passed = 0
        for block in self._blocks:
            line_break = block.find("\n")
            if line_break >= 0:
                if passed + line_break + 1 < self._size:
                    self._drop(passed + line_break + 1)
                return
            passed += len(block)

    def text(self) -> str:
        return "".join(self._blocks)


class Attachment:
    """The connection a shell currently sends its output to. ``pump`` sends; a slow receiver never blocks ``push``."""

    def __init__(self, channel: Channel, recent: str):
        self.channel = channel
        self._replay: Optional[str] = recent        # None once it is taken
        self._new: deque[str] = deque()
        self._waiting = 0
        self._final: Optional[dict] = None
        self._progress = time.monotonic()
        self._dead = False
        self._changed = threading.Condition()

    def push(self, text: str) -> None:
        with self._changed:
            if self._dead or self._final is not None:
                return
            self._new.append(text)
            self._waiting += len(text)
            overflow = self._waiting > RECENT_LIMIT
            self._changed.notify()
        if overflow:
            self.kill()

    def finish(self, frame: dict, *, drop_output: bool = False) -> None:
        """Send ``frame`` as the last message, after the replay and the output that waits unless that is dropped."""
        with self._changed:
            if self._final is not None:
                return
            self._final, self._progress = frame, time.monotonic()
            if drop_output:
                self._new.clear()
            self._changed.notify()

    def kill(self) -> None:
        with self._changed:
            self._dead = True
            self._changed.notify()
        self.channel.sever()

    def overdue(self) -> bool:
        """The last message is out or stuck, and the other side has had its time to read and hang up."""
        with self._changed:
            return self._final is not None and time.monotonic() - self._progress > FINAL_FRAME_SECONDS

    def _next(self) -> tuple[Optional[dict], bool]:
        """(message, is it the last one); (None, True) when the connection is dead. The first message is the replay,
        empty or not."""
        with self._changed:
            while not (self._dead or self._replay is not None or self._new or self._final):
                self._changed.wait()
            if self._dead:
                return None, True
            if self._replay is not None:
                replay, self._replay = self._replay, None
                return {"type": "replay", "data": replay}, False
            if self._new:
                parts, size = [], 0
                while self._new and size < FRAME_CHARS:
                    parts.append(self._new.popleft())
                    size += len(parts[-1])
                self._waiting -= size
                return {"type": "output", "data": "".join(parts)}, False
            return self._final, True

    def pump(self) -> None:
        last = False
        while not last:
            frame, last = self._next()
            if frame is None:
                return
            try:
                self.channel.send(frame)
            except (OSError, ValueError):
                return
            with self._changed:
                self._progress = time.monotonic()


class Shell:
    def __init__(self, meta: dict, cols: int, rows: int, pty: Any):
        self.meta = {key: str(meta.get(key) or "") for key in META_KEYS}
        self.cols, self.rows = cols, rows
        self.pty = pty
        self.started = time.time()
        self.last_input: Optional[float] = None
        self.last_output: Optional[float] = None
        self.ending = False                 # guarded by the holder's lock
        self.done = threading.Event()
        self._recent = RecentOutput()
        self._attachment: Optional[Attachment] = None
        self._lock = threading.Lock()       # recent output and attachment change together

    @property
    def session_id(self) -> str:
        return self.meta["session_id"]

    def output(self, text: str) -> None:
        with self._lock:
            self.last_output = time.time()
            self._recent.append(text)
            if self._attachment is not None:
                self._attachment.push(text)

    def attach(self, channel: Channel) -> Attachment:
        with self._lock:
            earlier, attachment = self._attachment, Attachment(channel, self._recent.text())
            self._attachment = attachment
            if earlier is not None:
                earlier.finish({"type": "moved"}, drop_output=True)
        return attachment

    def detach(self, attachment: Attachment) -> None:
        with self._lock:
            if self._attachment is attachment:
                self._attachment = None

    @property
    def attached(self) -> bool:
        with self._lock:
            return self._attachment is not None

    def is_attached(self, attachment: Attachment) -> bool:
        with self._lock:
            return self._attachment is attachment

    def tell_end(self, frame: dict) -> None:
        with self._lock:
            if self._attachment is not None:
                self._attachment.finish(frame)

    def stored(self) -> dict:
        """What the state file and the list say about the shell. No output."""
        used = max(self.started, self.last_input or 0.0, self.last_output or 0.0)
        return {**self.meta, "cols": self.cols, "rows": self.rows, "pid": self.pty.pid,
                "started_at": _iso(self.started),
                "last_input_at": _iso(self.last_input) if self.last_input else None,
                "last_output_at": _iso(self.last_output) if self.last_output else None,
                "last_used_at": _iso(used)}

    def listed(self) -> dict:
        return {**self.stored(), "attached": self.attached, "running": bool(self.pty.has_children())}


# -- the holder -----------------------------------------------------------------------


class Holder:
    def __init__(self, files: HolderFiles, idle_exit: Optional[float] = None, *, follow_setting: bool = False,
                 pty_factory: Callable[..., Any] = terminal_pty.open_pty):
        self.files = files
        self.idle_exit = idle_exit          # None: a service manager started it and it stays
        self.follow_setting = follow_setting        # end when the server is given another storage folder
        self.ending = False                 # it is ending its shells: a stop signal changes nothing any more
        self._pty_factory = pty_factory
        self._lock = threading.RLock()
        self._shells: dict[str, Shell] = {}
        self._opening: set[str] = set()
        self._opened = threading.Condition(self._lock)      # notified when ``_opening`` gets smaller
        self._ended: dict[str, dict] = {}   # session_id -> record with "acknowledged", oldest first
        self._idle_since = time.monotonic()
        self._stopping = False
        self._stop = threading.Event()
        self._boot = terminal_pty.boot_marker()
        self._key = b""

    def run(self) -> None:
        outside = self.files.prepare()
        self._key = self.files.load_key()
        self._recover()
        with self.files.address() as address:
            self._listen(address)
        if outside is not None:
            try:
                outside.rmdir()
            except OSError:
                pass
        log.info("terminal holder stopped pid=%s", os.getpid())

    def _listen(self, address: str) -> None:
        """Serve connections until the holder is told to stop or has been idle long enough."""
        if self.files.family == "AF_UNIX":
            Path(address).unlink(missing_ok=True)       # left by a holder that was killed
        listener = Listener(address, family=self.files.family, backlog=16)
        threading.Thread(target=self._accept, args=(listener,), name="holder-accept", daemon=True).start()
        log.info("terminal holder ready pid=%s", os.getpid())
        try:
            _tell_service_manager()
            self._wait()
        except SystemExit:                  # raised by the signal handler
            pass
        finally:
            self.ending = True
            self._end_all()
            listener.close()

    def _wait(self) -> None:
        step = 1.0 if self.idle_exit is None else min(1.0, max(0.05, self.idle_exit / 4))
        while not self._stop.wait(step):
            with self._lock:
                if self._shells or self._opening:
                    self._idle_since = time.monotonic()
                elif self.idle_exit is not None and time.monotonic() - self._idle_since >= self.idle_exit:
                    self._stopping = True
                    return
                if self.follow_setting and self._left_behind():
                    log.info("terminal holder: the server uses another storage folder")
                    self._stopping = True
                    return

    def _left_behind(self) -> bool:
        """The storage folder was changed in the server's start settings and nobody uses a shell here any more. The
        server looks for its holder in the new folder, and there the service manager starts it again."""
        storage = configured_storage(os.environ.get("FLOWGATE_STORAGE_DIR"))
        return (bool(storage) and HolderFiles(storage).digest != self.files.digest
                and not any(shell.attached for shell in self._shells.values()))

    def _end_all(self) -> None:
        """End every shell with the holder. The state file keeps them: the next holder records why they ended."""
        with self._lock:
            self._stopping = True
            self._opened.wait_for(lambda: not self._opening)        # ``_open`` ends a shell that comes too late
            shells = list(self._shells.values())
            enders = [threading.Thread(target=shell.pty.terminate, daemon=True) for shell in shells if not shell.ending]
        for ender in enders:
            ender.start()
        for ender in enders:
            ender.join(10)
        for shell in shells:
            if shell.ending:
                shell.done.wait(10)

    # -- state file ------------------------------------------------------------------

    def _recover(self) -> None:
        """Take over the records of the holder before this one; the shells it had are gone."""
        try:
            state = json.loads(self.files.state.read_bytes())
            reason = "error" if terminal_pty.same_boot(state["boot"], self._boot) else "reboot"
            for record in state["ended"]:
                self._ended[record["session_id"]] = {**record, "acknowledged": bool(record["acknowledged"])}
            for shell in state["live"]:
                self._record(shell, reason, None)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            log.warning("the terminal state file is not readable")
        with self._lock:
            self._save()

    def _record(self, shell: dict, reason: str, code: Optional[int]) -> dict:
        record = {key: shell.get(key) for key in (*META_KEYS, "started_at")}
        record.update(ended_at=_iso(time.time()), reason=reason, exit_code=code, acknowledged=False)
        self._ended[record["session_id"]] = record
        log.info("terminal ended session=%s user=%s flow=%s reason=%s code=%s", record["session_id"],
                 record["user_id"], record["flow_id"], reason, code)
        return record

    def _save(self) -> None:
        """Write the state file (the caller has the lock). A full disk must not cost anybody their shell."""
        state = {"boot": self._boot, "live": [shell.stored() for shell in self._shells.values()],
                 "ended": list(self._ended.values())}
        try:
            write_private(self.files.state, json.dumps(state).encode("ascii"))
        except OSError as exc:
            log.warning("terminal state file not written: %s", exc.__class__.__name__)

    # -- shells ----------------------------------------------------------------------

    def _open(self, message: dict) -> dict:
        meta = dict(message["session"])
        session_id = str(meta["session_id"])
        cols, rows = _dimension(message["cols"]), _dimension(message["rows"])
        with self._lock:
            if self._stopping:
                return {"ok": False, "error": "stopping"}
            if session_id in self._shells or session_id in self._opening:
                return {"ok": False, "error": "exists", "message": "The session already has a shell."}
            self._opening.add(session_id)
        try:
            pty = self._pty_factory(list(message["argv"]), str(meta["cwd"]), dict(message["env"]), cols, rows)
            shell = Shell(meta, cols, rows, pty)
            with self._lock:
                stopping = self._stopping
                if not stopping:
                    self._shells[session_id] = shell
                    self._save()
            if stopping:
                pty.terminate()
                return {"ok": False, "error": "stopping"}
        except terminal_pty.PtyError as exc:
            return {"ok": False, "error": "pty", "message": str(exc)}
        finally:
            with self._lock:                # last: the holder does not end before this
                self._opening.discard(session_id)
                self._opened.notify_all()
        log.info("terminal started session=%s user=%s flow=%s", session_id, shell.meta["user_id"],
                 shell.meta["flow_id"])
        reader = threading.Thread(target=self._read, args=(shell,), name=f"holder-read-{session_id}", daemon=True)
        reader.start()
        threading.Thread(target=self._watch, args=(shell, reader), name=f"holder-watch-{session_id}",
                         daemon=True).start()
        return {"ok": True, "shell": shell.listed()}

    def _watch(self, shell: Shell, reader: threading.Thread) -> None:
        """End the session when the shell itself has ended. The end of its output may never come: a program left in
        the background keeps the pseudo-terminal open."""
        code = shell.pty.wait(None)
        reader.join(DRAIN_SECONDS)
        self._finish(shell, "shell_exit", code)

    def _read(self, shell: Shell) -> None:
        while True:
            chunk = shell.pty.read()
            if chunk is None:
                break
            shell.output(chunk)
        self._finish(shell, "shell_exit", shell.pty.wait(2.0))

    def _finish(self, shell: Shell, reason: str, code: Optional[int] = None) -> Optional[dict]:
        """End a shell once: kill its process tree, record it, tell its connection."""
        with self._lock:
            first = not shell.ending and not self._stopping
            if first:
                shell.ending = True
            elif not shell.ending:
                return None                 # the holder stops and ends the shell itself
        if not first:
            shell.done.wait(30)
            with self._lock:
                return self._ended.get(shell.session_id)
        try:
            shell.pty.terminate()
            if code is None:
                code = shell.pty.exit_code()
        except Exception as exc:  # noqa: BLE001 -- the shell is recorded as ended in any case
            log.warning("terminal terminate failed session=%s: %s", shell.session_id, exc.__class__.__name__)
        with self._lock:
            self._shells.pop(shell.session_id, None)
            self._idle_since = time.monotonic()
            record = self._record(shell.stored(), reason, code)
            self._save()
        shell.tell_end({"type": "exit", "reason": reason, "code": code})
        shell.done.set()
        return record

    def _acknowledge(self, session_ids: list) -> None:
        with self._lock:
            for session_id in session_ids:
                record = self._ended.pop(session_id, None)
                if record is not None:
                    self._ended[session_id] = {**record, "acknowledged": True}      # newest acknowledged last
            seen = [session_id for session_id, record in self._ended.items() if record["acknowledged"]]
            for session_id in seen[:-ACKNOWLEDGED_KEPT]:
                del self._ended[session_id]
            self._save()

    # -- connections -----------------------------------------------------------------

    def _accept(self, listener: Listener) -> None:
        while True:
            try:
                conn = listener.accept()
            except Exception:  # noqa: BLE001 -- one failed connection must not end the holder
                if self._stopping:
                    return
                time.sleep(0.1)
                continue
            threading.Thread(target=self._serve, args=(conn,), name="holder-connection", daemon=True).start()

    def _serve(self, conn) -> None:
        """One connection: authentication (here, so that a silent peer blocks nobody else), hello, one request."""
        channel = Channel(conn)
        try:
            deliver_challenge(conn, self._key)
            answer_challenge(conn, self._key)
            hello = channel.receive()
            channel.send({"ok": True, "protocol": PROTOCOL, "pid": os.getpid()})
            message = channel.receive()
            if message.get("op") == "shutdown":
                channel.send({"ok": True})
                self._stop.set()
                channel.receive()           # until the process ends: the other side waits for that
            elif hello.get("op") != "hello" or hello.get("protocol") != PROTOCOL:
                channel.send({"ok": False, "error": "protocol", "message": "Another protocol version."})
            elif message.get("op") == "attach":
                self._attach(channel, message)
            else:
                channel.send(self._answer(message))
        except AuthenticationError:
            log.warning("terminal holder refused a connection: wrong key")
        except (EOFError, OSError, ValueError, KeyError, TypeError):      # hung up, or not a message of this protocol
            pass
        finally:
            channel.close()

    def _answer(self, message: dict) -> dict:
        try:
            return self._handle(message)
        except Exception as exc:  # noqa: BLE001 -- a bad request is answered, it does not end the holder
            log.warning("terminal holder request failed: %s", exc.__class__.__name__)
            return {"ok": False, "error": "internal", "message": exc.__class__.__name__}

    def _handle(self, message: dict) -> dict:
        op = message.get("op")
        if op == "open":
            return self._open(message)
        if op == "list":
            with self._lock:
                shells = [shell for shell in self._shells.values() if not shell.ending]
            return {"ok": True, "shells": [shell.listed() for shell in shells]}
        if op == "close":
            with self._lock:
                shell = self._shells.get(message.get("session_id"))
            return {"ok": True, "record": self._finish(shell, "closed") if shell is not None else None}
        if op == "ended":
            with self._lock:
                return {"ok": True, "records": [record for record in self._ended.values() if not record["acknowledged"]]}
        if op == "acknowledge":
            self._acknowledge(list(message["session_ids"]))
            return {"ok": True}
        if op == "end_record":
            with self._lock:
                return {"ok": True, "record": self._ended.get(message.get("session_id"))}
        return {"ok": False, "error": "unknown", "message": "Unknown request."}

    def _attach(self, channel: Channel, message: dict) -> None:
        with self._lock:                    # together with ``ending``: the end reaches every attachment made here
            shell = self._shells.get(message.get("session_id"))
            attachment = shell.attach(channel) if shell is not None and not shell.ending else None
        if attachment is None:
            channel.send({"ok": False, "error": "not_found", "message": "The session has no shell."})
            return
        try:
            channel.send({"ok": True, "shell": shell.listed()})
            threading.Thread(target=attachment.pump, name="holder-pump", daemon=True).start()
            while not attachment.overdue():
                request = channel.receive(1.0)
                if request is not None and shell.is_attached(attachment):
                    self._input(shell, request)
        finally:
            shell.detach(attachment)
            attachment.kill()

    @staticmethod
    def _input(shell: Shell, request: dict) -> None:
        if request.get("op") == "input":
            shell.last_input = time.time()
            shell.pty.write(str(request.get("data") or ""))
        elif request.get("op") == "resize":
            shell.cols, shell.rows = _dimension(request["cols"]), _dimension(request["rows"])
            shell.pty.resize(shell.cols, shell.rows)


# -- program --------------------------------------------------------------------------


def configured_storage(in_service: Optional[str]) -> str:
    """The storage folder the server uses: the saved start setting wins over the service definition."""
    import startup_env

    return (startup_env.read().get("FLOWGATE_STORAGE_DIR") or in_service or "").strip()


def _tell_service_manager() -> None:
    """Tell systemd that connections are answered (``Type=notify``). It starts the server's unit after that."""
    address = os.environ.pop("NOTIFY_SOCKET", "")
    if not address:
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as manager:
            manager.sendto(b"READY=1", "\0" + address[1:] if address.startswith("@") else address)
    except OSError as exc:
        log.warning("the service manager was not told: %s", exc.__class__.__name__)


def _handle_signals(holder: Holder) -> None:
    """Handlers, not SIG_IGN: an ignored signal would stay ignored in every shell the holder starts."""

    def stop(_number, _frame):
        if not holder.ending:
            raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, lambda _number, _frame: None)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="flowgate.workspace.terminal.holder")
    parser.add_argument("--storage", default="", help="storage folder (default: FLOWGATE_STORAGE_DIR)")
    parser.add_argument("--idle-exit", type=float, default=None, metavar="SECONDS",
                        help="end after this long without a shell (default: stay)")
    args = parser.parse_args(argv)
    storage = args.storage or configured_storage(os.environ.get("FLOWGATE_STORAGE_DIR"))
    if not storage:
        parser.error("--storage or FLOWGATE_STORAGE_DIR is required")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    files = HolderFiles(storage)
    files.folder.parent.mkdir(parents=True, exist_ok=True)
    files.folder.mkdir(mode=0o700, exist_ok=True)
    lock = _take_lock(files.lock)
    if lock is None:
        log.info("a terminal holder already runs for this storage folder")
        return 0
    holder = Holder(files, args.idle_exit, follow_setting=not args.storage)
    _handle_signals(holder)
    holder.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
