"""Subprocess execution primitives for the AI-invoke engine
.

Collects the pieces that are easy to get subtly wrong when spawning and
supervising a child process: process-group creation (the precondition for tree
kill), full process-tree termination, timeout-then-kill with partial-output
recovery, and output tail capture.
"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Windows Job Object constants.  Kept here (rather than in provider orchestration)
# so every lifecycle action uses the same ownership primitive.
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
# the processor limit of a Self-check run's Job (the earlier implementation 3.5 ).
_JOB_OBJECT_LIMIT_AFFINITY = 0x00000010
# the RAM ceiling of a command's Job (F127-3): JobMemoryLimit over the committed memory of all members.
_JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
# the Job's completion port (F127-3): a member asking for memory over JobMemoryLimit gets a failed
# allocation and the Job posts JOB_OBJECT_MSG_JOB_MEMORY_LIMIT there -- the breach itself, not a
# reading of the peak.
_JOB_OBJECT_ASSOCIATE_COMPLETION_PORT_INFORMATION = 7
_JOB_OBJECT_MSG_JOB_MEMORY_LIMIT = 10
_CREATE_SUSPENDED = 0x00000004
_ERROR_ALREADY_EXISTS = 183
_PROCESS_DRAIN_GRACE_SEC = 3.0


class _JobBasicLimitInformation:
    """Factory namespace for the ctypes declarations, imported only on Windows."""

    @staticmethod
    def types():
        import ctypes
        from ctypes import wintypes

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]
        return ctypes, wintypes, JOBOBJECT_EXTENDED_LIMIT_INFORMATION


# JobObjectBasicProcessIdList: a read-only query, unrelated to the
# kill-boundary limit information above. JOBOBJECT_BASIC_PROCESS_ID_LIST is a
# variable-length struct -- the trailing array is sized per query attempt.
_JOB_OBJECT_BASIC_PROCESS_ID_LIST_CLASS = 3


class _JobBasicProcessIdList:
    """Factory namespace for the variable-length PID list struct, imported only on Windows."""

    @staticmethod
    def types(count: int):
        import ctypes
        from ctypes import wintypes

        class JOBOBJECT_BASIC_PROCESS_ID_LIST(ctypes.Structure):
            _fields_ = [
                ("NumberOfAssignedProcesses", wintypes.DWORD),
                ("NumberOfProcessIdsInList", wintypes.DWORD),
                ("ProcessIdList", ctypes.c_size_t * max(count, 1)),
            ]
        return ctypes, wintypes, JOBOBJECT_BASIC_PROCESS_ID_LIST


def job_affinity_mask(cpu_limit: int) -> int:
    """The lowest ``cpu_limit`` processors this process may use, as a Job affinity mask (first
    processor group). Raises when the limit is not a positive integer or exceeds them."""
    from flowgate.delivery.report.self_check.policy import processor_ids

    if not isinstance(cpu_limit, int) or isinstance(cpu_limit, bool) or cpu_limit < 1:
        raise ValueError(f"invalid cpu limit: {cpu_limit!r}")
    ids = processor_ids()
    if len(ids) < cpu_limit:
        raise OSError(f"cpu limit {cpu_limit} exceeds the {len(ids)} usable processors")
    mask = 0
    for bit in ids[:cpu_limit]:
        mask |= 1 << bit
    return mask


class WindowsProcessOwner:
    """Own one Windows subprocess attempt and all descendants via a Job Object.

    The child is created suspended, assigned before it can spawn descendants, then
    resumed.  If Job setup is unavailable the process is launched normally and the
    existing taskkill fallback remains available.
    """

    def __init__(self, run_id: Optional[str] = None, *, job_name: Optional[str] = None,
                 cpu_limit: Optional[int] = None, memory_limit: Optional[int] = None):
        self.run_id = run_id
        # A named Job (Self-check, the earlier change the earlier implementation) outlives this handle's owner in the
        # object namespace for as long as it has members, so a restarted server can open it.
        self.job_name = job_name
        # a Self-check run's reservation R. The Job's limit information
        # then also carries an affinity of R processors, set before any member exists, so the
        # whole tree runs on those R processors only. None (AI runs) sets no limit, as before.
        self.cpu_limit = cpu_limit
        # a command's RAM ceiling in bytes (F127-3): JobMemoryLimit, set with the other limits
        # before any member exists. None sets no ceiling, as before.
        self.memory_limit = memory_limit
        # whether the ceiling was set, with its completion port (the breach message). False with
        # ``memory_limit_error`` = it could not be: the Job still owns the tree with its other
        # limits, without RAM ceiling (``command_limits.Slot.drop_ram``).
        self.memory_limit_applied = False
        self.memory_limit_error: Optional[str] = None
        self._port = None
        self._port_lock = threading.Lock()
        self._memory_hit = False
        self.affinity_mask: Optional[int] = None
        self._handle_lock = threading.RLock()
        self.handle = None
        self._kernel32 = None
        self._suspended = False
        if os.name == "nt":
            self._create()

    @property
    def active(self) -> bool:
        return self.handle is not None

    def _log_failure(self, event: str) -> None:
        logger.warning("ai-invoke %s: %s", self.run_id, event, exc_info=True)

    def _create(self) -> None:
        try:
            # The limit's mask is decided before the Job exists: a limit that cannot be computed
            # fails with no handle (and no named Job) to leak.
            mask = None if self.cpu_limit is None else job_affinity_mask(self.cpu_limit)
            ctypes, wintypes, info_type = _JobBasicLimitInformation.types()
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            kernel32.SetInformationJobObject.argtypes = [
                wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
            ]
            kernel32.SetInformationJobObject.restype = wintypes.BOOL
            handle = kernel32.CreateJobObjectW(None, self.job_name)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            if self.job_name and ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
                # CreateJobObjectW opened somebody else's Job: never adopt it.
                kernel32.CloseHandle(handle)
                raise OSError(f"job name already in use: {self.job_name}")
            def set_limits(with_memory: bool) -> bool:
                info = info_type()
                info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                if mask is not None:
                    info.BasicLimitInformation.LimitFlags |= _JOB_OBJECT_LIMIT_AFFINITY
                    info.BasicLimitInformation.Affinity = mask
                if with_memory:
                    info.BasicLimitInformation.LimitFlags |= _JOB_OBJECT_LIMIT_JOB_MEMORY
                    info.JobMemoryLimit = int(self.memory_limit)
                return bool(kernel32.SetInformationJobObject(
                    handle, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)))

            if self.memory_limit:
                # The RAM ceiling with its breach message, or none at all: a ceiling nobody hears
                # about would fail allocations silently. Its failure never takes the Job down.
                if set_limits(True) and self._open_port(ctypes, wintypes, kernel32, handle):
                    self.memory_limit_applied = True
                else:
                    self.memory_limit_error = "job_memory_limit_failed"
                    logger.warning("ai-invoke %s: job_memory_limit_failed (error %s); the Job runs without RAM ceiling",
                                   self.run_id, ctypes.get_last_error())
            if not self.memory_limit_applied and not set_limits(False):
                error = ctypes.WinError(ctypes.get_last_error())
                self._close_port()
                if not kernel32.CloseHandle(handle):
                    self._log_failure("job_close_failed")
                raise error
            kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
            kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel32.TerminateJobObject.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
            kernel32.ResumeThread.restype = wintypes.DWORD
            self._kernel32 = kernel32
            self.handle = handle
            self.affinity_mask = mask
        except Exception:
            self._close_port()
            self.memory_limit_applied = False
            self.handle = None
            self._kernel32 = None
            self._log_failure("job_create_failed")
            logger.warning("ai-invoke %s: fallback_tree_kill", self.run_id)

    def _open_port(self, ctypes, wintypes, kernel32, handle) -> bool:
        """Associate the Job with a new completion port (its JOB_OBJECT_MSG_* messages)."""
        class JOBOBJECT_ASSOCIATE_COMPLETION_PORT(ctypes.Structure):
            _fields_ = [("CompletionKey", ctypes.c_void_p), ("CompletionPort", wintypes.HANDLE)]

        kernel32.CreateIoCompletionPort.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.c_size_t,
                                                    wintypes.DWORD]
        kernel32.CreateIoCompletionPort.restype = wintypes.HANDLE
        port = kernel32.CreateIoCompletionPort(wintypes.HANDLE(-1), None, 0, 1)
        if not port:
            return False
        assoc = JOBOBJECT_ASSOCIATE_COMPLETION_PORT(None, port)
        if not kernel32.SetInformationJobObject(handle, _JOB_OBJECT_ASSOCIATE_COMPLETION_PORT_INFORMATION,
                                                ctypes.byref(assoc), ctypes.sizeof(assoc)):
            kernel32.CloseHandle(port)
            return False
        kernel32.GetQueuedCompletionStatus.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(ctypes.c_size_t),
            ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD]
        kernel32.GetQueuedCompletionStatus.restype = wintypes.BOOL
        self._port = port
        return True

    def _close_port(self) -> None:
        with self._port_lock:
            port, self._port = self._port, None
        if port:
            try:
                import ctypes
                ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(port)
            except Exception:
                self._log_failure("job_port_close_failed")

    def memory_limit_hit(self, timeout_ms: int = 0) -> bool:
        """True once the Job posted JOB_OBJECT_MSG_JOB_MEMORY_LIMIT: a member asked for memory
        over the Job's ceiling. Waits up to ``timeout_ms`` for the first message, then reads what
        else is queued without waiting. Messages stay queued until read, so a command that ended
        before anyone looked is still judged."""
        if self._memory_hit:
            return True
        with self._port_lock:
            if self._memory_hit or not self._port:
                return self._memory_hit
            import ctypes
            from ctypes import wintypes
            wait = max(0, int(timeout_ms))
            while True:
                message, key, overlapped = wintypes.DWORD(), ctypes.c_size_t(), ctypes.c_void_p()
                if not self._kernel32.GetQueuedCompletionStatus(
                        self._port, ctypes.byref(message), ctypes.byref(key), ctypes.byref(overlapped), wait):
                    return self._memory_hit          # nothing (more) queued
                if message.value == _JOB_OBJECT_MSG_JOB_MEMORY_LIMIT:
                    self._memory_hit = True
                    return True
                wait = 0

    def creationflags(self, existing: int = 0) -> int:
        self._suspended = self.active
        return existing | (_CREATE_SUSPENDED if self._suspended else 0)

    def _resume(self, proc: subprocess.Popen) -> None:
        """Resume CREATE_SUSPENDED without relying on private Popen thread handles."""
        import ctypes
        from ctypes import wintypes

        class THREADENTRY32(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ThreadID", wintypes.DWORD), ("th32OwnerProcessID", wintypes.DWORD),
                ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
            ]

        self._kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        self._kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        self._kernel32.Thread32First.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        self._kernel32.Thread32First.restype = wintypes.BOOL
        self._kernel32.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        self._kernel32.Thread32Next.restype = wintypes.BOOL
        self._kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self._kernel32.OpenThread.restype = wintypes.HANDLE
        snapshot = self._kernel32.CreateToolhelp32Snapshot(0x00000004, 0)
        if snapshot == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = THREADENTRY32()
            entry.dwSize = ctypes.sizeof(entry)
            found = self._kernel32.Thread32First(snapshot, ctypes.byref(entry))
            while found:
                if entry.th32OwnerProcessID == proc.pid:
                    thread = self._kernel32.OpenThread(0x0002, False, entry.th32ThreadID)
                    if thread:
                        try:
                            if self._kernel32.ResumeThread(thread) == 0xFFFFFFFF:
                                raise ctypes.WinError(ctypes.get_last_error())
                        finally:
                            self._kernel32.CloseHandle(thread)
                        return
                found = self._kernel32.Thread32Next(snapshot, ctypes.byref(entry))
            raise RuntimeError("suspended process thread not found")
        finally:
            self._kernel32.CloseHandle(snapshot)

    def attach(self, proc: subprocess.Popen) -> bool:
        if not self.active:
            return False
        try:
            import ctypes
            if not self._kernel32.AssignProcessToJobObject(self.handle, proc._handle):
                raise ctypes.WinError(ctypes.get_last_error())
            proc._flowgate_process_owner = self
            return True
        except Exception:
            self._log_failure("job_assign_failed")
            logger.warning("ai-invoke %s: fallback_tree_kill", self.run_id)
            self.close()
            return False
        finally:
            if self._suspended:
                try:
                    self._resume(proc)
                except Exception:
                    logger.warning("ai-invoke %s: process_resume_failed", self.run_id,
                                   exc_info=True)
                    # Never leave a CREATE_SUSPENDED child waiting for the watchdog.
                    # The caller's finally owns termination and handle cleanup.
                    raise RuntimeError("unable to resume CLI process") from None
                finally:
                    self._suspended = False

    def terminate(self) -> bool:
        with self._handle_lock:
            if not self.active:
                return False
            try:
                if not self._kernel32.TerminateJobObject(self.handle, 1):
                    import ctypes
                    raise ctypes.WinError(ctypes.get_last_error())
                return True
            except Exception:
                self._log_failure("job_terminate_failed")
                return False

    def close(self) -> None:
        with self._handle_lock:
            if not self.active:
                return
            handle = self.handle
            try:
                if not self._kernel32.CloseHandle(handle):
                    import ctypes
                    raise ctypes.WinError(ctypes.get_last_error())
            except Exception:
                self._log_failure("job_close_failed")
            else:
                self.handle = None
        self._close_port()

    def memory_peak(self) -> Optional[int]:
        """The Job's peak committed memory in bytes (PeakJobMemoryUsed), or None if unavailable."""
        with self._handle_lock:
            if not self.active:
                return None
            try:
                ctypes, wintypes, info_type = _JobBasicLimitInformation.types()
                info = info_type()
                self._kernel32.QueryInformationJobObject.argtypes = [
                    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                    wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                ]
                self._kernel32.QueryInformationJobObject.restype = wintypes.BOOL
                if not self._kernel32.QueryInformationJobObject(
                        self.handle, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                        ctypes.byref(info), ctypes.sizeof(info), None):
                    return None
                return int(info.PeakJobMemoryUsed)
            except Exception:
                return None

    def process_ids(self) -> Optional[frozenset]:
        """Read-only PID membership of this Job Object, or None if unavailable.

        queried under the SAME `_handle_lock` as `terminate()`/`close()` so a
        query never races handle teardown. `JOBOBJECT_BASIC_PROCESS_ID_LIST` is a
        variable-length struct -- when the job holds more processes than the buffer has
        room for, Win32 does NOT necessarily return TRUE with a truncated list: it commonly
        returns FALSE (`GetLastError() == ERROR_MORE_DATA`) while still filling in
        `NumberOfAssignedProcesses` with the true count. Both shapes -- a successful call
        reporting more assigned processes than the buffer holds, and a failed call whose
        error is specifically `ERROR_MORE_DATA` -- are buffer-too-small and are regrown and
        retried; any other failure is a real query error.
        """
        _ERROR_MORE_DATA = 234
        with self._handle_lock:
            if not self.active:
                return None
            try:
                import ctypes
                count = 64
                for _ in range(4):
                    ctypes_mod, wintypes, list_type = _JobBasicProcessIdList.types(count)
                    buf = list_type()
                    self._kernel32.QueryInformationJobObject.argtypes = [
                        wintypes.HANDLE, ctypes_mod.c_int, ctypes_mod.c_void_p,
                        wintypes.DWORD, ctypes_mod.POINTER(wintypes.DWORD),
                    ]
                    self._kernel32.QueryInformationJobObject.restype = wintypes.BOOL
                    ok = self._kernel32.QueryInformationJobObject(
                        self.handle, _JOB_OBJECT_BASIC_PROCESS_ID_LIST_CLASS,
                        ctypes_mod.byref(buf), ctypes_mod.sizeof(buf), None,
                    )
                    assigned = buf.NumberOfAssignedProcesses
                    if not ok:
                        error = ctypes_mod.get_last_error()
                        if error == _ERROR_MORE_DATA and assigned > count:
                            count = assigned
                            continue
                        raise ctypes_mod.WinError(error)
                    if assigned > count:
                        count = assigned
                        continue
                    in_list = buf.NumberOfProcessIdsInList
                    return frozenset(int(buf.ProcessIdList[i]) for i in range(in_list))
                return None
            except Exception:
                self._log_failure("job_query_pid_list_failed")
                return None


