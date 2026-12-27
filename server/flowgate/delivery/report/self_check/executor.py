"""Process ownership for advisory TR self-checks."""
from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
import selectors
import stat as _stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from flowgate.infra.process.process_runner import WindowsProcessOwner

_log = logging.getLogger(__name__)
_JOB_TERMINATE_ATTEMPTS = 3
START_WAIT_SEC = 4.0       # a held target is confirmed started within this (``spawn``'s ``start`` holds a lock meanwhile)


class OwnershipError(RuntimeError):
    """A failed spawn. ``ownership`` is what was learnt about the run's processes before the
    failure (spawn's keys). The failure proves no process absent -- a supervisor or target
    may already exist -- so the caller proves the tree from this and the run's stored
    ``owner_marker`` before it ends the run or frees anything.

    ``created=False`` only when spawn knows no process was created (the owner could not be
    set up, the pre-spawn record failed, or Popen itself raised OSError) or that the target never
    was: the supervisor holding it was not told to start it and has ended."""

    def __init__(self, *args, ownership: dict | None = None, created: bool = True):
        super().__init__(*args)
        self.ownership = dict(ownership or {})
        self.created = created


class TargetChanged(OwnershipError):
    """The file a spawn must run (``ExecTarget``) is no longer the file the request checked: a link
    put in its place, another file under its path, or nothing there. Nothing was run from it. The
    caller decides the refusal code from what the path leads to now (``policy.confirm_target``)."""


@dataclass(frozen=True)
class ExecTarget:
    """The checked real file a Self-check spawn runs (``policy.ResolvedCommand.target`` and
    ``target_id``). ``argv[0]`` stays the found path (a venv ``python3`` link, say: the interpreter
    finds its venv from it), but the process is started from this file, never from a path the
    operating system resolves again: on Linux from a descriptor opened on it and proved to be the
    same file (``/proc/self/fd/<n>``), in the process that starts the target (the POSIX supervisor;
    ``spawn`` itself on Windows). A link retargeted or a file replaced after the check is refused
    there (``TargetChanged``) or, when only the found link changed, simply not followed."""
    path: str
    dev: int
    ino: int

    def payload(self) -> dict:
        return {"path": self.path, "dev": self.dev, "ino": self.ino}


def open_target(target: dict) -> int:
    """A descriptor on ``target["path"]`` while it is still the checked file: its last component
    not a link (``O_NOFOLLOW``), a regular file, the recorded device and inode. TargetChanged
    otherwise. Linux opens it ``O_PATH`` (no read permission needed, nothing is read)."""
    flags = (getattr(os, "O_PATH", os.O_RDONLY) | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0))
    try:
        fd = os.open(target["path"], flags)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise TargetChanged("selfcheck_target_changed", created=False) from exc
    try:
        info = os.fstat(fd)
        same = _stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == (target["dev"], target["ino"])
    except (OSError, KeyError) as exc:
        os.close(fd)
        raise TargetChanged("selfcheck_target_changed", created=False) from exc
    if not same:
        os.close(fd)
        raise TargetChanged("selfcheck_target_changed", created=False)
    return fd


def target_popen_args(target: dict | None) -> tuple[dict, int | None]:
    """``(Popen keyword arguments, descriptor to close once Popen returned)`` that start the process
    from the checked file ``target`` (``ExecTarget.payload()``); ``({}, None)`` without one.

    Linux: ``executable=/proc/self/fd/<n>`` with ``pass_fds`` -- the kernel runs the inode the
    descriptor holds, whatever the path names by then. Windows: the checked path, while the open
    descriptor (opened without delete sharing) keeps that file from being renamed or removed until
    the process has started. A POSIX system without ``O_PATH`` or ``/proc``: the path just proved
    (the narrow gap between that proof and the exec stays there)."""
    if not target:
        return {}, None
    fd = open_target(target)
    if os.name != "nt" and hasattr(os, "O_PATH") and os.path.isdir("/proc/self/fd"):
        return {"executable": f"/proc/self/fd/{fd}", "pass_fds": (fd,)}, fd
    return {"executable": target["path"]}, fd


