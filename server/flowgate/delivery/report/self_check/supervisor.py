"""POSIX self-check process owner.  Stdin EOF means the server disappeared."""
from __future__ import annotations

import base64
import json
import os
import select
import selectors
import signal
import subprocess
import sys
import threading
import time

from flowgate.delivery.report.self_check import executor as executor
from flowgate.delivery.report.self_check import proof as proof

LIMIT = 65536
EMPTY, OWNED, UNPROVEN = "empty", "owned", "unproven"


def _progress_frame(count: int) -> bool:
    """A small atomic pipe write, or a dropped optional sample under backpressure.

    The timeout/cancel loop must never block behind a server that stopped reading
    telemetry. Later frames are cumulative; handshake/final result stay unchanged.
    """
    frame = (json.dumps({"event": "progress", "output_bytes": count}) + "\n").encode("utf-8")
    fd = sys.stdout.fileno()
    blocking = os.get_blocking(fd)
    try:
        os.set_blocking(fd, False)
        return os.write(fd, frame) == len(frame)
    except BlockingIOError:
        return False
    finally:
        os.set_blocking(fd, blocking)


def _tail(pipe, output: bytearray, progress=None, raw: "executor.OutputLines | None" = None) -> None:
    while True:
        chunk = getattr(pipe, "read1", pipe.read)(8192)
        if not chunk:
            return
        output.extend(chunk)
        if raw is not None:
            raw.add(chunk)   # the evidence lines, as the bytes written
        if progress is not None:
            progress.add(len(chunk))
        if len(output) > LIMIT:
            del output[:-LIMIT]


def _exit_waiter(pid: int):
    """a call that blocks until ``pid`` exits and does not reap it (the pinned leader keeps its PID
    for the group checks), made ready before the target may run. ``waitid(WNOWAIT)`` (Linux, the BSDs);
    a kqueue exit note (macOS, which has no waitid), registered here so an exit after this cannot be missed.
    None when the platform offers neither."""
    if hasattr(os, "waitid"):
        return lambda: os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
    if hasattr(select, "kqueue"):
        queue = select.kqueue()
        try:
            queue.control([select.kevent(pid, filter=select.KQ_FILTER_PROC,
                                         flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                         fflags=select.KQ_NOTE_EXIT)], 0)
        except OSError:
            queue.close()
            return None

        def wait():
            try:
                return queue.control(None, 1)
            finally:
                queue.close()
        return wait
    return None