def probe_job_memory_limit() -> Optional[str]:
    """Windows: None when a Job's memory ceiling with its breach message can be set here (tried on
    an empty, unnamed Job, closed at once), else the reason (``memory_limit.status``)."""
    if os.name != "nt":
        return "unsupported_platform"
    owner = WindowsProcessOwner("command-memory-probe", memory_limit=64 * 1024 * 1024)
    try:
        if not owner.active:
            return "job_object_unavailable"
        if not owner.memory_limit_applied:
            return owner.memory_limit_error or "job_memory_limit_failed"
        return None
    finally:
        owner.close()


def communicate_with_cleanup(
    proc: subprocess.Popen,
    owner: WindowsProcessOwner,
    *,
    input=None,
    timeout: Optional[float] = None,
    drain_grace: float = _PROCESS_DRAIN_GRACE_SEC,
):
    """communicate(), but bound inherited-pipe EOF after the tracked process exits."""
    if os.name != "nt" and not owner.active:
        return proc.communicate(input=input, timeout=timeout)

    # One communicator per Popen, including timeout/error recovery. Calling
    # communicate again while its first invocation still owns stdin/readers races
    # pipe closure and loses output. Reuse the same completion state instead.
    state = getattr(proc, "_flowgate_drain_state", None)
    if state is None:
        result: dict = {}
        done = threading.Event()

        def _communicate() -> None:
            try:
                result["value"] = proc.communicate(input=input)
            except BaseException as exc:
                result["error"] = exc
            finally:
                done.set()

        thread = threading.Thread(target=_communicate, name="flowgate-process-drain", daemon=True)
        state = (result, done, thread)
        proc._flowgate_drain_state = state
        try:
            thread.start()
        except BaseException:
            del proc._flowgate_drain_state
            raise
    result, done, thread = state
    started = time.monotonic()
    exited_at = None
    while not done.wait(0.05):
        now = time.monotonic()
        if timeout is not None and now - started >= timeout:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        if proc.poll() is not None:
            exited_at = exited_at or now
            if now - exited_at >= drain_grace:
                logger.warning(
                    "ai-invoke %s: pipe drain exceeded %ss after launcher exit; "
                    "terminating owned descendants", owner.run_id, drain_grace,
                )
                kill_process_tree(proc)
                if not done.wait(5):
                    raise subprocess.TimeoutExpired(proc.args, timeout)
                break
        else:
            exited_at = None
    if "error" in result:
        raise result["error"]
    return result.get("value", (None, None))


