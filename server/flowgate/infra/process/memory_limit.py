"""RAM ceilings for the commands FlowGate starts (F127-3, F127-1 R1).

One ceiling covers a command and every process under it.

- Linux: cgroup v2. Each command gets its own cgroup ``<root>/cmd-<id>`` with ``memory.max`` (its
  line's RAM), ``memory.swap.max = 0`` (it does not spill into swap) and ``memory.oom.group = 1``
  (the kernel ends the whole tree when it goes over). Only the target joins it -- in the child,
  right before exec (``supervisor``) -- so the supervisor survives and reports the result.
  ``<root>`` is ``FLOWGATE_COMMAND_CGROUP`` when set (a delegated cgroup v2 folder, used as it is),
  else ``flowgate-commands`` next to this server inside the server's own cgroup. When the server's
  cgroup still holds processes ("no internal processes" rule), they move to a leaf
  ``flowgate-server`` without any limit first. The FlowGate server, AI CLIs and llama-server get no
  limit from this module.
- Windows: the Job Object's ``JobMemoryLimit`` (``process_runner.WindowsProcessOwner``). A member
  asking for memory over it gets a failed allocation and the Job posts
  JOB_OBJECT_MSG_JOB_MEMORY_LIMIT on its completion port; ``command_limits.Slot`` ends the Job on
  that message and records the command as over its RAM. Whether a Job ceiling can be set here is
  proved on an empty Job (``status``); a Job whose ceiling fails at a spawn still runs the command
  with its CPU limit, without RAM ceiling, and marks the ceiling unavailable.
- Anything else, or a cgroup that cannot be set up (not cgroup v2, no memory controller, not
  delegated): no RAM ceiling. ``status()`` says so with a reason, and the commands run with their
  CPU and concurrency limits only.

Under ``TESTING=1`` nothing is set up unless a test asks (``enable_in_tests``).
"""
from __future__ import annotations

import errno
import logging
import os
import sys
import threading
import time
import uuid
from pathlib import Path

_log = logging.getLogger(__name__)

ROOT_ENV = "FLOWGATE_COMMAND_CGROUP"
CGROUP_FS = Path("/sys/fs/cgroup")
COMMANDS_DIR = "flowgate-commands"
SERVER_LEAF = "flowgate-server"
RETRY_SEC = 60.0

CGROUP_V2 = "cgroup_v2"
JOB_OBJECT = "job_object"

_lock = threading.Lock()
_state: dict = {"at": None, "root": None, "reason": None}
_tests_enabled = False