@dataclass
class ExecutionResult:
    exit_code: int | None
    timed_out: bool
    cancelled: bool
    stdout_tail: str
    stderr_tail: str
    # (the earlier implementation 3.5 ): the POSIX supervisor found a process of the run
    # running on more processors than the run's limit and ended the tree. Never a success.
    cpu_limit_violated: bool = False
    # the tree went over its command line's RAM ceiling and was ended for it. Never a success.
    memory_exceeded: bool = False
    # how long the target process ran, in ms: from the moment it may run its first instruction to
    # its exit (the POSIX supervisor's exit clock; on Windows the resume and the kernel's exit time). None
    # when not measured.
    duration_ms: int | None = None
    # each stream's last ``OUTPUT_LINES`` lines as the bytes the command wrote, at most
    # ``OUTPUT_BYTES`` of them (``output_lines``);
    # the ``*_tail`` texts above are the 64 KiB tails decoded. None when not kept.
    stdout_raw: bytes | None = None
    stderr_raw: bytes | None = None


# Four-way process judgement (①). start_identity's None
# mixes "the OS says there is no such process" with "the lookup failed"; releasing a run on
# the second is exactly the bug, so the Self-check proof path judges with identity_state.
MATCH = "match"         # the recorded process is alive (same PID, same start marker)
ABSENT = "absent"       # the OS reports the process gone
MISMATCH = "mismatch"   # the PID now names another process: the recorded one is gone
UNKNOWN = "unknown"     # lookup failed, access denied, no marker to compare: proves nothing

_PRESENT, _EXITED, _GONE, _UNREADABLE = "present", "exited", "absent", "unknown"
_ERROR_INVALID_PARAMETER = 87   # OpenProcess on a PID no process holds
_STILL_ACTIVE = 259


def _proc_usable() -> bool:
    try:
        return Path("/proc/self/stat").is_file()
    except OSError:
        return False