# Child environment policies. The server's own
# os.environ carries its signing key, token/Agent peppers, storage encryption keys and DB
# credentials (stg.py/dev.py load_dotenv, config.py mirroring, docker-entrypoint exports);
# none of that may reach a child by inheritance. Only the INHERITED part is filtered --
# what a caller passes explicitly (FLOWGATE_TOKEN, FLOWGATE_SCRATCH, FLOWGATE_TEST_*, ...)
# is its own contract and is applied unchanged on top.
CHILD_ENV_POLICY_CLI = "cli"
CHILD_ENV_POLICY_DEFAULT = "default"

# "default" (tests, gates, command runs, Spec execution): everything but server secrets.
# FLOWGATE_* covers the token/Agent peppers, *_ENCRYPT_KEY(_PREV), the evaluation HMAC key
# and the internal paths (FLOWGATE_STORAGE_DIR, FLOWGATE_PROJECT_ROOT_OVERRIDE_*).
_SERVER_SECRET_NAMES = frozenset({"SECRET_KEY"})
_SERVER_SECRET_PREFIXES = ("FLOWGATE_", "DB_")

# "cli" (AI CLIs and command templates that may launch one): an allowlist. Shell/executable
# resolution (Windows needs SYSTEMROOT/COMSPEC/PATHEXT), the home/profile directories the
# CLI's own login lives under, locale, proxy/CA, and named vendor credentials -- whole
# vendor prefixes (GH_*, GITHUB_*, ...) are deliberately NOT passed.
_CLI_ENV_NAMES = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "SHELL", "OS",
    "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL", "PROCESSOR_REVISION",
    "NUMBER_OF_PROCESSORS", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
    "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432", "COMPUTERNAME",
    "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "ALLUSERSPROFILE", "PUBLIC", "USER", "USERNAME", "LOGNAME", "USERDOMAIN",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR",
    "TMP", "TEMP", "TMPDIR",
    "LANG", "LANGUAGE", "TZ", "TERM", "COLORTERM",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CONFIG_DIR",
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
    "OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_HOME",
    "COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN",
})
_CLI_ENV_PREFIXES = ("LC_",)
# Operator escape hatch for a host-specific variable a CLI needs: a comma-separated list
# of names, read from the real OS environment only. It can never re-admit a server secret.
CLI_ENV_PASSTHROUGH_VAR = "FLOWGATE_CLI_ENV_PASSTHROUGH"


