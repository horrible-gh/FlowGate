"""What guards a Self-check run while it executes and after it ends: the process controls,
the runtime folder cleanup, the attempt lock, the processor reservation, the process tree
settle and the cancel / lease watchers, the G lock keeper, the process ownership records,
the lock release at the end of a run, and the helpers of recovery and the reaper.

Split out of ``service.py``, which imports every name here back, so
``flowgate.delivery.report.self_check.service`` still exports them. This module must not
import ``service``.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
from flowgate.delivery.report.self_check import executor as executor
from flowgate.delivery.report.self_check import gate as gate
from flowgate.delivery.report.self_check import proof as proof
from flowgate.delivery.report.self_check import result as result_block
from flowgate.delivery.report.self_check import policy as policy
from flowgate.infra.git.locks import manager as lock_manager
from flowgate.infra.storage import filesystem as storage_fs
from flowgate.delivery.report.self_check.service_view import SelfCheckError, _ACTIVE, _emit, summary

# The logger of ``service.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.report.self_check.service")


_controls: dict[str, tuple[executor.ProcessControl, threading.Event]] = {}
_controls_lock = threading.RLock()


def _cleanup_runtime(runtime: Path, run_id: str, *, tracked: bool = True) -> None:
    """Remove a run's own folder (HOME, TMP, caches): ``{work}/test/run/<run>`` , inside its
    ``run`` folder only. A failure is recorded as ``cleanup_pending``; the queue's maintenance pass
    removes it with the run's capture (``tr_self_check_queue.cleanup_snapshot``)."""
    from flowgate.delivery.report.self_check import queue as queue
    try:
        if runtime.parent.name != queue.RUN_DIR:
            raise storage_fs.TreeDeleteRefused("outside_allowed_root")
        storage_fs.remove_managed_tree(runtime, runtime.parent, missing_ok=True)
    except Exception as exc:
        error = "runtime_cleanup_failed code=%s errno=%s winerror=%s" % (
            getattr(exc, "code", "cleanup_failed"), getattr(exc, "errno", None),
            getattr(exc, "winerror", None),
        )
        _log.warning("scratch cleanup failed: owner=self-check id=%s stage=runtime %s path=%s",
                     run_id, error, runtime.name)
        if tracked:
            try:
                db_runs.set_cleanup_result(run_id, cleanup_pending=True, cleanup_error=error)
            except Exception:
                _log.warning("scratch cleanup state failed: owner=self-check id=%s stage=cleanup_result",
                             run_id)


def _attempt_lock(ctx: lock_manager.ExecutionContext, project_id: str, attempt_id: str) -> str:
    """the attempt's W -- the lock its source writes take (graph_run.workspace
    .mutation, W alone, no G) -- held for the run, so the tree under test is not written
    meanwhile. It follows the run's G: released with it once the tree is proved empty,
    protected with it while not (``_hold_unsettled``, ``_finish``), and freed by recovery /
    the reaper / re-verification with it (``lock_manager.selfcheck_release_recovered``).
    Stored as ``holder_kind='selfcheck'`` under the run's holder (``scr:<run_id>``), so a
    stale reclaim passes the Self-check gate (owner and tree proved), never the instance
    state alone."""
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    branch = merge_target.GRAPH_ATTEMPT_BRANCH_PREFIX + merge_target.workspace_key(attempt_id)
    try:
        outcome = lock_manager.acquire("W", project_id, target_key=branch, holder_kind="selfcheck",
                                       mode="selfcheck_start", ctx=ctx)
    except lock_manager.LockProgramError as exc:
        raise SelfCheckError(500, "selfcheck_internal_error") from exc
    if not outcome.ok:
        raise SelfCheckError(409, "selfcheck_source_busy",
                             details={"attempt_id": attempt_id, **lock_manager.outcome_details(outcome)})
    return outcome.lock_key