def probe_start_identity(pid: int) -> tuple[str, str | None]:
    """``(status, start marker)``; status is present / exited / absent / unknown.

    POSIX: only a missing ``/proc/<pid>`` on a working ``/proc`` is absent; permission and
    other read errors and an unparsable stat are unknown. Windows: only OpenProcess failing
    with ERROR_INVALID_PARAMETER is absent; access denied, other errors, a GetProcessTimes
    failure and any exception are unknown. ``exited`` is a Windows process object that is
    still open somewhere but has finished (it runs no code any more).
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return _UNREADABLE, None
    if pid <= 0:
        return _UNREADABLE, None
    if os.name != "nt":
        if not _proc_usable():
            return _UNREADABLE, None
        try:
            # Linux stat field 22; comm may contain parentheses and spaces.
            stat = Path(f"/proc/{pid}/stat").read_text()
        except (FileNotFoundError, ProcessLookupError):
            return _GONE, None
        except OSError:
            return _UNREADABLE, None
        try:
            return _PRESENT, stat.rsplit(")", 1)[1].split()[19]
        except IndexError:
            return _UNREADABLE, None
    try:
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME)]
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.GetExitCodeProcess.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            if ctypes.get_last_error() == _ERROR_INVALID_PARAMETER:
                return _GONE, None
            return _UNREADABLE, None
        try:
            created = wintypes.FILETIME()
            exited = wintypes.FILETIME()
            kernel_time = wintypes.FILETIME()
            user_time = wintypes.FILETIME()
            if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                          ctypes.byref(kernel_time), ctypes.byref(user_time)):
                return _UNREADABLE, None
            identity = f"{created.dwHighDateTime:08x}{created.dwLowDateTime:08x}"
            code = wintypes.DWORD()
            # A failed exit-code read stays "present": it never turns a live process into gone.
            if kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != _STILL_ACTIVE:
                return _EXITED, identity
            return _PRESENT, identity
        finally:
            kernel.CloseHandle(handle)
    except Exception:
        return _UNREADABLE, None


def start_identity(pid: int) -> str | None:
    """Return an OS start marker so PID reuse never grants kill authority.

    None means absent OR unreadable; callers that release anything use identity_state.
    """
    return probe_start_identity(pid)[1]


def identity_state(pid: int | None, expected: str | None) -> str:
    """MATCH / ABSENT / MISMATCH / UNKNOWN for a recorded ``(pid, start marker)``."""
    if not pid:
        return UNKNOWN
    status, current = probe_start_identity(pid)
    if status == _GONE:
        return ABSENT
    if status == _UNREADABLE or current is None or not expected:
        return UNKNOWN
    if current != expected:
        return MISMATCH
    return ABSENT if status == _EXITED else MATCH


class OutputProgress:
    """Cumulative bytes, coalesced to at most five callbacks/sec plus the final flush.

    read1 returns short flushed writes immediately; BufferedReader.read(size) may
    wait for a full buffer until process exit. Neither reporter ever reads CLI pipes.
    """
    def __init__(self, callback=None):
        self.callback = callback
        self.total = 0
        self.sent = 0
        self.last_sent = float("-inf")
        self.lock = threading.Lock()

    def add(self, count: int) -> None:
        with self.lock:
            self.total += count
            self._send(False)

    def flush(self) -> None:
        with self.lock:
            self._send(True)

    def _send(self, force: bool) -> None:
        now = time.monotonic()
        if self.total <= self.sent or (not force and now - self.last_sent < .2):
            return
        if self.callback:
            try:
                self.callback(self.total)
            except Exception:
                pass  # optional telemetry cannot alter timeout/cancel/result handling
        self.sent, self.last_sent = self.total, now


# what a command's output evidence keeps -- its last OUTPUT_LINES lines as the bytes it wrote
# (``delivery/verify/runs/evidence.OUTPUT_LINES``), apart from the 64 KiB text tail. And at most
# OUTPUT_BYTES of them per stream (``evidence.output_bytes`` uses this value too): when the last OUTPUT_LINES
# lines are longer, only their last OUTPUT_BYTES bytes are kept and the first of them may start mid-line.
OUTPUT_LINES = 200
OUTPUT_BYTES = 65536


def _line_ends(data) -> int:
    """Line ends in ``data`` as ``bytes.splitlines`` counts them (``\\n``, ``\\r``, ``\\r\\n`` as one)."""
    return data.count(b"\n") + data.count(b"\r") - data.count(b"\r\n")


def output_lines(data: bytes) -> bytes:
    """The last ``OUTPUT_LINES`` lines of ``data`` byte for byte (``bytes.splitlines``: ``\\n``, ``\\r\\n``,
    ``\\r``), or their last ``OUTPUT_BYTES`` bytes when those lines are longer (the first line kept then
    starts mid-line). Nothing is decoded; shorter output is returned unchanged."""
    return b"".join(bytes(data).splitlines(keepends=True)[-OUTPUT_LINES:])[-OUTPUT_BYTES:]


class OutputLines:
    """A stream's raw output as it is read, holding at most ``OUTPUT_BYTES`` of it and at least what
    ``output_lines`` keeps: ``value()`` is ``output_lines`` of everything added, byte for byte.

    Whole lines leave the front once there are far more than ``OUTPUT_LINES`` of them; past ``OUTPUT_BYTES``
    the front is cut whatever the lines (output without a newline stays bounded too), so the buffer may then
    start inside a line. Neither drops anything ``value()`` returns: the last ``OUTPUT_LINES`` lines split the
    same in the buffer, and a cut leaves the last ``OUTPUT_BYTES`` bytes. The last line may still grow (a
    ``\\r`` may meet its ``\\n`` in the next chunk) and is kept.
    """

    def __init__(self):
        self.data = bytearray()
        self.ends = 0     # line ends in ``data``; a ``\\r\\n`` split across two chunks counts twice (an upper bound)

    def add(self, chunk: bytes) -> None:
        self.data.extend(chunk)
        self.ends += _line_ends(chunk)
        if self.ends > 2 * OUTPUT_LINES:
            kept = b"".join(bytes(self.data).splitlines(keepends=True)[-OUTPUT_LINES:])
            self.data = bytearray(kept)
            self.ends = _line_ends(kept)
        if len(self.data) > OUTPUT_BYTES:      # a bound in bytes, with or without line ends
            del self.data[:-OUTPUT_BYTES]
            self.ends = _line_ends(self.data)

    def value(self) -> bytes:
        return output_lines(self.data)


def _read_tail(pipe, target: bytearray, progress: OutputProgress | None = None,
               raw: OutputLines | None = None) -> None:
    while True:
        data = getattr(pipe, "read1", pipe.read)(8192)
        if not data:
            break
        target.extend(data)
        if raw is not None:
            raw.add(data)
        if progress is not None:
            progress.add(len(data))
        if len(target) > 65536:
            del target[:-65536]


class ProcessControl:
    def __init__(self, proc: subprocess.Popen, owner: WindowsProcessOwner | None = None):
        self.proc = proc
        self.owner = owner
        self._lock = threading.Lock()
        self.progress = None
        self.slot = None        # command_limits.Slot of the command, when it has one
        # (Windows): the system time (FILETIME, 100 ns units) taken right before the suspended target
        # was resumed -- it runs no instruction before that moment
        self.began = None

    def cancel(self) -> bool:
        """Deliver the stop. False = it could not be delivered (reported to the
        canceller); the worker's tree proof still decides whether the run may end."""
        with self._lock:
            if self.owner:
                # The Job, not the direct child: a target that already exited may have left
                # descendants in it.
                return self._terminate_job()
            if self.proc.poll() is not None:
                # The supervisor is gone; it already cleared the group (its finally) or the
                # run's tree proof catches what it left.
                return True
            if self.proc.stdin:
                try:
                    self.proc.stdin.write(b"cancel\n")
                    self.proc.stdin.flush()
                except (BrokenPipeError, OSError, ValueError):
                    return self.proc.poll() is not None
                return True
            return False

    def _terminate_job(self) -> bool:
        """TerminateJobObject, retried (c). If it keeps failing, the direct
        child is killed through its own handle -- still open, so its PID cannot have been
        reused -- and False reports the failure: Job members other than the direct child
        may survive, and the run's tree proof then keeps the run held."""
        if not self.owner.active:
            return self.proc.poll() is not None     # closed: the worker is past its wait
        for attempt in range(_JOB_TERMINATE_ATTEMPTS):
            if self.owner.terminate():
                return True
            if attempt + 1 < _JOB_TERMINATE_ATTEMPTS:
                time.sleep(0.2)
        if self.proc.poll() is None:
            try:
                self.proc.kill()
            except OSError:
                _log.warning("selfcheck %s: direct child kill failed", self.owner.run_id, exc_info=True)
        _log.error("selfcheck %s: job terminate failed %s times; direct child killed, the rest of the Job unconfirmed",
                   self.owner.run_id, _JOB_TERMINATE_ATTEMPTS)
        return False

    def close(self) -> None:
        if self.owner:
            self.owner.close()
        if self.proc.stdin:
            self.proc.stdin.close()