def _is_server_secret(upper_key: str) -> bool:
    return upper_key in _SERVER_SECRET_NAMES or upper_key.startswith(_SERVER_SECRET_PREFIXES)


def _cli_passthrough(base) -> frozenset:
    raw = next((v for k, v in base.items() if k.upper() == CLI_ENV_PASSTHROUGH_VAR), "")
    names = {name.strip().upper() for name in raw.split(",") if name.strip()}
    return frozenset(name for name in names if not _is_server_secret(name))


def _inherits(upper_key: str, policy: str, passthrough: frozenset) -> bool:
    if _is_server_secret(upper_key):
        return False
    if policy == CHILD_ENV_POLICY_DEFAULT:
        return True
    return (upper_key in _CLI_ENV_NAMES or upper_key.startswith(_CLI_ENV_PREFIXES)
            or upper_key in passthrough)


def child_env(
    extra: Optional[dict[str, str]] = None,
    *,
    policy: str = CHILD_ENV_POLICY_DEFAULT,
    base=None,
) -> dict[str, str]:
    """The complete env for a child: filtered inheritance, registered variables, explicit keys.

    `base` (default os.environ) is filtered by `policy`; key names compare upper-cased, as
    Windows does. The administrator-registered variables (server-secret names excluded) are
    applied next under both policies (one spelling per upper-cased name), then `extra`
    unfiltered exactly as before registration existed: every `extra` key is kept as given
    and an earlier key that differs only in case is dropped. Finally the registered PATH
    directories are prepended to the resulting PATH in their saved order, with the PATH
    spellings merged into one key. With nothing registered (or the lookup failing) the
    result is the filtered inheritance plus `extra` alone, identical to the pre-registration
    behaviour.
    """
    if policy not in (CHILD_ENV_POLICY_CLI, CHILD_ENV_POLICY_DEFAULT):
        raise ValueError(f"unknown child env policy: {policy!r}")
    base = os.environ if base is None else base
    passthrough = _cli_passthrough(base) if policy == CHILD_ENV_POLICY_CLI else frozenset()
    env = {key: value for key, value in base.items()
           if _inherits(key.upper(), policy, passthrough)}
    registered_vars, registered_dirs = _registered_env()
    if registered_vars:
        _overlay(env, {key: value for key, value in registered_vars.items()
                       if not _is_server_secret(key.upper())})
    if extra:
        explicit = {key.upper() for key in extra}
        env = {key: value for key, value in env.items() if key.upper() not in explicit}
        env.update(extra)
    if registered_dirs:
        _prepend_path(env, registered_dirs)
    return env


