"""Advisory self-check lifecycle.

a request is queued (``tr_self_check_queue``) with a snapshot of the managed worktree
and executes in that snapshot without the Group lock. Runs admitted before the queue (worktree
runs under G, ``enqueued_at IS NULL``) keep their recovery rules below."""
from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import threading
from pathlib import Path

# First, as before the split: ``service_target`` imports the document and project repositories
# ahead of everything else, which loads the server packages in the same order as before.
from flowgate.delivery.report.self_check.service_target import (  # noqa: F401 (re-exported)
    _HOST_PATH, _document, draft_target, _attempt_target, _attempt_worktree, _worktree, available,
    availability, is_canonical_run, REQUEST_FIELDS, _validate_request, _requested_share, start, start_draft,
    _start, _admit, read, list_runs, read_draft, list_draft_runs, list_group_draft_runs, group_project,
    link_draft_runs,
)
from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
from flowgate.delivery.report.self_check import executor as executor
from flowgate.delivery.report.self_check import progress as progress
from flowgate.delivery.report.self_check import gate as gate
from flowgate.delivery.report.self_check import proof as proof
from flowgate.delivery.report.self_check import policy as policy
from flowgate.infra.git.locks import manager as lock_manager
from flowgate.delivery.report.self_check.service_view import (  # noqa: F401 (re-exported)
    SelfCheckError, _BEARER_RE, _SECRET_RE, _emit, _redact, public, _ACTIVE, summary, _REASON_CODES,
    _already_running, _with_baseline, stop_deadline, stop_overdue, stop_reason, _worker_alive, group_draft_run,
    group_run, group_active_runs,
)
from flowgate.delivery.report.self_check.service_guard import (  # noqa: F401 (re-exported)
    _controls, _controls_lock, _cleanup_runtime, _attempt_lock, _source_fields, _reservation, _reserved_cpus,
    _settle_tree, _cancel_poll_sec, _watch_cancel, _LockKeeper, _lock_state, _OWNERSHIP_KEYS, _store_ownership,
    _record_spawn, LOCK_UNCONFIRMED, _hold_unsettled, _claim_lost, _watch_lease, _exec_target,
    _changed_target_code, _finish_locks, _record_result_summary, _is_queue_run, _release_recovered,
    _end_recovered, _hold_recovery_incomplete, _reap_terminal_g,
)

_log = logging.getLogger(__name__)


#: the probe runs without any lock now; it must not refresh the index (git status).
_GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0"}