def spawn(argv: list[str], cwd: Path, env: dict[str, str], timeout_seconds: int,
          run_id: str, *, job_name: str | None = None,
          record: Callable[[str, dict], None] | None = None,
          cpu_limit: int | None = None, target: ExecTarget | None = None,
          slot=None, start: Callable[[Callable[[], None]], None] | None = None) -> tuple[ProcessControl, dict]:
    """``job_name`` (Windows): create the run's Job under that name so a later server can open
    it and prove it empty (Self-check). A name already in use fails the spawn.

    ``cpu_limit``: the run's reservation R. The whole tree is limited to R logical
    processors before the target runs any code -- the Job's affinity (Windows), the
    supervisor's own processor set inherited by the target (POSIX). A limit that cannot be set
    fails the spawn like an owner that cannot be set up; no tree runs without it.

    ``record(stage, ownership)`` (Self-check) persists what is known before it is
    needed: ``"spawning"`` right before the first Popen, ``"spawned"`` right after each Popen
    -- on Windows before the Job assignment. A failing record fails the spawn.

    ``target``: the checked real file to run (``ExecTarget``); ``argv[0]`` is kept as given. The file
    is proved and pinned right before the target's Popen, in the process that makes it, and a file
    that is no longer the checked one fails the spawn with TargetChanged before any target exists
    (POSIX: the supervisor reports ``target_changed`` and exits; Windows: ``created=False``).

    ``slot`` : the command's ``command_limits.Slot``, given by the queue's controller
    (``command_queue``). It puts the command line's RAM ceiling on the whole tree -- the Job's
    JobMemoryLimit (Windows), the command's cgroup v2 the target joins before it runs any code
    (POSIX) -- and, without an explicit ``cpu_limit``, the line's CPU count. A ceiling that cannot
    be set here never refuses the command: it runs with its CPU limit and the slot gives its RAM
    back (``Slot.drop_ram``).

    ``start(go)`` (the command queue): the last word on whether the target runs. It is called once
    everything else is ready and no instruction of the target has run; ``go()`` lets it run and
    returns once it was started (POSIX: the supervisor answered, within START_WAIT_SEC; Windows:
    the suspended target was resumed), so a lock held around ``go()`` orders the start against
    whoever takes that lock. When ``start`` raises before ``go()``, the target never runs and the
    spawn fails. None = started at once.

    On failure the OwnershipError carries the ownership learnt so far (process records are
    taken right after each Popen, before anything can reap the process)."""
    if slot is not None and cpu_limit is None:
        cpu_limit = slot.cpu
    control = _spawn(argv, cwd, env, timeout_seconds, run_id, job_name=job_name, record=record,
                     cpu_limit=cpu_limit, target=target, slot=slot, start=start)
    control[0].slot = slot
    return control