def _overlay(env: dict[str, str], values: dict[str, str]) -> None:
    """Apply `values` on `env`, keeping one spelling per upper-cased name.

    Case variants inside `values` collapse to the last one; any `env` key that differs
    from an applied key only in case is dropped.
    """
    resolved: dict[str, tuple[str, str]] = {}
    for key, value in values.items():
        resolved.pop(key.upper(), None)
        resolved[key.upper()] = (key, value)
    for key in [key for key in env if key.upper() in resolved]:
        del env[key]
    env.update(resolved.values())


def _path_entry_key(entry: str) -> str:
    return os.path.normcase(os.path.normpath(entry)) if entry else entry


def _prepend_path(env: dict[str, str], dirs: list[str]) -> None:
    """Put `dirs` at the very front of the final PATH, in their saved order, once each.

    A registered directory already on PATH moves to the front; the remaining entries keep
    their order. Every case spelling of PATH collapses into one key so the directories reach
    the variable command lookup actually reads: a lone spelling (Windows `Path`) is kept,
    otherwise the key is `PATH`. The base value is `PATH` when present, else the last
    spelling seen; `PATH` is created if absent.
    """
    front: list[str] = []
    front_keys: set[str] = set()
    for dir_ in dirs:
        if not dir_:
            continue
        key = _path_entry_key(dir_)
        if key in front_keys:
            continue
        front_keys.add(key)
        front.append(dir_)
    if not front:
        return
    spellings = [key for key in env if key.upper() == "PATH"]
    if "PATH" in spellings:
        current = env["PATH"]
    else:
        current = env[spellings[-1]] if spellings else ""
    path_key = spellings[0] if len(spellings) == 1 else "PATH"
    for key in spellings:
        del env[key]
    rest = ([entry for entry in current.split(os.pathsep)
             if not entry or _path_entry_key(entry) not in front_keys] if current else [])
    env[path_key] = os.pathsep.join(front + rest)