class Unavailable(RuntimeError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def enable_in_tests(enabled: bool) -> None:
    global _tests_enabled
    _tests_enabled = enabled
    reset()


def reset() -> None:
    with _lock:
        _state.update(at=None, root=None, reason=None)


def _read(path: Path) -> str:
    return path.read_text(encoding="ascii").strip()


def _write(path: Path, text: str) -> None:
    with open(path, "w", encoding="ascii") as stream:
        stream.write(text)


def _own_cgroup() -> Path | None:
    try:
        for line in Path("/proc/self/cgroup").read_text(encoding="ascii").splitlines():
            if line.startswith("0::"):
                return CGROUP_FS / line[3:].strip().lstrip("/")
    except OSError:
        return None
    return None


def _enable_memory(parent: Path) -> None:
    if "memory" not in _read(parent / "cgroup.subtree_control").split():
        _write(parent / "cgroup.subtree_control", "+memory")


def _prepare() -> Path:
    """The folder command cgroups are made in. Raises Unavailable with the reason."""
    if not (CGROUP_FS / "cgroup.controllers").is_file():
        raise Unavailable("cgroup_v2_missing")
    configured = os.environ.get(ROOT_ENV, "").strip()
    if configured:
        root = Path(configured)
        if not root.is_dir() or not (root / "cgroup.controllers").is_file():
            raise Unavailable("cgroup_root_invalid")
        if "memory" not in _read(root / "cgroup.controllers").split():
            raise Unavailable("memory_controller_missing")
        try:
            _enable_memory(root)
        except OSError as exc:
            raise Unavailable("cgroup_not_delegated") from exc
        return root
    base = _own_cgroup()
    if base is None or not base.is_dir():
        raise Unavailable("cgroup_unknown")
    if base == CGROUP_FS:
        raise Unavailable("cgroup_not_delegated")       # the root cgroup is not ours to arrange
    if "memory" not in _read(base / "cgroup.controllers").split():
        raise Unavailable("memory_controller_missing")
    try:
        _enable_memory(base)
    except OSError as exc:
        if exc.errno != errno.EBUSY:
            raise Unavailable("cgroup_not_delegated") from exc
        # The server's cgroup holds processes: they move to a leaf without limits first.
        try:
            leaf = base / SERVER_LEAF
            leaf.mkdir(exist_ok=True)
            for pid in _read(base / "cgroup.procs").split():
                try:
                    _write(leaf / "cgroup.procs", pid)
                except OSError as move:
                    if move.errno != errno.ESRCH:
                        raise
            _enable_memory(base)
        except OSError as again:
            raise Unavailable("cgroup_not_delegated") from again
    root = base / COMMANDS_DIR
    try:
        root.mkdir(exist_ok=True)
        _enable_memory(root)
    except OSError as exc:
        raise Unavailable("cgroup_not_delegated") from exc
    return root


def _root() -> Path:
    """The prepared folder (Linux), set up once; a failure is retried after ``RETRY_SEC``."""
    if os.environ.get("TESTING") == "1" and not _tests_enabled:
        raise Unavailable("disabled_in_tests")
    if not sys.platform.startswith("linux"):
        raise Unavailable("unsupported_platform")
    with _lock:
        now = time.monotonic()
        if _state["root"] is not None:
            return _state["root"]
        if _state["at"] is not None and now - _state["at"] < RETRY_SEC:
            raise Unavailable(_state["reason"] or "cgroup_unavailable")
        _state["at"] = now
        try:
            root = _prepare()
        except Unavailable as exc:
            _state["reason"] = exc.reason
            _log.warning("command RAM limit unavailable: %s", exc.reason)
            raise
        except OSError as exc:
            _state["reason"] = "cgroup_unavailable"
            _log.warning("command RAM limit unavailable: %s", exc)
            raise Unavailable("cgroup_unavailable") from exc
        _state.update(root=root, reason=None)
        return root


def mark_unavailable(reason: str) -> None:
    """A command cgroup (Linux) or Job ceiling (Windows) could not be set although it was ready:
    no RAM ceiling until the next retry."""
    with _lock:
        _state.update(root=None, reason=reason, at=time.monotonic())
    _log.warning("command RAM limit unavailable: %s", reason)


def _job_ready() -> None:
    """Windows: a Job's memory ceiling and its breach message can be set up here -- proved by
    doing it on an empty Job once (``process_runner.probe_job_memory_limit``). A failure is
    retried after ``RETRY_SEC``, like the Linux folder."""
    if os.environ.get("TESTING") == "1" and not _tests_enabled:
        raise Unavailable("disabled_in_tests")
    with _lock:
        now = time.monotonic()
        if _state["root"] is not None:
            return
        if _state["at"] is not None and now - _state["at"] < RETRY_SEC:
            raise Unavailable(_state["reason"] or "job_memory_limit_failed")
        _state["at"] = now
        try:
            from flowgate.infra.process.process_runner import probe_job_memory_limit
            reason = probe_job_memory_limit()
        except Exception:  # noqa: BLE001
            _log.warning("command RAM limit probe failed", exc_info=True)
            reason = "job_object_unavailable"
        if reason:
            _state["reason"] = reason
            _log.warning("command RAM limit unavailable: %s", reason)
            raise Unavailable(reason)
        _state.update(root=JOB_OBJECT, reason=None)


def status() -> dict:
    """``{"enforced", "mechanism", "reason"}``: can a RAM ceiling be put on a command right now.
    Windows proves it on a Job (``_job_ready``); a Job whose ceiling fails later at a spawn marks
    it unavailable (``mark_unavailable``) and that command runs with CPU and concurrency only."""
    if os.name == "nt":
        try:
            _job_ready()
        except Unavailable as exc:
            return {"enforced": False, "mechanism": None, "reason": exc.reason}
        return {"enforced": True, "mechanism": JOB_OBJECT, "reason": None}
    try:
        _root()
    except Unavailable as exc:
        return {"enforced": False, "mechanism": None, "reason": exc.reason}
    return {"enforced": True, "mechanism": CGROUP_V2, "reason": None}


class Cgroup:
    """One command's cgroup (Linux)."""

    def __init__(self, path: Path):
        self.path = path

    @classmethod
    def create(cls, limit_bytes: int) -> "Cgroup":
        root = _root()
        path = root / f"cmd-{uuid.uuid4().hex[:16]}"
        try:
            path.mkdir()
        except OSError as exc:
            mark_unavailable("cgroup_create_failed")
            raise Unavailable("cgroup_create_failed") from exc
        group = cls(path)
        try:
            _write(path / "memory.max", str(int(limit_bytes)))
            for name, value in (("memory.swap.max", "0"), ("memory.oom.group", "1")):
                if (path / name).exists():
                    _write(path / name, value)
        except OSError as exc:
            group.remove()
            mark_unavailable("cgroup_limit_failed")
            raise Unavailable("cgroup_limit_failed") from exc
        return group

    def _events(self) -> dict[str, int]:
        try:
            pairs = (line.split() for line in _read(self.path / "memory.events").splitlines())
            return {p[0]: int(p[1]) for p in pairs if len(p) == 2}
        except (OSError, ValueError):
            return {}

    def oom_killed(self) -> bool:
        events = self._events()
        return events.get("oom_kill", 0) > 0 or events.get("oom_group_kill", 0) > 0

    def peak(self) -> int | None:
        """``memory.peak`` (Linux 5.19+), else the current use (the caller samples it)."""
        for name in ("memory.peak", "memory.current"):
            try:
                return int(_read(self.path / name))
            except (OSError, ValueError):
                continue
        return None

    def has_peak_file(self) -> bool:
        return (self.path / "memory.peak").exists()

    def remove(self) -> None:
        """Remove the cgroup once its processes are gone (a straggler is killed first)."""
        deadline = time.monotonic() + 3.0
        while True:
            try:
                self.path.rmdir()
                return
            except FileNotFoundError:
                return
            except OSError:
                try:
                    if _read(self.path / "cgroup.procs") and (self.path / "cgroup.kill").exists():
                        _write(self.path / "cgroup.kill", "1")
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    _log.warning("command cgroup %s left behind", self.path.name)
                    return
                time.sleep(0.05)


def physical_memory() -> int | None:
    """This server's RAM in bytes, or None when it cannot be read."""
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys)
        except Exception:  # noqa: BLE001
            return None
        return None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    try:
        return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError, AttributeError):
        return None