def _spawn(argv: list[str], cwd: Path, env: dict[str, str], timeout_seconds: int,
           run_id: str, *, job_name: str | None, record: Callable[[str, dict], None] | None,
           cpu_limit: int | None, target: ExecTarget | None, slot,
           start: Callable[[Callable[[], None]], None] | None) -> tuple[ProcessControl, dict]:
    if os.name == "nt":
        owner = WindowsProcessOwner(run_id, job_name=job_name, cpu_limit=cpu_limit,
                                    memory_limit=slot.memory_limit_bytes() if slot is not None else None)
        if not owner.active:
            raise OwnershipError("selfcheck_process_owner_unavailable", created=False)
        if slot is not None and slot.memory_limit_bytes() and not getattr(owner, "memory_limit_applied", False):
            # the Job took its other limits but not the RAM ceiling. The command runs
            # with its CPU and concurrency limits; its RAM goes back to the budget and the status
            # says why there is no RAM ceiling.
            slot.drop_ram(getattr(owner, "memory_limit_error", None) or "job_memory_limit_failed")
        proc = None
        ownership = {"process_owner_kind": "windows_job"}
        try:
            _record(record, "spawning", ownership)
        except Exception as exc:
            owner.close()
            raise OwnershipError("selfcheck_process_owner_unavailable", created=False) from exc
        try:
            try:
                exec_args, pinned = target_popen_args(target.payload() if target else None)
            except TargetChanged:
                owner.close()
                raise                     # created=False: no process, the owner is closed
            try:
                proc = subprocess.Popen(command_line(argv), cwd=cwd, env=env, shell=False, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        creationflags=owner.creationflags(), **exec_args)
            except OSError as exc:
                owner.close()
                raise OwnershipError("selfcheck_process_owner_unavailable", created=False) from exc
            finally:
                if pinned is not None:
                    os.close(pinned)
            ownership.update(target_pid=proc.pid, target_start_identity=start_identity(proc.pid))
            # Suspended and not yet in the Job: an empty Job proves nothing for it.
            _record(record, "spawned", ownership)
            if not owner._kernel32.AssignProcessToJobObject(owner.handle, proc._handle):
                raise OwnershipError("selfcheck_process_owner_unavailable")
            proc._flowgate_process_owner = owner
            control = ProcessControl(proc, owner)

            def resume() -> None:
                # created suspended, the target runs no instruction before the resume below; its exit
                # is the one the kernel records (``_windows_exit_time``), not a later sighting
                control.began = _windows_now()
                owner._resume(proc)
                owner._suspended = False

            if start is None:
                resume()
            else:
                start(resume)
                if owner._suspended:         # ``start`` returned without its go
                    raise OwnershipError("selfcheck_process_owner_unavailable")
            return control, ownership
        except Exception as exc:
            if isinstance(exc, OwnershipError) and not exc.created:
                raise                     # Popen raised: no process, the owner is closed
            _windows_unwind(proc, owner)
            raise OwnershipError("selfcheck_process_owner_unavailable", ownership=ownership) from exc
    module = "flowgate.delivery.report.self_check.supervisor"
    ownership = {"process_owner_kind": "posix_supervisor"}
    # The command's cgroup; None = no RAM ceiling can be set here (CPU and concurrency
    # still apply). Made before any process exists, removed by the slot's release.
    cgroup = slot.cgroup_path() if slot is not None else None
    try:
        _record(record, "spawning", ownership)
    except Exception as exc:
        raise OwnershipError("selfcheck_process_owner_unavailable", created=False) from exc
    try:
        proc = subprocess.Popen([sys.executable, "-m", module], shell=False,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd=Path(__file__).resolve().parents[4], env={**env, "PYTHONPATH": str(Path(__file__).resolve().parents[4])})
    except OSError as exc:
        raise OwnershipError("selfcheck_process_owner_unavailable", created=False) from exc
    ownership.update(supervisor_pid=proc.pid, supervisor_start_identity=start_identity(proc.pid))
    held = start is not None        # the target is not started before ``go`` below
    try:
        _record(record, "spawned", ownership)
        proc.stdin.write((json.dumps({"argv": argv, "cwd": str(cwd), "env": env,
                                      "timeout_seconds": timeout_seconds,
                                      "cpu_limit": cpu_limit,
                                      "cgroup": cgroup, "hold": start is not None,
                                      "target": target.payload() if target else None}) + "\n").encode("utf-8"))
        proc.stdin.flush()
        started = json.loads(proc.stdout.readline())
        if start is not None:
            if started.get("event") != "ready":
                raise OwnershipError("selfcheck_process_owner_unavailable")
            answers: list[bytes] = []

            def go() -> None:
                nonlocal held
                held = False
                answers.append(_start_held(proc))

            start(go)
            started = json.loads(answers[0])
        if started.get("event") == "target_changed":
            raise TargetChanged("selfcheck_target_changed")
        if started.get("event") != "started":
            raise OwnershipError("selfcheck_process_owner_unavailable")
        # The supervisor read the target's identity before it could reap it; a read here
        # could meet a reused PID.
        ownership.update(target_pid=started["pid"], target_start_identity=started.get("start_identity"))
        _record(record, "spawned", ownership)
        return ProcessControl(proc), ownership
    except Exception as exc:
        try:
            proc.stdin.close()
            proc.wait(timeout=5)
        except Exception:
            held = False   # the supervisor still runs: the caller's tree proof sees it and holds the run
        if isinstance(exc, TargetChanged):
            # No target was started; the supervisor existed, so the tree proof still decides.
            raise TargetChanged("selfcheck_target_changed", ownership=ownership) from exc
        raise OwnershipError("selfcheck_process_owner_unavailable", ownership=ownership, created=not held) from exc