def _registered_env() -> tuple[dict[str, str], list[str]]:
    """Administrator-registered variables and PATH directories for every child.

    Read on each call so an edit applies to the next spawn. When the store is not ready or
    a query fails the child runs on the inherited environment alone (one warning line).
    """
    try:
        from flowgate.workspace.project.repository import env_vars, system_paths

        return dict(env_vars.get_all_as_map() or {}), list(system_paths.list_dirs() or [])
    except Exception as exc:
        logger.warning("child env: registered variables/PATH unavailable, using inherited env only (%s)",
                       type(exc).__name__)
        return {}, []


def popen_kwargs(
    root: Path,
    env: Optional[dict[str, str]],
    *,
    include_stdio: bool = True,
    policy: str = CHILD_ENV_POLICY_DEFAULT,
) -> dict:
    """Popen kwargs that guarantee the child owns a fresh process group.

    CREATE_NEW_PROCESS_GROUP (nt) / start_new_session (posix) is what makes
    kill_process_tree able to reap grandchildren (node/agent workers) instead
    of only the shell. `env` is ALWAYS set explicitly (child_env under `policy`):
    leaving it out would let Popen inherit the server environment unfiltered.
    """
    kwargs = {
        "cwd": str(root),
        "shell": True,
    }
    if include_stdio:
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE
    kwargs["env"] = child_env(env, policy=policy)
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return kwargs