def _source_fields(before: dict, after: dict) -> dict:
    return {"source_head_after": after["head"], "source_branch_after": after["branch"],
            "source_refs_hash_after": after["refs_hash"], "source_index_hash_after": after["index_hash"],
            "source_status_hash_after": after["status_hash"], "index_lock_after": int(after["index_lock"]),
            "source_changed_during_run": before["status_hash"] != after["status_hash"],
            "worktree_state_changed": any(before[k] != after[k] for k in ("head", "branch", "refs_hash", "index_hash", "index_lock"))}


def _reservation(share: int, granted: int | None, capacity: tuple[int, int]) -> dict:
    """The start response's account of the reservation (D 5): asked, granted, and why lower."""
    limit, serial_reserve = capacity
    lowered = None
    if granted is not None and granted < share:
        lowered = "host_limit" if granted == limit else "host_capacity"
    return {"requested": share, "granted": granted, "limit": limit, "serial_reserve": serial_reserve,
            "cpu_limit": granted, "lowered": lowered}


def _reserved_cpus(run_id: str) -> int | None:
    """The run's reservation as stored with its row; the executor limits the tree to it."""
    value = (db_runs.get_run(run_id) or {}).get("cpu_reservation")
    return value if isinstance(value, int) and value >= 1 else None


def _settle_tree(run_id: str, row: dict | None, ownership: dict) -> bool:
    """(②): the run's whole tree -- named Job, or target group plus run
    marker -- is proved empty, after a verified kill of what is still its own. The owning
    server is this one, so no server proof is needed. False = members remain or unseen.

    Without ``row`` (spawn() or mark_running failed) the stored row -- its owner_marker was
    written before the spawn -- plus what spawn learnt (``ownership``) is what is proved."""
    try:
        record = dict(row or db_runs.get_run(run_id) or {})
        if not record.get("owner_marker"):
            record["owner_marker"] = proof.owner_marker(run_id)
        record.update({key: value for key, value in ownership.items() if value is not None})
        record["self_check_run_id"] = run_id
        # A process can disappear during a host-wide marker scan. Keep the worker and its
        # result until a fresh observation settles the uncertainty, instead of immediately
        # handing a completed command to restart recovery. UNKNOWN never authorizes release.
        deadline = time.monotonic() + 3.0
        observed = proof.terminate_tree(record)
        while observed.state == proof.UNKNOWN and time.monotonic() < deadline:
            threading.Event().wait(0.1)
            observed = proof.terminate_tree(record)
        if observed.state != proof.ABSENT:
            _log.warning("selfcheck %s: process tree still %s (%s)", run_id, observed.state, observed.detail)
        return observed.state == proof.ABSENT
    except Exception:
        _log.warning("selfcheck %s: process tree check failed", run_id, exc_info=True)
        return False


def _cancel_poll_sec() -> float:
    try:
        from flowgate.shared import fixed_tuning
        value = float(fixed_tuning.override("FLOWGATE_SELFCHECK_CANCEL_POLL_SEC") or 2.0)
    except ValueError:
        value = 2.0
    return max(0.2, min(30.0, value))


def _watch_cancel(run_id: str, control: executor.ProcessControl, cancelled: threading.Event) -> threading.Event:
    """(b): while the worker waits for its child, poll the row's
    ``cancel_requested`` -- a cancel that reached another server, or this one without the
    control, still stops the run. Returns the stop event the worker sets when it is done."""
    stop = threading.Event()

    def loop() -> None:
        while not stop.wait(_cancel_poll_sec()):
            if cancelled.is_set():
                return
            try:
                requested = (db_runs.get_run(run_id) or {}).get("cancel_requested")
            except Exception:
                continue
            if requested and not stop.is_set():
                cancelled.set()
                try:
                    control.cancel()
                except Exception:
                    _log.warning("selfcheck %s: cancel from the watcher failed", run_id, exc_info=True)
                return

    threading.Thread(target=loop, daemon=True, name=f"selfcheck-cancel-watch-{run_id}").start()
    return stop


