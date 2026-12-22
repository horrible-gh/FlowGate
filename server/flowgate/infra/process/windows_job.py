"""Windows Job Object ownership of a child process tree, and the Job memory-ceiling probe.

Moved out of ``process_runner`` unchanged; ``process_runner`` imports these names back, so
``from flowgate.infra.process.process_runner import WindowsProcessOwner`` keeps working.
No process is started here: ``process_runner`` starts them.
"""
from __future__ import annotations

import logging
import os
import subprocess
import threading
from typing import Optional

# Kept under the name of the module these functions came from.
logger = logging.getLogger("flowgate.infra.process.process_runner")

# Windows Job Object constants.  Kept here (rather than in provider orchestration)
# so every lifecycle action uses the same ownership primitive.
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
# the processor limit of a Self-check run's Job (the earlier implementation 3.5 ).
_JOB_OBJECT_LIMIT_AFFINITY = 0x00000010
# the RAM ceiling of a command's Job: JobMemoryLimit over the committed memory of all members.
_JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
# the Job's completion port: a member asking for memory over JobMemoryLimit gets a failed
# allocation and the Job posts JOB_OBJECT_MSG_JOB_MEMORY_LIMIT there -- the breach itself, not a
# reading of the peak.
_JOB_OBJECT_ASSOCIATE_COMPLETION_PORT_INFORMATION = 7
_JOB_OBJECT_MSG_JOB_MEMORY_LIMIT = 10
_CREATE_SUSPENDED = 0x00000004
_ERROR_ALREADY_EXISTS = 183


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
        # a command's RAM ceiling in bytes: JobMemoryLimit, set with the other limits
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