def user_service_linger() -> bool | None:
    """Read the service user's systemd linger flag, without running a user-supplied command."""
    try:
        proc = subprocess.run(
            ["loginctl", "show-user", str(os.getuid()), "-p", "Linger"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        if proc.returncode == 0:
            for line in (proc.stdout or "").splitlines():
                if line == "Linger=yes":
                    return True
                if line == "Linger=no":
                    return False
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        pass  # No loginctl, unsupported host, or timeout.
    return None


def kill_process_tree(proc: subprocess.Popen) -> None:
    """Force-terminate proc and every descendant using its ownership boundary."""
    owner = getattr(proc, "_flowgate_process_owner", None)
    if owner is not None and owner.active:
        if owner.terminate():
            return
        logger.warning("ai-invoke %s: fallback_tree_kill", owner.run_id)
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=10,
            )
        except Exception:
            logger.warning("taskkill failed for process %s", proc.pid, exc_info=True)
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                logger.warning("process kill failed for %s", proc.pid, exc_info=True)
        return

    # Linux: a descendant can leave the launcher's process group -- the Claude CLI starts
    # every shell command it runs with its own session (setsid), so `bash` / `sleep` /
    # a build it launched would survive killpg(proc.pid) re-parented to PID 1 (F137
    # discard on a running card). Freeze and collect the whole descendant tree from
    # /proc first; the group kill below then only catches what that walk could not see.
    escaped: frozenset = frozenset()
    if sys.platform.startswith("linux") and _is_real_pid(proc.pid):
        try:
            escaped = _linux_freeze_process_tree(proc.pid)
        except Exception:
            logger.warning("process tree walk failed for %s", proc.pid, exc_info=True)
            escaped = frozenset()

    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except Exception:
        logger.warning("process group kill failed for %s", proc.pid, exc_info=True)
        try:
            proc.kill()
        except Exception:
            logger.warning("process kill failed for %s", proc.pid, exc_info=True)
    for pid in escaped:
        _signal_pid(pid, signal.SIGKILL)


# Rounds of "read /proc -> SIGSTOP what is new" before the kill. A frozen process cannot
# fork, so each round can only find children forked before their parent was stopped; the
# tree normally settles in one or two rounds.
_TREE_FREEZE_ROUNDS = 8


def _is_real_pid(pid) -> bool:
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 1


def _signal_pid(pid: int, sig: int) -> None:
    try:
        os.kill(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass
    except OSError:
        logger.warning("signal %s to process %s failed", sig, pid, exc_info=True)


def _linux_proc_stat(pid: int) -> Optional[tuple[int, int, int]]:
    """(ppid, pgid, sid) of *pid* read from `/proc/<pid>/stat`, or None if it is gone."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    # field 2 (comm) is parenthesised and may itself contain spaces or ')'.
    end = data.rfind(b")")
    if end < 0:
        return None
    fields = data[end + 1:].split()
    try:
        return int(fields[1]), int(fields[2]), int(fields[3])
    except (IndexError, ValueError):
        return None


def _linux_process_table() -> Optional[dict[int, tuple[int, int, int]]]:
    """{pid: (ppid, pgid, sid)} for every readable `/proc` entry, or None if unreadable."""
    try:
        entries = os.listdir("/proc")
    except OSError:
        return None
    table = {}
    for name in entries:
        if not name.isdigit():
            continue
        stat = _linux_proc_stat(int(name))
        if stat is not None:
            table[int(name)] = stat
    return table


def _linux_tree_members(root_pid: int, table: dict[int, tuple[int, int, int]]) -> set[int]:
    """root_pid, everything in its group/session, every descendant by parent link, and the
    group/session members of any of those (a process whose intermediate parent already
    exited is re-parented to PID 1 but still shares the group of a live `setsid` member)."""
    children: dict[int, list[int]] = {}
    for pid, (ppid, _pgid, _sid) in table.items():
        children.setdefault(ppid, []).append(pid)
    members: set[int] = set()
    leaders = {root_pid}
    while leaders:
        frontier = [pid for pid, (_ppid, pgid, sid) in table.items()
                    if pid not in members and (pgid in leaders or sid in leaders)]
        frontier.extend(pid for pid in leaders if pid in table and pid not in members)
        found: set[int] = set()
        while frontier:
            pid = frontier.pop()
            if pid in members or pid in found:
                continue
            found.add(pid)
            frontier.extend(children.get(pid, ()))
        members |= found
        leaders = found
    members.discard(os.getpid())
    members.discard(1)
    members.discard(0)
    return members


def _linux_freeze_process_tree(root_pid: int) -> frozenset:
    """SIGSTOP root_pid's whole descendant tree (see `_linux_tree_members`) and return it.

    The caller SIGKILLs every returned PID; a stopped process cannot fork, exit by itself
    or be re-parented away mid-walk, so the set it kills is the set it froze.
    """
    stopped: set[int] = set()
    for _ in range(_TREE_FREEZE_ROUNDS):
        table = _linux_process_table()
        if table is None:
            break
        fresh = _linux_tree_members(root_pid, table) - stopped
        if not fresh:
            break
        for pid in fresh:
            _signal_pid(pid, signal.SIGSTOP)
        stopped |= fresh
    return frozenset(stopped)


def _linux_process_group_snapshot(pgid: int) -> Optional[frozenset]:
    """PIDs whose process group equals *pgid*, or None if `/proc` is unreadable.

    `pgid` is `proc.pid` itself -- `popen_kwargs` starts the CLI provider with
    `start_new_session=True`, which makes the launcher the leader of a brand-new session
    and process group, and `kill_process_tree` already reaps that same boundary with
    `os.killpg(proc.pid, ...)`. A PID that exits mid-enumeration is a normal race, not a
    failure -- it is simply skipped.
    """
    try:
        entries = os.listdir("/proc")
    except OSError:
        return None
    pids = set()
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            if os.getpgid(pid) == pgid:
                pids.add(pid)
        except (ProcessLookupError, PermissionError, OSError):
            continue
    return frozenset(pids)


def process_tree_snapshot(proc: subprocess.Popen) -> Optional[frozenset]:
    """Read-only PID-set snapshot of proc's ownership boundary.

    Windows reads the Job Object `owner.attach()` already assigned the process to;
    Linux reads `/proc` + `os.getpgid()` against the launcher's own PID, the same
    process-group boundary `kill_process_tree` uses. Any other POSIX -- and any
    Windows run whose Job Object never attached -- has no ownership primitive to read
    and returns None; callers must treat None as "unknown", never as "empty".
    """
    owner = getattr(proc, "_flowgate_process_owner", None)
    if owner is not None:
        return owner.process_ids()
    if sys.platform.startswith("linux"):
        return _linux_process_group_snapshot(proc.pid)
    return None


def _decode_candidates() -> tuple[str, ...]:
    """Encodings to try, in order, for child-process output on this host.

    On Windows the console codepage comes FIRST. cmd.exe and
    most native tools emit the ANSI/OEM codepage (cp949, cp932, cp1252 ...), and a short
    run of those bytes is often accidentally valid UTF-8 — trying UTF-8 first therefore
    succeeds with mojibake rather than failing over. os.device_encoding(1) returns None
    when stdout is redirected (which it is, whenever the server runs as a service), so
    'mbcs' — the process ANSI codepage — is the reliable fallback.
    """
    if os.name == "nt":
        return (os.device_encoding(1) or "mbcs", "utf-8")
    return ("utf-8", os.device_encoding(1) or "mbcs")


def safe_decode(data) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    for enc in _decode_candidates():
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")


def read_tail(path: Path, chars: int) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    return text[-chars:]


def unc_safe_shell(cmd: str, root: Path) -> tuple[str, Optional[str]]:
    r"""Make (cmd, cwd) safe to hand to a ``shell=True`` child on Windows.

    cmd.exe refuses a UNC path (``\\host\share\...``) as its current directory:
    it prints a localized "UNC paths are not supported" message and
    silently resets CWD to ``C:\Windows``, breaking every relative path the
    command relies on. When *root* is a UNC path we
    therefore do NOT pass it to cmd.exe as ``cwd``; instead we prefix ``pushd``,
    which maps the share to a temporary drive letter and cd's into it. The temp
    mapping is released automatically when the ``cmd /c`` session exits, so no
    trailing ``popd`` is needed — and because ``&&`` leaves the command last on
    the line its exit code is preserved. Returns ``(effective_cmd, effective_cwd)``;
    ``effective_cwd`` is None on the UNC path so Popen inherits the server's own
    (local) working directory before pushd relocates.

    POSIX shells and local / mapped-drive roots are returned unchanged.
    """
    root_str = str(root)
    if os.name == "nt" and root_str.startswith("\\\\"):
        return f'pushd "{root_str}" && {cmd}', None
    return cmd, root_str


def run_command(
    cmd: str,
    root: Path,
    timeout: int,
    env: Optional[dict[str, str]],
) -> tuple[bool, Optional[int], str]:
    """Run cmd to completion with a hard timeout.

    Returns (timed_out, exit_code, combined_output). On timeout the whole
    process tree is killed and any partial output is recovered — the exact
    mechanics test_run_service._run_shell_command has always used.
    """
    eff_cmd, eff_cwd = unc_safe_shell(cmd, root)
    kwargs = {
        "shell": True,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    kwargs.update(popen_kwargs(root, env, include_stdio=False))
    kwargs["cwd"] = eff_cwd

    proc = subprocess.Popen(eff_cmd, **kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        kill_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except Exception:
            stdout = getattr(exc, "output", None)
            stderr = getattr(exc, "stderr", None)
        output = safe_decode(stdout) + safe_decode(stderr)
        return True, None, output

    output = safe_decode(stdout) + safe_decode(stderr)
    return False, proc.returncode, output