class _LockKeeper:
    """What a run does once its G heartbeat is declared lost.

    ``_Heartbeats._lost`` drops the hold from the heartbeat for good, so without this the run
    goes on with an expired, unprotected G. ``lost`` is the context's ``on_lock_lost``; it
    marks the hold LOSING and starts one retry loop (``lock_manager.selfcheck_regain``) that
    ends in one of:

    - HELD: the same epoch/holder row was still there and its heartbeat is renewed (a);
    - PROTECTED: the row is ours but could not be renewed, so it is marked protected -- no
      one reclaims or takes it; ``_finish`` deletes it once the tree is proved empty (b;
      ``release()`` never deletes a protected row);
    - GONE: no row of this epoch/holder -- another holder may be in the worktree. The run
      is cancelled; ``_finish`` records ``failed(selfcheck_lock_lost)`` once the tree is
      proved empty, else holds it like any unsettled run (c).

    The worker never decides on a loss the keeper is still judging: ``resolve`` closes the
    keeper (no later outcome can change the state it returns), waits for a judgement in
    flight and judges a loss not settled yet itself; one the store cannot settle is
    UNCONFIRMED and the run is held, not ended.

    It complements the reclaim gate and replaces nothing of it: the gate keeps a
    live owner's G from being deleted, this shortens the time that G stays expired."""

    HELD, LOSING, PROTECTED, GONE, UNCONFIRMED = "held", "losing", "protected", "gone", "unconfirmed"
    _RESOLVE_ATTEMPTS = 3

    def __init__(self, run_id: str, ctx: lock_manager.ExecutionContext, lock_key: str):
        self.run_id, self.ctx, self.lock_key = run_id, ctx, lock_key
        self.state = self.HELD
        self._stop = threading.Event()
        self._guard = threading.Lock()
        self._judging = threading.Lock()       # one selfcheck_regain and its outcome at a time
        self._closed = False
        self._resolved = False
        self._thread: threading.Thread | None = None

    def lost(self, _ctx, _held) -> None:
        with self._guard:
            if self._closed:
                return
            if self.state == self.HELD:
                self.state = self.LOSING
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._loop, daemon=True,
                                            name=f"selfcheck-lock-keeper-{self.run_id}")
            self._thread.start()

    def _regain(self) -> str | None:
        try:
            return lock_manager.selfcheck_regain(self.ctx, self.lock_key)
        except Exception:
            _log.warning("selfcheck %s: regaining its Group lock failed", self.run_id, exc_info=True)
            return None

    def _loop(self) -> None:
        while not self._stop.is_set():
            with self._judging:
                if self._closed:
                    return
                outcome = self._regain()
                if outcome is not None:
                    self._settle(outcome, act=not self._closed)
                    return
            if self._stop.wait(lock_manager.heartbeat_interval_sec()):
                return

    def _settle(self, outcome: str, *, act: bool) -> None:
        """Record a judgement (under ``_judging``); ``act`` = the run still goes: cancel it on GONE."""
        with self._guard:
            if outcome == lock_manager.SELFCHECK_RENEWED:
                self.state = self.HELD
            elif outcome == lock_manager.SELFCHECK_PROTECTED:
                self.state = self.PROTECTED
            else:
                self.state = self.GONE
        if outcome == lock_manager.SELFCHECK_RENEWED:
            _log.warning("selfcheck %s: Group lock heartbeat renewed after it was lost", self.run_id)
            return
        if outcome == lock_manager.SELFCHECK_PROTECTED:
            _log.warning("selfcheck %s: Group lock could not be renewed; kept protected until the run ends",
                         self.run_id)
            return
        _log.error("selfcheck %s: Group lock is gone; the run is cancelled", self.run_id)
        if not act:
            return
        try:
            db_runs.request_cancel(self.run_id)
        except Exception:
            _log.warning("selfcheck %s: recording the cancel failed", self.run_id, exc_info=True)
        with _controls_lock:
            item = _controls.get(self.run_id)
        if item:
            item[1].set()
            item[0].cancel()

    def resolve(self) -> str:
        """The hold's final state, for the worker's terminal decision (after the tree proof).

        Closes the keeper first, so nothing it learns afterwards changes what the worker acts
        on; waits for a judgement in flight; then a loss not settled yet (LOSING, or
        ``ctx.lock_lost`` without a callback, e.g. the instance declared dead) is judged here,
        a few times. HELD / PROTECTED / GONE, or UNCONFIRMED when the store could not tell --
        the caller then holds the run. Idempotent."""
        with self._guard:
            self._closed = True
        self._stop.set()
        with self._judging:
            if not self._resolved:
                self._resolved = True
                with self._guard:
                    unsettled = self.state == self.LOSING or (self.state == self.HELD and self.ctx.lock_lost)
                if unsettled:
                    outcome = None
                    for attempt in range(self._RESOLVE_ATTEMPTS):
                        outcome = self._regain()
                        if outcome is not None:
                            break
                        if attempt + 1 < self._RESOLVE_ATTEMPTS:
                            time.sleep(min(0.5, lock_manager.heartbeat_interval_sec()))
                    if outcome is None:
                        with self._guard:
                            self.state = self.UNCONFIRMED
                        _log.error("selfcheck %s: whether its Group lock is still held cannot be read; "
                                   "the run is held", self.run_id)
                    else:
                        self._settle(outcome, act=False)
            with self._guard:
                return self.state

    def stop(self) -> None:
        with self._guard:
            self._closed = True
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)