class ExitClock:
    """the target's execution time, on the boundaries of its run.

    The target's last step before its exec (``preexec``) sends its PID and waits at a gate. This clock's
    thread, already started, makes the exit waiter for that PID ready (``_exit_waiter``), notes ``began``
    and opens the gate: the target runs no instruction of the command before ``began``. The thread then
    blocks on the waiter and notes ``ended`` when the kernel reports the exit -- the waiter is ready before
    the target can run, so an exit is never noted late because nothing was waiting yet (a short command
    included). Nothing of the spawn handshake, the server's records, the group cleanup or the pipe joins
    is inside. ``duration_ms()`` is None when the exit could not be watched (no waiter on the platform, the
    target never reached its gate, a failed wait).
    """

    def __init__(self):
        self.began = None
        self.ended = None
        self._pid_r, self._pid_w = os.pipe()
        self._gate_r, self._gate_w = os.pipe()
        self._thread = threading.Thread(target=self._watch, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def preexec(self, before=None):
        """The child's step right before exec: ``before`` (the cgroup join: the target is inside its limit
        from its first instruction) first, then the PID out and the wait at the gate. It only writes and
        reads pipes. A closed gate (the clock's thread gone) lets the target run unmeasured."""
        pid_w, gate_r = self._pid_w, self._gate_r

        def step() -> None:
            if before is not None:
                before()
            try:
                os.write(pid_w, str(os.getpid()).encode("ascii"))
                os.read(gate_r, 1)
            except OSError:
                pass
        return step

    def spawned(self) -> None:
        """In this process once Popen returned or raised: drop its copies of the child's ends, so a child
        that never reached its gate reads as end of file in the clock's thread."""
        for fd in (self._pid_w, self._gate_r):
            try:
                os.close(fd)
            except OSError:
                pass

    def _watch(self) -> None:
        sent, wait = b"", None
        try:
            try:
                sent = os.read(self._pid_r, 32)
                wait = _exit_waiter(int(sent)) if sent else None
            except (OSError, ValueError):
                wait = None
            if sent:
                # The gate opens whatever happened above: a child waiting there must never hang its Popen.
                # (A write, not a close: the child holds a copy of the gate's write end until its exec.)
                self.began = time.monotonic()
                os.write(self._gate_w, b"1")
            if wait is None:
                return
            try:
                wait()
            except OSError:
                return
            self.ended = time.monotonic()
        finally:
            for fd in (self._gate_w, self._pid_r):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def duration_ms(self, timeout: float = 1) -> int | None:
        self._thread.join(timeout=timeout)
        if self.began is None or self.ended is None:
            return None
        return max(0, int((self.ended - self.began) * 1000))


def _leader_exited(proc: subprocess.Popen) -> bool:
    """Has the target (the group leader) exited? Asked WITHOUT reaping it: while
    the leader is unreaped its PID -- and so the group's number -- cannot be reused, so a
    group found under that number is still the one the target's setsid made."""
    if proc.returncode is not None:
        return True
    if hasattr(os, "waitid"):
        try:
            return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
        except ChildProcessError:
            pass
    return proc.poll() is not None   # reaps: _group() treats the group as unproven from here


def _group(proc: subprocess.Popen, leader_start: str | None) -> str:
    """EMPTY: no live member is left. OWNED: every member is proved this run's by the shared
    rule (proof.posix_group_members: every /proc entry read, session = pgid, started no
    earlier than the recorded leader, the leader PID still the leader). UNPROVEN: anything
    else -- including a reaped leader, whose PID may already name another process's group."""
    if proc.returncode is not None:
        return UNPROVEN
    state, members, owned = proof.posix_group_members(proc.pid, leader_start)
    if state not in (proof.MATCH, proof.ABSENT) or not owned:
        return UNPROVEN
    exited = _leader_exited(proc)
    if proc.returncode is not None:
        return UNPROVEN
    live = []
    for pid in members:
        if pid == proc.pid:
            if not exited:
                live.append(pid)
            continue
        # Reap only adopted group members, never the pinned leader. Otherwise
        # their zombies keep the owned group present through both deadlines.
        try:
            reaped, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            reaped = 0  # not our child: retain it in the ownership decision
        if not reaped:
            live.append(pid)
    return OWNED if live else EMPTY


def _signal_group(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except OSError:
        pass


def _signal_leader(pid: int, sig: int) -> None:
    try:
        os.kill(pid, sig)   # unreaped (checked by the caller): the PID is still the target's
    except OSError:
        pass


def _terminate(proc: subprocess.Popen, leader_start: str | None) -> None:
    """Stop the target's whole process group (pgid = target PID, start_new_session), then
    reap the target.

    The direct child exiting first is not the end: its descendants keep the group (and
    possibly the worktree) alive, so the group decides, never poll() alone. Every signal is
    preceded by the ownership check (:func:`_group`); a group that is not proved this run's
    gets no group signal -- only the unreaped target itself is signalled -- and what is left
    keeps the service's tree proof MATCH/UNKNOWN, so the run stays protected. A target
    already reaped gets nothing at all: its number may name someone else's group now.
    """
    if proc.returncode is not None:
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        state = _group(proc, leader_start)
        if state == OWNED:
            _signal_group(proc.pid, sig)
            done = lambda: _group(proc, leader_start) != OWNED  # noqa: E731
        elif state == UNPROVEN and proc.returncode is None and not _leader_exited(proc):
            _signal_leader(proc.pid, sig)
            done = lambda: _leader_exited(proc)  # noqa: E731
        else:
            break
        deadline = time.monotonic() + 3
        while not done() and time.monotonic() < deadline:
            time.sleep(.05)
    proc.wait()


def _limit(cpu_limit) -> frozenset | None:
    """(the earlier implementation 3.5 ): narrow this supervisor to the lowest
    ``cpu_limit`` processors it may use before the target exists; the target and its
    descendants inherit the set. None = no limit. Raises when it cannot be set exactly."""
    if cpu_limit is None:
        return None
    current = sorted(os.sched_getaffinity(0))
    if not isinstance(cpu_limit, int) or isinstance(cpu_limit, bool) or not 1 <= cpu_limit <= len(current):
        raise OSError(f"cpu limit {cpu_limit!r} cannot be set on {len(current)} processors")
    allowed = frozenset(current[:cpu_limit])
    os.sched_setaffinity(0, allowed)
    if frozenset(os.sched_getaffinity(0)) != allowed:
        raise OSError("cpu limit not applied")
    return allowed


def _cgroup_joiner(path):
    """ The child's step right before exec: move itself into the command's cgroup v2
    (``memory.max`` = its RAM ceiling), so the target and everything under it are inside from
    their first instruction while this supervisor stays outside and survives an out-of-memory end.
    None = no cgroup. The supervisor's only other thread then is the exit clock's (
    ``ExitClock``), blocked in a pipe read and holding no lock the child needs, so the step is safe
    to run there."""
    if not path:
        return None
    procs = os.path.join(path, "cgroup.procs")

    def join() -> None:
        fd = os.open(procs, os.O_WRONLY)
        try:
            os.write(fd, b"0")
        finally:
            os.close(fd)
    return join


def _tasks(pid: int) -> list[int]:
    """Every thread of ``pid``. Linux keeps the processor set per thread (sched_setaffinity(2),
    NOTES), and ``sched_getaffinity(pid)`` answers for the main thread only, so each task under
    /proc/<pid>/task is checked. Without that listing (process gone, no /proc) the PID alone."""
    try:
        tids = [int(name) for name in os.listdir(f"/proc/{pid}/task") if name.isdigit()]
    except OSError:
        tids = []
    return tids or [pid]


def _widened(proc: subprocess.Popen, leader_start: str | None, allowed: frozenset, run_id: str | None,
             started_at: float | None = None) -> bool:
    """A thread of a process of the run -- the target's group or a carrier of the run marker --
    runs on a processor outside ``allowed`` (POSIX lets a thread widen its own set). A thread
    gone or unreadable meanwhile is skipped: the residual limit of the POSIX ownership."""
    _state, members, _owned = proof.posix_group_members(proc.pid, leader_start)
    pids = set(members)
    if run_id:
        pids.update(proof.marker_scan(run_id, started_at)[1])
    for pid in pids:
        for tid in _tasks(pid):
            try:
                if not frozenset(os.sched_getaffinity(tid)) <= allowed:
                    return True
            except OSError:
                continue
    return False


def _enable_subreaper() -> bool:
    """Best effort: unsupported platforms keep the original ownership path."""
    if getattr(sys, "platform", "") != "linux":
        return False
    try:
        # Check before enabling adoption: kernels without CONFIG_PROC_CHILDREN
        # must keep the original path, rather than enter an unfinishable drain.
        _adopted_children()
        import ctypes
        return ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0
    except (AttributeError, OSError):
        return False


def _adopted_children() -> list[int]:
    """Kernel-maintained direct children (ppid == our PID), across all threads.

    Read failures propagate: an incomplete listing must never prove emptiness.
    Used before Popen for capability detection, and after leader reaping for cleanup.
    """
    children = set()
    for tid in os.listdir("/proc/self/task"):
        try:
            with open(f"/proc/self/task/{tid}/children", encoding="ascii") as stream:
                children.update(int(pid) for pid in stream.read().split())
        except FileNotFoundError:
            if tid == str(os.getpid()):
                raise
            # An exiting reader thread cannot own the target launched by main.
    return sorted(children)


def _drain_adopted() -> bool:
    """TERM, then KILL adopted descendants, reaping zombies and repeat adoptions.

    waitpid confirms each PID is still our child before signalling. A live child
    cannot have its PID reused until this sole reaper waits for it.
    """
    try:
        for sig, grace in ((signal.SIGTERM, .3), (signal.SIGKILL, .7)):
            deadline = time.monotonic() + grace
            while True:
                for pid in _adopted_children():
                    try:
                        reaped, _ = os.waitpid(pid, os.WNOHANG)
                        if not reaped:
                            os.kill(pid, sig)
                    except (ChildProcessError, ProcessLookupError):
                        continue
                # ECHILD is the authoritative empty proof, including zombies and
                # children reparented during this pass. Reap all exited children.
                while True:
                    try:
                        pid, _ = os.waitpid(-1, os.WNOHANG)
                    except ChildProcessError:
                        return True
                    if pid == 0:
                        break
                if time.monotonic() >= deadline:
                    break
                time.sleep(.02)
    except OSError:
        return False
    return False


def main() -> None:
    subreaper = _enable_subreaper()
    payload = json.loads(sys.stdin.buffer.readline())
    try:
        allowed = _limit(payload.get("cpu_limit"))
    except Exception:
        # No tree without its limit: the server reads anything but "started" as an owner failure.
        sys.stdout.write(json.dumps({"event": "limit_failed"}) + "\n")
        sys.stdout.flush()
        return
    if payload.get("hold"):
        # The server decides now whether the target may start (executor.spawn's ``start``). Anything but "go",
        # its end of file included, ends this supervisor before any target exists.
        sys.stdout.write(json.dumps({"event": "ready"}) + "\n")
        sys.stdout.flush()
        if sys.stdin.buffer.readline().strip() != b"go":
            return
    run_id = (payload.get("env") or {}).get(proof.MARKER_ENV)
    started_at = time.time()  # before spawning any target descendants
    # The checked real file (executor.ExecTarget), proved and pinned here -- in the process that
    # starts the target, right before its Popen. argv[0] stays the found path; the kernel runs the
    # pinned file, so a link retargeted or a file replaced after the request's checks is never run.
    try:
        exec_args, pinned = executor.target_popen_args(payload.get("target"))
    except executor.TargetChanged:
        # No target: the server reads this as a refused spawn, not as an owner failure.
        sys.stdout.write(json.dumps({"event": "target_changed"}) + "\n")
        sys.stdout.flush()
        return
    joiner = _cgroup_joiner(payload.get("cgroup"))
    # the target's execution time (ExitClock): its gate step runs last before the exec, after the
    # cgroup join; the clock's thread is started before the Popen so it is waiting when the target reaches it.
    clock = ExitClock()
    exec_args["preexec_fn"] = clock.preexec(joiner)
    clock.start()
    try:
        proc = subprocess.Popen(payload["argv"], shell=False, cwd=payload["cwd"], env=payload["env"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=True, **exec_args)
    except subprocess.SubprocessError:
        if joiner is None:
            raise
        # The child could not join its cgroup and ran nothing: no tree without its limit.
        sys.stdout.write(json.dumps({"event": "limit_failed"}) + "\n")
        sys.stdout.flush()
        return
    finally:
        clock.spawned()
        if pinned is not None:
            os.close(pinned)
    # Read before anything can reap the target: the identity every later signal is checked
    # against, and the one the server records (its own read could meet a reused PID).
    leader_start = executor.start_identity(proc.pid)
    out, err = bytearray(), bytearray()
    out_raw, err_raw = executor.OutputLines(), executor.OutputLines()
    def report(count):
        _progress_frame(count)
    # Threads only count bytes. The main thread emits protocol frames after started,
    # so concurrent stdout/stderr can never interleave JSON or overtake the handshake.
    class Counter(executor.OutputProgress):
        def add(self, count):
            with self.lock:
                self.total += count
    progress = Counter()
    threads = [threading.Thread(target=_tail, args=(pipe, dest, progress, raw), daemon=True)
               for pipe, dest, raw in ((proc.stdout, out, out_raw), (proc.stderr, err, err_raw))]
    for thread in threads:
        thread.start()
    sys.stdout.write(json.dumps({"event": "started", "pid": proc.pid, "start_identity": leader_start}) + "\n")
    sys.stdout.flush()
    progress.callback = report
    progress.sent = 0
    selector = selectors.DefaultSelector()
    selector.register(sys.stdin.buffer, selectors.EVENT_READ)
    timeout_seconds = payload["timeout_seconds"]
    deadline = None if timeout_seconds == 0 else time.monotonic() + timeout_seconds
    reason = None
    try:
        while not _leader_exited(proc):
            progress.flush()
            if deadline is not None and time.monotonic() >= deadline:
                reason = "timeout"
                break
            if allowed is not None and _widened(proc, leader_start, allowed, run_id, started_at):
                reason = "cpu_limit"
                break
            events = selector.select(.2 if deadline is None else min(.2, max(0, deadline - time.monotonic())))
            if events:
                command = sys.stdin.buffer.readline()
                reason = "cancel" if command.strip() == b"cancel" else "server_lost"
                break
    finally:
        selector.close()
        # Whatever ended the run (exit, cancel, timeout, server loss, an error here), the
        # group's leftovers go before the result: they may hold the pipes and the worktree.
        # The target is reaped only inside _terminate, after the group is handled.
        try:
            _terminate(proc, leader_start)
        except Exception:
            pass
        duration_ms = clock.duration_ms()     # the target's exit is long noted by now
        children_empty = None
        if subreaper:
            children_empty = proc.returncode is not None and _drain_adopted()
        for thread in threads:
            thread.join(timeout=5)
        progress.flush()
        result = {"event": "result", "exit_code": proc.returncode,
                  "timed_out": reason == "timeout", "cancelled": reason == "cancel",
                  "cpu_limit_violated": reason == "cpu_limit",
                  "stdout_tail": bytes(out).decode("utf-8", "ignore"),
                  "stderr_tail": bytes(err).decode("utf-8", "ignore"),
                  "duration_ms": duration_ms,
                  "stdout_raw": base64.b64encode(out_raw.value()).decode("ascii"),
                  "stderr_raw": base64.b64encode(err_raw.value()).decode("ascii")}
        if subreaper:
            result.update(subreaper_enabled=True, children_empty=children_empty)
        try:
            sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except BrokenPipeError:
            pass
        # Stay visible to the existing tree proof until ownership is empty.
        # In particular, losing the server must not orphan uncollected children.
        while subreaper and not children_empty:
            time.sleep(.2)
            try:
                _terminate(proc, leader_start)
                children_empty = proc.returncode is not None and _drain_adopted()
            except Exception:
                children_empty = False


if __name__ == "__main__":
    main()