def _start_held(proc: subprocess.Popen) -> bytes:
    """Tell the supervisor that holds the target to start it; returns its answer line. The wait is bounded: past it
    the spawn fails, and the supervisor ends what it may still start once its stdin closes."""
    proc.stdin.write(b"go\n")
    proc.stdin.flush()
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        if not selector.select(START_WAIT_SEC):
            raise OwnershipError("selfcheck_process_owner_unavailable")
    return proc.stdout.readline()


def command_line(argv: list[str]):
    """Windows: a ``cmd.exe /c <command>`` argv (``command_requests.shell_argv``) joined the way
    ``shell=True`` joins it, so cmd.exe reads the command unescaped; any other argv as given."""
    if (len(argv) == 3 and argv[1].lower() == "/c"
            and os.path.basename(argv[0]).lower() in ("cmd", "cmd.exe")):
        return f'{argv[0]} /c "{argv[2]}"'
    return argv


def _record(record: Callable[[str, dict], None] | None, stage: str, ownership: dict) -> None:
    if record is not None:
        record(stage, dict(ownership))


def _windows_unwind(proc, owner: WindowsProcessOwner) -> None:
    if proc is not None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                owner.terminate()
                proc.wait(timeout=5)
            except Exception:
                pass   # still running: the caller's tree proof sees it and holds the run
    owner.close()


def _measured(control: ProcessControl, result: ExecutionResult) -> ExecutionResult:
    """The command's memory: its last peak sample, and whether it went over its RAM
    ceiling and was ended for it."""
    slot = getattr(control, "slot", None)
    if slot is not None:
        try:
            result.memory_exceeded = bool(slot.collect(control))
        except Exception:
            _log.debug("command memory collect failed", exc_info=True)
    return result