def _lock_state(keeper: "_LockKeeper | None") -> str:
    return keeper.resolve() if keeper is not None else _LockKeeper.HELD


_OWNERSHIP_KEYS = ("process_owner_kind", "target_pid", "target_start_identity",
                   "supervisor_pid", "supervisor_start_identity")


def _store_ownership(run_id: str, ownership: dict, claim: str | None = None) -> None:
    fields = {key: ownership[key] for key in _OWNERSHIP_KEYS if ownership.get(key) is not None}
    if fields and not db_runs.record_spawn_ownership(run_id, claim=claim, **fields):
        raise SelfCheckError(500, "selfcheck_state_conflict")


def _record_spawn(run_id: str, claim: str | None = None, lease_lost: threading.Event | None = None):
    """``executor.spawn``'s ``record``: the pre-spawn stamp, then each process as
    soon as it exists, so the stored row never proves more absent than the spawn knows.

    : a queue run's stamp is fenced to the worker's ``claim``; a worker whose lease
    keeper already saw the claim lost (``lease_lost``) does not even try. Either way the spawn
    fails before its first Popen (``OwnershipError(created=False)``)."""
    def record(stage: str, ownership: dict) -> None:
        if stage == "spawning":
            if lease_lost is not None and lease_lost.is_set():
                raise SelfCheckError(409, "selfcheck_state_conflict")
            try:
                marked = db_runs.mark_spawn_started(run_id, ownership["process_owner_kind"], claim=claim)
            except db_runs.SelfCheckQuotaExhausted as exc:
                raise SelfCheckError(409, exc.code) from exc
            if not marked:
                raise SelfCheckError(500, "selfcheck_state_conflict")
            return
        _store_ownership(run_id, ownership, claim)

    return record


#: recovery_reason of a run whose G loss could not be judged before its terminal write.
LOCK_UNCONFIRMED = "lock_unconfirmed"


def _hold_unsettled(ctx: lock_manager.ExecutionContext, lock_key: str, run_id: str,
                    ownership: dict | None = None, reason: str = proof.TREE_UNPROVEN,
                    attempt_lock: str | None = None, claim: str | None = None) -> None:
    """No finish_* and no release while the tree is not proved empty (L 2.24.2: the Group's
    G stays as a protected row; only this Group is blocked). What the spawn learnt is
    stored first: a later reaper proves the tree from the stored row only.

    a Graph attempt run's W (``attempt_lock``) is protected the same way -- the
    attempt's source writes take that W alone, so a protected G does not keep them out of a
    tree the run's processes may still be in. Recovery, the reaper and re-verification free
    both once the tree is proved empty (``lock_manager.selfcheck_release_recovered``)."""
    if ownership:
        try:
            _store_ownership(run_id, ownership, claim)
        except Exception:
            _log.warning("selfcheck %s: storing the spawn's process records failed", run_id, exc_info=True)
    # a queue run (``ctx`` None) holds no lock; its stored reservation is the one
    # execution slot that stays taken while recovery_incomplete.
    for key in (attempt_lock, lock_key):
        if ctx is not None and key is not None and ctx.find_held(key) is not None:
            lock_manager.protect(ctx, key, "selfcheck_reap_unconfirmed")
    recovering = db_runs.mark_recovering(run_id, claim=claim)
    if recovering:
        db_runs.mark_recovery_incomplete(run_id, reason)