def _git(root: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", str(root), *args], shell=False, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=15, check=False, env={**os.environ, **_GIT_ENV})
    if result.returncode != 0:
        raise SelfCheckError(500, "selfcheck_state_probe_failed")
    return result.stdout


def _probe(root: Path) -> dict:
    head = _git(root, "rev-parse", "HEAD").decode("ascii").strip()
    branch_result = subprocess.run(["git", "-C", str(root), "symbolic-ref", "--short", "-q", "HEAD"],
                                   shell=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
                                   env={**os.environ, **_GIT_ENV})
    if branch_result.returncode not in (0, 1):
        raise SelfCheckError(500, "selfcheck_state_probe_failed")
    branch = branch_result.stdout.decode("utf-8", "replace").strip() or None
    status = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    index = _git(root, "diff", "--cached", "--binary", "--no-ext-diff")
    refs = _git(root, "for-each-ref", "--sort=refname", "--format=%(refname) %(objectname)")
    git_path = _git(root, "rev-parse", "--git-path", "index.lock").decode("utf-8", "replace").strip()
    lock_path = Path(git_path)
    if not lock_path.is_absolute():
        lock_path = root / lock_path
    digest = lambda data: hashlib.sha256(data).hexdigest()
    return {"head": head, "branch": branch, "status_hash": digest(status),
            "index_hash": digest(index), "refs_hash": digest(refs), "index_lock": lock_path.exists()}


def _finish(run_id: str, ctx: lock_manager.ExecutionContext | None, lock_key: str | None, root: Path | None,
            before: dict, runtime: Path, command: policy.ResolvedCommand, args: list[str], cwd: Path,
            env: dict[str, str], timeout: int, keeper: "_LockKeeper | None" = None,
            attempt_lock: str | None = None, spawned: threading.Event | None = None,
            claim: str | None = None, lease_lost: threading.Event | None = None,
            locale: str | None = None) -> None:
    """``spawned`` (a Graph attempt run): set once the spawn is over -- the child
    exists and the run is marked running, or the spawn failed.

    a queue run passes ``ctx``/``lock_key``/``root`` as None -- no lock is held and
    the tree under test is its snapshot, which nothing writes, so its identity after the run is
    the one recorded when the snapshot was taken (``before``). A forced stop
    (``tr_self_check_queue.force_stop``) is recorded as ``failed`` with its code.

    rev2: a queue run also passes its ``claim`` (``db.claim_next_queued``) and the lease keeper's
    ``lease_lost`` event. Every write below -- the spawn stamp and process records, running,
    the terminal records, the recovery hold -- is fenced to that claim, so a worker that
    resumes after its lease lapsed and the run was handed over neither spawns nor touches the
    row of the worker that took it over; it ends without writing (``_claim_lost``).
    ``locale``: the request's language (``ko`` without one), for the note the server adds to stderr."""
    from flowgate.delivery.report.self_check import queue as queue
    holder = ctx.ctx_id if ctx is not None else None
    control = None
    ownership = {}
    row = None
    cancelled = threading.Event()
    terminal = None
    watch = None
    lease_watch = None
    abandoned = False
    slot = None
    try:
        try:
            if _claim_lost(run_id, claim):
                _log.warning("selfcheck %s: queue claim lost before the spawn; this worker stops", run_id)
                abandoned = True
                return
            # the reservation stored with the row limits the whole tree (D 3.5 ).
            # A pending child cancelled before its worker starts never spawns.
            if db_runs.get_run(run_id)["cancel_requested"]:
                terminal = db_runs.finish_cancelled(run_id, exit_code=None,
                                                    stdout_tail="", stderr_tail="", claim=claim)
                return
            # the controller admits the run on the Self-check line (``selfcheck_slot``: the
            # line's concurrency shared with TR approval requests, and the RAM budget; waiting while
            # they are short) and starts it under that slot (``spawn_selfcheck``). The CPU reservation
            # is the queue claim's. The wait spends what is left of the request's one wait limit
            # (its wait clock ``enqueued_at``), never a new one.
            from flowgate.infra.process import command_limits, command_queue
            try:
                slot = command_queue.selfcheck_slot(
                    run_id, wait_sec=queue.wait_left_sec(db_runs.get_run(run_id)),
                    cancelled=lambda: ("lease_lost" if lease_lost is not None and lease_lost.is_set()
                                       else "cancelled" if db_runs.get_run(run_id)["cancel_requested"] else None))
            except command_queue.Refused as refused:
                if refused.reason == command_limits.CANCELLED and refused.detail == "lease_lost":
                    _log.warning("selfcheck %s: queue claim lost while waiting for RAM; this worker stops", run_id)
                    abandoned = True
                    return
                if refused.reason == command_limits.CANCELLED:
                    terminal = db_runs.finish_cancelled(run_id, exit_code=None,
                                                        stdout_tail="", stderr_tail="", claim=claim)
                    return
                refusal = SelfCheckError(503, refused.code("selfcheck_command"))
                refusal.created = False       # nothing was spawned
                raise refusal from None
            cpu_limit = _reserved_cpus(run_id)
            limit = {"cpu_limit": cpu_limit} if cpu_limit is not None else {}
            # argv[0] is the found path (a venv link keeps its venv); the process starts from the
            # real file the request checked, proved the same file at the spawn.
            exec_target = _exec_target(command)
            if exec_target is not None:
                limit["target"] = exec_target
            control, ownership = command_queue.spawn_selfcheck(
                slot, [command.executable, *command.argv_prefix, *args], cwd, env, timeout, run_id,
                job_name=proof.job_name(run_id), record=_record_spawn(run_id, claim, lease_lost), **limit)
            with _controls_lock:
                _controls[run_id] = control, cancelled
            row = db_runs.mark_running(run_id, claim=claim, source_lock_holder=holder,
                source_head_before=before["head"], source_branch_before=before["branch"],
                source_refs_hash_before=before["refs_hash"], source_index_hash_before=before["index_hash"],
                source_status_hash_before=before["status_hash"], index_lock_before=int(before["index_lock"]), **ownership)
            if row is None:
                raise SelfCheckError(500, "selfcheck_state_conflict")
        finally:
            if spawned is not None:
                spawned.set()
        _emit(row)
        if db_runs.get_run(run_id)["cancel_requested"] or (keeper is not None and keeper.state == _LockKeeper.GONE):
            cancelled.set()
            control.cancel()
        watch = _watch_cancel(run_id, control, cancelled)
        if lease_lost is not None:
            lease_watch = _watch_lease(control, cancelled, lease_lost)
        control.progress = lambda count: progress.publish(run_id, output_bytes=count)
        result = executor.wait(control, timeout, cancelled)
        if not _settle_tree(run_id, row, ownership):
            _hold_unsettled(ctx, lock_key, run_id, ownership, attempt_lock=attempt_lock, claim=claim)
            return
        # The tree is empty. A G loss is judged now, and nothing the keeper learns later
        # changes the decision below.
        lock = _lock_state(keeper)
        if lock == _LockKeeper.UNCONFIRMED:
            _hold_unsettled(ctx, lock_key, run_id, ownership, LOCK_UNCONFIRMED, attempt_lock=attempt_lock)
            return
        after = _probe(root) if root is not None else before
        tails = {"stdout_tail": _redact(result.stdout_tail), "stderr_tail": _redact(result.stderr_tail)}
        fields = _source_fields(before, after)
        forced = queue.forced_code(run_id)
        if lock == _LockKeeper.GONE:
            # G was gone under the run (c): another holder may have entered.
            # Stopped and its tree proved empty above; recorded as a failure, not a result.
            terminal = db_runs.finish_failed(run_id, error_code="selfcheck_lock_lost", exit_code=result.exit_code,
                                             timed_out=result.timed_out, claim=claim, **tails, **fields)
        elif getattr(result, "memory_exceeded", False):
            # the tree went over the Self-check line's RAM ceiling and was ended. A failure.
            note = command_limits.memory_note(slot, locale)
            tails["stderr_tail"] = f"{tails['stderr_tail']}\n{note}" if tails["stderr_tail"] else note
            terminal = db_runs.finish_failed(run_id, error_code="selfcheck_command_memory_exceeded",
                                             exit_code=result.exit_code, timed_out=result.timed_out,
                                             claim=claim, **tails, **fields)
        elif getattr(result, "cpu_limit_violated", False):
            # (D 3.5 , POSIX): a process widened its processor set; the supervisor
            # ended the tree. A failure, never a result.
            terminal = db_runs.finish_failed(run_id, error_code="selfcheck_cpu_limit_violation",
                                             exit_code=result.exit_code, timed_out=result.timed_out,
                                             claim=claim, **tails, **fields)
        elif result.cancelled and not result.timed_out and forced:
            terminal = db_runs.finish_failed(run_id, error_code=forced, exit_code=result.exit_code,
                                             timed_out=False, claim=claim, **tails, **fields)
        elif result.cancelled and not result.timed_out:
            terminal = db_runs.finish_cancelled(run_id, exit_code=result.exit_code, claim=claim, **tails, **fields)
        else:
            terminal = db_runs.finish_completed(run_id, exit_code=result.exit_code,
                                                timed_out=result.timed_out, claim=claim, **tails, **fields)
            if terminal is not None and not result.timed_out:
                _record_result_summary(run_id, terminal)
    except Exception as exc:
        if control is not None:
            control.cancel()
            try:
                control.proc.wait(timeout=5)
            except Exception:
                pass
        else:
            # spawn() failed. That proves nothing absent: a supervisor, target or Job member
            # may exist (a failed handshake, a cleanup wait that timed out). What spawn learnt
            # comes with the error; the stored row (owner_marker, the spawn's records) covers
            # the rest. Only a spawn that knows it created nothing takes its stamp back.
            ownership = dict(getattr(exc, "ownership", None) or {})
            if getattr(exc, "created", True) is False and _claim_lost(run_id, claim):
                # rev2: the claim went away before this worker's stamp (lease handed over):
                # nothing was spawned and the row is no longer this worker's to write.
                _log.warning("selfcheck %s: queue claim lost before the spawn; this worker stops", run_id)
                abandoned = True
                return
            if getattr(exc, "created", True) is False:
                ownership = {}
                try:
                    db_runs.clear_spawn_started(run_id, claim=claim)
                except Exception:
                    _log.warning("selfcheck %s: clearing the spawn stamp failed", run_id, exc_info=True)
        # The target and the supervisor are not the whole run: its group / Job must be
        # empty too, else the failure is not recorded, the run keeps its active_key and G
        # stays protected (recovery_incomplete / tree_unproven).
        if (control is not None and control.proc.poll() is None) or not _settle_tree(run_id, row, ownership):
            _hold_unsettled(ctx, lock_key, run_id, ownership, attempt_lock=attempt_lock, claim=claim)
            return
        # A confirmed G loss outranks the error, with the same code as the normal path.
        lock = _lock_state(keeper)
        if lock == _LockKeeper.UNCONFIRMED:
            _hold_unsettled(ctx, lock_key, run_id, ownership, LOCK_UNCONFIRMED, attempt_lock=attempt_lock)
            return
        if lock == _LockKeeper.GONE:
            code = "selfcheck_lock_lost"
        else:
            cause = exc.__cause__
            if isinstance(cause, SelfCheckError):
                exc = cause
            if isinstance(exc, executor.TargetChanged):
                code = _changed_target_code(command)
            else:
                code = exc.code if isinstance(exc, (SelfCheckError, policy.PolicyError)) else (
                    "selfcheck_process_owner_unavailable" if isinstance(exc, executor.OwnershipError)
                    else "selfcheck_internal_error")
        terminal = db_runs.finish_failed(run_id, error_code=code, claim=claim)
    finally:
        if watch is not None:
            watch.set()
        if lease_watch is not None:
            lease_watch.set()
        if keeper is not None:
            keeper.stop()
        if control is not None:
            control.close()
        if slot is not None:
            slot.release()
        with _controls_lock:
            _controls.pop(run_id, None)
        if ctx is None:
            # a queue run -- nothing to release or protect; the terminal write frees
            # its reservation (slot). An unsettled run keeps it as recovery_incomplete.
            if terminal is not None:
                _emit(terminal)
                _cleanup_runtime(runtime, run_id)
            elif abandoned:
                # rev2: the run is another worker's now; only this worker's own scratch goes.
                _cleanup_runtime(runtime, run_id, tracked=False)
        else:
            _finish_locks(run_id, ctx, lock_key, runtime, terminal, keeper, attempt_lock)


def cancel(doc_id: str, run_id: str) -> dict:
    return _cancel(run_id, lambda: db_runs.get_run_for_doc(run_id, doc_id))


def _cancel(run_id: str, lookup) -> dict:
    """Request a stop and say what is known of it.

    The response's ``cancel`` tells the request being recorded (``accepted``) apart from the
    run having stopped (``stopped``); ``state`` is requested / stopped / terminate_failed /
    not_active. A run this process drives is signalled through its control (its worker ends
    it). A run no control here drives goes through ``_cancel_unowned``; when that proves
    nothing the answer is 409 ``selfcheck_cancel_unconfirmed`` and the run keeps its state.
    """
    row = lookup()
    if row is None:
        raise SelfCheckError(404, "selfcheck_run_not_found")
    if row["status"] == db_runs.QUEUED:
        # a request still waiting in the queue ends here, nothing was spawned.
        from flowgate.delivery.report.self_check import queue as queue
        if queue.cancel_waiting(run_id) is not None:
            row = lookup() or db_runs.get_run(run_id)
            return {**public(row), "cancel": {"accepted": True, "stopped": True, "state": "stopped",
                                              "reason": None}}
        row = lookup() or db_runs.get_run(run_id)   # it started (or ended) meanwhile
    active = row["status"] in _ACTIVE
    db_runs.request_cancel(run_id)
    with _controls_lock:
        item = _controls.get(run_id)
    state, reason = ("requested" if active else "not_active"), None
    if item:
        item[1].set()
        if not item[0].cancel():
            state, reason = "terminate_failed", "process_terminate_failed"
    elif active:
        try:
            state, reason = _cancel_unowned(row)
        except Exception:
            _log.warning("selfcheck %s: cancel check failed; the run is kept", run_id, exc_info=True)
            state, reason = "unconfirmed", "check_failed"
            try:
                current = db_runs.get_run(run_id)
                # The row was not in recovery when read above: a recovering row now is this
                # call's CAS, so it is held like recover() holds a failed row.
                if current and current.get("recovery_state") == "recovering":
                    _hold_recovery_incomplete(current, "recovery_error", set())
            except Exception:
                _log.warning("selfcheck %s: keeping the run protected failed", run_id, exc_info=True)
    # A draft run may be linked to its TR between the two reads; fall back to the id.
    row = lookup() or db_runs.get_run(run_id)
    _emit(row)
    stopped = row["status"] not in _ACTIVE
    if stopped and active:
        state, reason = "stopped", None
    cancel = {"accepted": bool(row.get("cancel_requested")), "stopped": stopped, "state": state, "reason": reason}
    if state == "unconfirmed":
        details = {"self_check_run_id": run_id, "cancel": cancel, "run": summary(row)}
        if _REASON_CODES.get(reason):
            details["reason_code"] = _REASON_CODES[reason]
        raise SelfCheckError(409, "selfcheck_cancel_unconfirmed", details=details)
    return {**public(row), "cancel": cancel}


def _cancel_unowned(row: dict) -> tuple[str, str | None]:
    """Cancel of an active run with no control in this process (a).

    Its worker may run in another server, or nowhere. The run is ended (cancelled, G freed)
    only on the release rule: the owning server proved dead -- or it is this server and its
    worker is proved gone, so nothing can spawn for the run any more -- then a verified kill
    of what is still the run's own and the whole tree proved empty, re-checked after the
    recovering CAS. An owner that is alive elsewhere is left to its worker, which polls
    ``cancel_requested``. Returns ``(state, reason)``; ``unconfirmed`` changes neither the
    run's state nor its protection, except that a run already fenced by the CAS keeps G
    protected as recovery_incomplete (the same hold as ``recover()``)."""
    rid = row["self_check_run_id"]
    if row.get("recovery_state") == "incomplete":
        outcome, reason = _reprove(row)
        return ("stopped", None) if outcome == RELEASED else ("unconfirmed", reason)
    if row.get("recovery_state") != "none":
        return "unconfirmed", f"recovery_{row.get('recovery_state')}"
    server = proof.owner_server_state(proof.owner_instance_of(row))
    if server.state == proof.MATCH and not server.detail.get("self"):
        return "requested", proof.OWNER_ALIVE
    if server.state == proof.MATCH:
        # This server owns the run. A pending run's worker may still be about to spawn; a
        # live worker reads the flag itself.
        if row["status"] == "pending" or _worker_alive(rid):
            return "requested", None
        if proof.terminate_tree(row).state != proof.ABSENT:
            return "unconfirmed", proof.TREE_UNPROVEN
        current = db_runs.mark_recovering(rid)
        if current is None:
            return "unconfirmed", "state_changed"
        if proof.tree_state(current).state != proof.ABSENT:
            _hold_recovery_incomplete(current, proof.TREE_UNPROVEN, set())
            return "unconfirmed", proof.TREE_UNPROVEN
    elif not server.gone:
        return "unconfirmed", server.reason or proof.OWNER_SERVER_UNPROVEN
    else:
        current = db_runs.mark_recovering(rid)
        if current is None:
            return "unconfirmed", "state_changed"
        verdict = proof.release_verdict(current, terminate=True)
        if verdict.decision != proof.RELEASE:
            _hold_recovery_incomplete(current, verdict.reason or proof.TREE_UNPROVEN, set())
            return "unconfirmed", verdict.reason or proof.TREE_UNPROVEN
    finished = db_runs.finish_recovered_cancelled(rid)
    if finished is None:
        return "unconfirmed", "state_changed"
    _release_recovered(row, finished)
    return "stopped", None


def cancel_draft(token: dict, run_id: str) -> dict:
    target = draft_target(token)
    return _cancel(run_id, lambda: db_runs.get_run_for_owner(run_id, target["owner_token_id"]))


def cancel_group_draft(run_id: str) -> dict:
    return _cancel(run_id, lambda: group_draft_run(run_id))


def recover() -> set[str]:
    """Recover orphan runs before Git session recovery (L 2.24.3, 2.26 step 5).

    Protection is per (project, group) G row now: a recovered run releases its Group's
    G, an unproven one leaves it protected. Returns the projects whose protection could
    not be written onto G; their run stays recovery_incomplete, which alone keeps the
    Group's G closed (``lock_manager.group_recovery_check``).

    a run is ended (failed/interrupted_by_restart) and its
    G deleted only when its owning server is proved dead and THEN its whole process tree
    (target, supervisor, group / named Job, run marker) is proved empty --
    ``tr_self_check_proof.release_verdict``. A run whose owner is alive or unproven (MATCH,
    UNKNOWN, another node, no instance row) is not touched at all: marking it recovering
    would fence a live owner's own worker. A run with no recorded owner, or whose tree is
    not proved empty, stays recovery_incomplete with G protected and the reason recorded
    (ownership_unknown / owner_server_unproven / tree_unproven). Rows recover one by one; a
    failing row never stops the others.
    """
    fallback: set[str] = set()
    for row in db_runs.list_orphan_active_runs():
        try:
            _recover_row(row, fallback)
        except Exception:
            rid = row.get("self_check_run_id")
            _log.warning("selfcheck %s: recovery failed; the run is kept as it is", rid, exc_info=True)
            try:
                current = db_runs.get_run(rid)
                # Only a row this pass already took into recovery is protected here; one whose
                # owner was never judged dead is left exactly as it was.
                if current and current.get("recovery_state") == "recovering":
                    _hold_recovery_incomplete(current, "recovery_error", fallback)
            except Exception:
                _log.warning("selfcheck %s: keeping the run protected failed", rid, exc_info=True)
    return fallback


def _recover_row(row: dict, fallback: set[str]) -> None:
    rid = row["self_check_run_id"]
    server = proof.owner_server_state(proof.owner_instance_of(row))
    if not server.gone and server.reason != proof.OWNERSHIP_UNKNOWN:
        _log.info("selfcheck %s: owner server %s (%s); not recovered here", rid, server.state,
                  server.reason or proof.OWNER_ALIVE)
        return
    state = row["recovery_state"]
    if state == "none":
        current = db_runs.mark_recovering(rid)
    elif state == "incomplete":
        # Re-verification of a protected run must pass incomplete -> recovering first.
        current = db_runs.retry_recovery_incomplete(rid)
    else:
        current = row
    if current is None:
        return
    if not server.gone:
        # Nothing records which server owns the run, so its death can never be proved.
        _hold_recovery_incomplete(current, proof.OWNERSHIP_UNKNOWN, fallback)
        return
    # The CAS above fences the dead owner's worker (mark_running needs recovery_state='none');
    # release_verdict re-proves the server, kills only a verified own tree, re-checks both.
    verdict = proof.release_verdict(current, terminate=True)
    if verdict.decision == proof.RELEASE:
        if _end_recovered(row) is not None:
            return
    _hold_recovery_incomplete(current, verdict.reason or proof.TREE_UNPROVEN, fallback)


# ── periodic reaper and operator re-verification (items 5, 6) ──

RELEASED, PROTECTED, KEPT = "released", "protected", "kept"


def _reprove(row: dict) -> tuple[str, str | None]:
    """One judgement of an active run that no worker drives: ``(outcome, reason)``.

    RELEASED: the run is ended (failed / interrupted_by_restart) and its G deleted in the
    same pass. PROTECTED: fenced but not proved -- recovery_incomplete, G protected.
    KEPT: nothing written (``reason`` says why).

    The order is ``_recover_row``'s. The owner is judged first, read only, by the four-way
    proof: another server alive (MATCH) or unproven (UNKNOWN, another node, no instance
    row, no owner recorded) keeps the run as it is. Instance DEAD, ``status='dead'`` and
    heartbeat expiry (``step_instance_liveness`` / ``is_stale``) are not read. This server
    as the owner counts only when the run's worker thread is gone and the run is past its
    fresh pending state: then nothing can spawn for it any more. Only then the CAS fences the
    row (none / incomplete -> recovering; a ``recovering`` row left behind is proved under
    its fence, as the gate does) and the release rule proves the tree, killing only what is
    verified the run's own, re-checked right before the writes.
    """
    rid, state = row["self_check_run_id"], row.get("recovery_state")
    if row.get("status") not in _ACTIVE or state not in ("none", "incomplete", "recovering"):
        return KEPT, "not_applicable"
    if state == "recovering" and not gate._left_behind(row):
        return KEPT, "recovery_recovering"     # recover(), a cancel or a gate pass is proving it
    server = proof.owner_server_state(proof.owner_instance_of(row))
    own = server.state == proof.MATCH and bool(server.detail.get("self"))
    if own:
        overdue = stop_overdue(row)
        alive = _worker_alive(rid)
        if overdue and alive and row["status"] == "pending":
            # A spawn may already be between its durable stamp and Popen. Try killing,
            # but never release while that worker can still create the stamped process.
            tree = proof.terminate_tree(row)
            return KEPT, proof.OWNER_ALIVE if tree.state == proof.ABSENT else proof.TREE_UNPROVEN
        if (alive and not overdue) or (row["status"] == "pending" and state == "none" and not overdue):
            return KEPT, proof.OWNER_ALIVE
    elif server.state == proof.MATCH:
        return KEPT, proof.OWNER_ALIVE
    elif not server.gone:
        return KEPT, server.reason or proof.OWNER_SERVER_UNPROVEN
    if state == "none":
        current = db_runs.mark_recovering(rid)
    elif state == "incomplete":
        current = db_runs.retry_recovery_incomplete(rid)
    else:
        current = db_runs.get_run(rid)
        if current is None or current.get("recovery_state") != "recovering":
            current = None
    if current is None:
        return KEPT, "state_changed"
    try:
        if own:
            ok = (proof.terminate_tree(current).state == proof.ABSENT
                  and proof.tree_state(current).state == proof.ABSENT)
            reason = None if ok else proof.TREE_UNPROVEN
        else:
            verdict = proof.release_verdict(current, terminate=True)
            ok, reason = verdict.decision == proof.RELEASE, verdict.reason or proof.TREE_UNPROVEN
        if ok:
            # Interrupted executions end after proof; waiting requests remain queued.
            # A leftover legacy G is a terminal run's, reclaimed by the gate.
            if _end_recovered(current) is None:
                return KEPT, "state_changed"
            return RELEASED, None
        _hold_recovery_incomplete(current, reason, set())
        return PROTECTED, reason
    except Exception:
        _log.warning("selfcheck %s: re-proof failed; the run is kept protected", rid, exc_info=True)
        fenced = db_runs.get_run(rid)
        if fenced and fenced.get("recovery_state") == "recovering":
            _hold_recovery_incomplete(fenced, "recovery_error", set())
        return PROTECTED, "recovery_error"


def reap() -> int:
    """The sweeper's Self-check reaper step. Returns the
    number of runs ended / G rows freed.

    Every active run is judged by ``_reprove`` -- a run whose owner is proved dead (or is
    this server with no worker left) and whose tree is proved empty ends here, with its G,
    in one judgement; an unproved one stays (or becomes) recovery_incomplete with G
    protected, and is tried again next tick (``retry_recovery_incomplete``). An owner that
    is alive or unproven is not written at all. Then the protected G rows of ended runs.
    One failing row never stops the others."""
    reaped = 0
    # Retry durable parent intent after a crash between the fence and request_cancel.
    try:
        cancel_owned_scopes()
    except Exception:
        _log.warning("selfcheck parent cleanup: durable intent read unavailable")
    for row in db_runs.list_orphan_active_runs():
        try:
            outcome, reason = _reprove(row)
        except Exception:
            _log.warning("selfcheck %s: reaper failed; the run is kept as it is",
                         row.get("self_check_run_id"), exc_info=True)
            continue
        if outcome == RELEASED:
            reaped += 1
        elif outcome == PROTECTED:
            _log.warning("selfcheck %s: reaper kept the run protected (%s)", row["self_check_run_id"], reason)
    try:
        locks = lock_manager.selfcheck_protected_locks()
    except Exception:
        _log.warning("selfcheck reaper: listing protected G rows failed", exc_info=True)
        locks = []
    for lock in locks:
        try:
            reaped += int(_reap_terminal_g(lock))
        except Exception:
            _log.warning("selfcheck G %s: reaper failed; kept", lock.get("lock_key"), exc_info=True)
    # the queue's time rules (lapsed claims, wait limit, snapshot cleanup retries).
    try:
        from flowgate.delivery.report.self_check import queue as queue
        queue.maintain()
    except Exception:
        _log.warning("selfcheck queue maintenance failed", exc_info=True)
    return reaped


def reverify(run_id: str) -> dict:
    """An operator's ownership re-verification of a recovery_incomplete run (the earlier implementation,
    the route requires project.document.update).

    The server runs the reaper's proof (``_reprove``) once, now. Proved -> the run is ended
    and its G freed. Not proved -> refused with the reason's code (``selfcheck_owner_alive``,
    ``selfcheck_ownership_unknown``, ``selfcheck_tree_unproven``, ``selfcheck_state_conflict``)
    and the run keeps its state and protection. There is no forced release."""
    row = db_runs.get_run(run_id)
    if row is None:
        raise SelfCheckError(404, "selfcheck_run_not_found")
    if row["status"] not in _ACTIVE or row.get("recovery_state") != "incomplete":
        raise SelfCheckError(409, "selfcheck_reverify_not_applicable",
                             details={"self_check_run_id": run_id, "run": summary(row)})
    try:
        outcome, reason = _reprove(row)
    except Exception as exc:
        _log.warning("selfcheck %s: re-verification failed; the run is kept", run_id, exc_info=True)
        raise SelfCheckError(500, "selfcheck_internal_error") from exc
    current = db_runs.get_run(run_id) or row
    _emit(current)
    if outcome == RELEASED:
        return {**public(current), "reverify": {"released": True, "reason": None}}
    code = _REASON_CODES.get(reason, "selfcheck_state_conflict")
    raise SelfCheckError(409, code, details={"self_check_run_id": run_id,
                                             "reverify": {"released": False, "reason": reason},
                                             "run": summary(current)})


def cancel_owned_scopes(scope_ids: list[str] | None = None) -> None:
    """Internal durable outbox drain. No public arbitrary-id cancellation authority.
    Each lookup repeats the immutable ownership join and uses the real run status.
    The ordinary worker/watcher/proof paths retain all resource-release authority."""
    for row in db_runs.owned_cancel_runs(scope_ids):
        rid, scope_id = row["self_check_run_id"], row["parent_scope_id"]
        try:
            result = _cancel(rid, lambda: db_runs.owned_cancel_run(rid, scope_id))
            state = result["cancel"]["state"]
        except SelfCheckError as exc:
            state = exc.code
        except Exception:
            state = "cleanup_unconfirmed"
        _log.info("selfcheck parent cleanup ai=%s hop=%s provider_attempt=%s child=%s reason=%s state=%s",
                  row["ai_run_id"], row["hop_id"], row["provider_attempt_id"], rid,
                  row["close_reason"], state)