def _windows_now() -> int | None:
    """(Windows): the system time now as a FILETIME value (100 ns since 1601, UTC) -- the clock the
    kernel's process exit time is kept in. None when it cannot be read."""
    try:
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetSystemTimePreciseAsFileTime.argtypes = [ctypes.POINTER(wintypes.FILETIME)]
        kernel.GetSystemTimePreciseAsFileTime.restype = None
        now = wintypes.FILETIME()
        kernel.GetSystemTimePreciseAsFileTime(ctypes.byref(now))
        return (now.dwHighDateTime << 32) | now.dwLowDateTime
    except Exception:
        return None


def _windows_exit_time(handle) -> int | None:
    """(Windows): when the process of ``handle`` exited, as the kernel recorded it (GetProcessTimes'
    exit time, a FILETIME value). None while it runs or when it cannot be read."""
    try:
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME)]
        kernel.GetProcessTimes.restype = wintypes.BOOL
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(int(handle), *(ctypes.byref(t) for t in times)):
            return None
        exited = (times[1].dwHighDateTime << 32) | times[1].dwLowDateTime
        return exited or None
    except Exception:
        return None


def filetime_ms(began: int | None, exited: int | None) -> int | None:
    """the ms between two FILETIME values (100 ns units); None without both."""
    if began is None or exited is None:
        return None
    return max(0, (exited - began) // 10_000)


def _raw_field(value) -> bytes | None:
    """a stream's raw output lines as the POSIX supervisor sends them (base64), None without them."""
    if not isinstance(value, str):
        return None
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError):
        return None


def wait(control: ProcessControl, timeout_seconds: int, cancelled: threading.Event) -> ExecutionResult:
    proc = control.proc
    progress = OutputProgress(getattr(control, "progress", None))
    slot = getattr(control, "slot", None)
    if slot is not None:
        slot.start_monitor(control)
    if control.owner:
        out, err = bytearray(), bytearray()
        out_raw, err_raw = OutputLines(), OutputLines()
        threads = [threading.Thread(target=_read_tail, args=(pipe, dest, progress, raw), daemon=True)
                   for pipe, dest, raw in ((proc.stdout, out, out_raw), (proc.stderr, err, err_raw))]
        for thread in threads:
            thread.start()
        timed_out = False
        try:
            proc.wait(timeout=None if timeout_seconds == 0 else timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            control.cancel()
            proc.wait(timeout=5)
        # from the resume to the exit the kernel recorded for the target -- not when this thread saw
        # it, and nothing of the pipe joins below
        duration_ms = filetime_ms(getattr(control, "began", None), _windows_exit_time(proc._handle))
        for thread in threads:
            thread.join(timeout=5)
        progress.flush()
        return _measured(control, ExecutionResult(
            proc.returncode, timed_out, cancelled.is_set(),
            out.decode("utf-8", "ignore"), err.decode("utf-8", "ignore"),
            duration_ms=duration_ms, stdout_raw=out_raw.value(), stderr_raw=err_raw.value()))
    try:
        while True:
            line = proc.stdout.readline()
            if not line:
                raise OwnershipError("selfcheck_process_owner_unavailable")
            result = json.loads(line)
            if result.get("event") != "progress":
                break
            count = result.get("output_bytes")
            if isinstance(count, int) and not isinstance(count, bool) and count > progress.total:
                progress.add(count - progress.total)
        progress.flush()
        proc.wait(timeout=None if timeout_seconds == 0 else timeout_seconds + 10)
        if result.get("event") != "result":
            raise OwnershipError("selfcheck_process_owner_unavailable")
        duration = result.get("duration_ms")
        return _measured(control, ExecutionResult(result.get("exit_code"), bool(result.get("timed_out")),
                                                  bool(result.get("cancelled")) or cancelled.is_set(),
                                                  result.get("stdout_tail", ""), result.get("stderr_tail", ""),
                                                  bool(result.get("cpu_limit_violated")),
                                                  duration_ms=duration if isinstance(duration, int)
                                                  and not isinstance(duration, bool) else None,
                                                  stdout_raw=_raw_field(result.get("stdout_raw")),
                                                  stderr_raw=_raw_field(result.get("stderr_raw"))))
    finally:
        if proc.poll() is None:
            control.cancel()
            proc.wait(timeout=5)