def _claim_lost(run_id: str, claim: str | None) -> bool:
    """: whether a queue worker's claim is gone (handed over after its lease lapsed,
    or the run ended). A worker in that state spawned nothing (the spawn stamp and a hand-over
    exclude each other) and must not write anything on the run any more."""
    if claim is None:
        return False
    try:
        return not db_runs.claim_held(run_id, claim)
    except Exception:
        _log.warning("selfcheck %s: reading its queue claim failed", run_id, exc_info=True)
        return False


def _watch_lease(control: executor.ProcessControl, cancelled: threading.Event,
                 lease_lost: threading.Event) -> threading.Event:
    """: stop this worker's own child when its lease keeper reports the claim lost.
    Uses the worker's own ``control`` (never the shared ``_controls`` map, which a worker that
    took the run over may have filled). Returns the stop event the worker sets when done."""
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            if lease_lost.wait(0.5):
                if not stop.is_set() and not cancelled.is_set():
                    cancelled.set()
                    try:
                        control.cancel()
                    except Exception:
                        _log.warning("selfcheck: stopping a child after its claim was lost failed", exc_info=True)
                return

    threading.Thread(target=loop, daemon=True, name="selfcheck-lease-watch").start()
    return stop


def _exec_target(command: policy.ResolvedCommand) -> executor.ExecTarget | None:
    """The checked real file the spawn runs (``policy.resolve_command`` records it with its device
    and inode). None for a command without one -- a request queued before it was recorded, or a
    stand-in command -- which spawns its path as before."""
    target, target_id = getattr(command, "target", ""), getattr(command, "target_id", None)
    if not target or not target_id:
        return None
    return executor.ExecTarget(str(target), int(target_id[0]), int(target_id[1]))


def _changed_target_code(command: policy.ResolvedCommand) -> str:
    """The refusal code of a spawn whose checked file changed after the run's pre-spawn check
    (``executor.TargetChanged``): what the path leads to now decides it as in
    ``policy.confirm_target`` -- ``selfcheck_program_denied`` for a refused name,
    ``selfcheck_executable_not_found`` otherwise (also when it leads back to the checked file:
    the spawn found something else there)."""
    try:
        policy.confirm_target(command)
    except policy.PolicyError as exc:
        return exc.code
    except Exception:
        _log.warning("selfcheck: reading a changed executable target failed", exc_info=True)
    return "selfcheck_executable_not_found"


def _finish_locks(run_id: str, ctx: lock_manager.ExecutionContext, lock_key: str, runtime: Path,
                  terminal: dict | None, keeper: "_LockKeeper | None", attempt_lock: str | None) -> None:
    """The end of ``_finish`` for a run that holds its Group's G (a pre-queue worktree run)."""
    current = db_runs.get_run(run_id)
    if current and current.get("error_code") == "selfcheck_marked_ended":
        lock_manager.selfcheck_release_recovered(current["project_id"], current["group_id"], run_id)
        return
    if ctx.lock_lost:
        _log.warning("selfcheck %s lost its Group lock during the run", run_id)
    # A missing terminal commit keeps the Group lock (protected) for startup recovery.
    # an attempt run's W follows its G -- released only with a terminal write
    # (made after the tree proof), else protected with it; an unsettled run's W was
    # protected by _hold_unsettled already.
    if terminal is not None:
        if attempt_lock is not None and ctx.find_held(attempt_lock) is not None:
            lock_manager.release(ctx, attempt_lock)
        if ctx.find_held(lock_key) is not None:
            lock_manager.release(ctx, lock_key)
        if keeper is not None and keeper.state == _LockKeeper.PROTECTED:
            # release() never deletes a protected row (L 2.5.4). The keeper protected this
            # run's own G after its heartbeat could not be renewed; the tree was proved
            # empty before the terminal write, so the holder's row goes now.
            try:
                lock_manager.selfcheck_release_recovered(terminal["project_id"], terminal["group_id"], run_id)
            except Exception:
                _log.warning("selfcheck %s: releasing its protected Group lock failed", run_id, exc_info=True)
        _emit(terminal)
        _cleanup_runtime(runtime, run_id)
    else:
        for key in (attempt_lock, lock_key):
            if key is not None and ctx.find_held(key) is not None:
                lock_manager.protect(ctx, key, "selfcheck_terminal_unrecorded")


