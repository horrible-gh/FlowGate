"""POSIX self-check process owner.  Stdin EOF means the server disappeared."""
from __future__ import annotations

import json
import os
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


def _tail(pipe, output: bytearray, progress=None) -> None:
    while True:
        chunk = getattr(pipe, "read1", pipe.read)(8192)
        if not chunk:
            return
        output.extend(chunk)
        if progress is not None:
            progress.add(len(chunk))
        if len(output) > LIMIT:
            del output[:-LIMIT]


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
    """(F127-3) The child's step right before exec: move itself into the command's cgroup v2
    (``memory.max`` = its RAM ceiling), so the target and everything under it are inside from
    their first instruction while this supervisor stays outside and survives an out-of-memory end.
    None = no cgroup. The supervisor has no other thread yet, so the step is safe to run there."""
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
    if joiner is not None:
        exec_args["preexec_fn"] = joiner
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
        if pinned is not None:
            os.close(pinned)
    # Read before anything can reap the target: the identity every later signal is checked
    # against, and the one the server records (its own read could meet a reused PID).
    leader_start = executor.start_identity(proc.pid)
    out, err = bytearray(), bytearray()
    def report(count):
        _progress_frame(count)
    # Threads only count bytes. The main thread emits protocol frames after started,
    # so concurrent stdout/stderr can never interleave JSON or overtake the handshake.
    class Counter(executor.OutputProgress):
        def add(self, count):
            with self.lock:
                self.total += count
    progress = Counter()
    threads = [threading.Thread(target=_tail, args=(pipe, dest, progress), daemon=True)
               for pipe, dest in ((proc.stdout, out), (proc.stderr, err))]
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
                  "stderr_tail": bytes(err).decode("utf-8", "ignore")}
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