def _record_result_summary(run_id: str, terminal: dict) -> None:
    """(D 3.2): summarize the result block of a run that completed normally, from the
    tail already stored with its terminal record. The terminal record is written first; a
    summary that cannot be made or stored is logged and never touches it."""
    try:
        summary, environment = result_block.summarize(terminal.get("stdout_tail"), terminal.get("exit_code"))
        db_runs.record_result_summary(run_id, result_block.dumps(summary), result_block.dumps(environment))
    except Exception:
        _log.warning("selfcheck %s: result block summary not recorded", run_id, exc_info=True)


def _is_queue_run(row: dict) -> bool:
    """a queue run (snapshot, no G); a pre-queue run has no ``enqueued_at``."""
    return bool(row.get("enqueued_at"))


def _release_recovered(row: dict, finished: dict) -> None:
    """After a recovered terminal write: a pre-queue run's G is deleted; a queue run holds no
    lock, its snapshot is removed (``cleanup_pending`` when that fails)."""
    if _is_queue_run(row):
        from flowgate.delivery.report.self_check import queue as queue
        queue.cleanup_snapshot(finished)
        queue.wake()
        return
    try:
        lock_manager.selfcheck_release_recovered(row["project_id"], row["group_id"], row["self_check_run_id"])
    except Exception:
        _log.warning("selfcheck %s: releasing Group lock failed", row["self_check_run_id"], exc_info=True)


def _end_recovered(row: dict) -> dict | None:
    """End a recovering run after owner/tree proof; never requeue its old snapshot.

    Cancel requests end cancelled; other interrupted executions end failed with
    interrupted_by_restart. Return None if the terminal CAS loses.
    """
    rid = row["self_check_run_id"]
    finished = (db_runs.finish_recovered_cancelled(rid) if row.get("cancel_requested")
                else db_runs.finish_recovered_interrupted(rid))
    if finished is None:
        return None
    _release_recovered(row, finished)
    _emit(finished)
    return finished


def _hold_recovery_incomplete(row: dict, reason: str, fallback: set[str]) -> None:
    rid, project_id, group_id = row["self_check_run_id"], row["project_id"], row["group_id"]
    incomplete = db_runs.mark_recovery_incomplete(rid, reason)
    if incomplete:
        _emit(incomplete)
    if _is_queue_run(row):
        # no Group lock to protect -- only this run's slot (its reservation) stays
        # taken while recovery_incomplete; the reaper proves it again every tick.
        return
    if not lock_manager.selfcheck_ensure_protected(project_id, group_id, rid):
        _log.warning("selfcheck %s: G protection not written; recovery_incomplete keeps "
                     "the Group closed", rid)
        fallback.add(project_id)


def _reap_terminal_g(lock: dict) -> bool:
    """A protected Self-check G whose run has ended (the gate protected it while the tree
    was not proved empty): deleted once the tree is proved empty. An ended run spawns
    nothing more, so no server proof is needed (gate table, terminal rows). a
    protected attempt W of such a run is reached the same way and freed with its G."""
    rid = gate.run_id_of(lock)
    run = db_runs.get_run(rid) if rid else None
    if run is None or run["status"] in _ACTIVE:
        return False
    if run.get("error_code") != "selfcheck_marked_ended" and proof.tree_state(run).state != proof.ABSENT:
        return False
    lock_manager.selfcheck_release_recovered(run["project_id"], run["group_id"], rid)
    _log.warning("selfcheck %s: ended run's protected G released, tree proved empty", rid)
    return True
