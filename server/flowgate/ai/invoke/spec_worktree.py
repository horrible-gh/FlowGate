"""Holding an admitted spec run off the worker until its Group worktree is made.

Moved out of ``spec_execution`` unchanged; ``spec_execution`` re-exports every name, so
``spec_execution.<name>`` keeps working.
"""
from __future__ import annotations

import json
import time
import threading

from flowgate.delivery.verify.repository import ts_runs as db_test_runs
from flowgate.delivery.verify.runs import spec as test_spec_service
from flowgate.ai.invoke.spec_run_meta import (
    PHASE_FINISHED,
    PHASE_QUEUED,
    PHASE_WORKTREE,
    _stop_chain_without_result,
    merge_run_meta,
    run_availability,
)


GIT_DISABLED = "git_integration_disabled"
WORKTREE_PREPARE_FAILED = "worktree_prepare_failed"
WORKTREE_RETRY_DELAYS = (10, 30, 60)
_WARM_COOLDOWN_SEC = 60
_worktree_lock = threading.Lock()
_preparing_groups: set = set()
_warmed_at: dict = {}


def _warm_worktree(doc: dict) -> None:
    """Start making the Group worktree in the background; repeated calls are ignored."""
    from flowgate.delivery.gate.merge import review as git_service
    group_id = doc.get("group_id")
    if not group_id:
        return
    now = time.monotonic()
    with _worktree_lock:
        if group_id in _preparing_groups or now - _warmed_at.get(group_id, -_WARM_COOLDOWN_SEC) < _WARM_COOLDOWN_SEC:
            return
        _warmed_at[group_id] = now
    try:
        git_service.ensure_worktree_async(doc["project_id"], "", group_id)
    except Exception:  # noqa: BLE001 -- display path
        pass


def _worktree_cause(group_id: str) -> str:
    from flowgate.delivery.gate.repository import git_integration as db_git
    try:
        state = db_git.get_state(group_id) or {}
    except Exception:  # noqa: BLE001
        state = {}
    return str(state.get("provision_error") or "worktree_missing")


def _held_status(run_id: str) -> str | None:
    """'running' while the run still waits for its worktree, else the row's status."""
    run = db_test_runs.get_run(run_id) or {}
    status = run.get("status")
    if status == "running" and test_spec_service.load_result_meta(
            run.get("result_meta")).get("phase") != PHASE_WORKTREE:
        return "released"
    return status


def _finish_cancelled_hold(doc: dict, run_id: str) -> None:
    from flowgate.delivery.verify.runs import service as runner
    with runner._get_run_lock(run_id):
        merge_run_meta(run_id, phase=PHASE_FINISHED, worktree_wait=None)
        db_test_runs.cas_cancelling_to_cancelled(run_id, error="cancelled_by_user")
    runner._emit_finished(doc, db_test_runs.get_run(run_id) or {"run_id": run_id}, None)
    _stop_chain_without_result(doc, run_id)


def _release_held_run(doc: dict, run_id: str) -> None:
    from flowgate.delivery.verify.runs import service as runner
    with runner._get_run_lock(run_id):
        if _held_status(run_id) != "running":
            return
        merge_run_meta(run_id, phase=PHASE_QUEUED, worktree_wait=None)
        db_test_runs.release_run(run_id)
    runner._emit_phase(doc, {"run_id": run_id}, PHASE_QUEUED)


def _give_up_held_run(doc: dict, run_id: str, cause: str) -> None:
    """Three failures: no run happened. Cases stay waiting; the cause goes to the admins."""
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.delivery.gate.repository import git_integration as db_git
    from flowgate.flow.workflow.repository import events as db_events
    with runner._get_run_lock(run_id):
        if _held_status(run_id) != "running":
            return
        merge_run_meta(run_id, phase=PHASE_FINISHED, worktree_wait=None,
                       prepare_refused={"error": WORKTREE_PREPARE_FAILED, "reasons": cause})
        db_test_runs.finish_run(run_id=run_id, status="failed", error=WORKTREE_PREPARE_FAILED)
    group_id, project_id = doc.get("group_id"), doc.get("project_id")
    try:
        state = db_git.get_state(group_id) or {}
        if not state.get("provision_error"):
            db_git.upsert_provision_failure(group_id, project_id, state.get("branch") or "",
                                            "test_run_prepare: " + cause)
        db_events.insert_event(doc["doc_id"], "test_run_worktree_prepare_failed",
                               note=json.dumps({"run_id": run_id, "cause": cause}, ensure_ascii=False))
    except Exception:  # noqa: BLE001 -- the run's terminal state is already written
        runner.logger.warning("recording worktree failure for %s failed", run_id, exc_info=True)
    runner._emit_finished(doc, db_test_runs.get_run(run_id) or {"run_id": run_id}, None)
    _stop_chain_without_result(doc, run_id)
    runner._unregister_active_run(run_id)


def _prepare_worktree(doc: dict, run_id: str) -> None:
    """Make the Group worktree for a held run, then hand the run to the worker.

    Nothing is waited for first: the worktree is made at once. A failure is retried
    after 10s, 30s and 1m before the run is given up.
    """
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.delivery.gate.merge import review as git_service
    project_id, group_id = doc["project_id"], doc["group_id"]
    active = runner._register_active_run(run_id)
    delays = list(WORKTREE_RETRY_DELAYS)
    cause = "worktree_missing"
    with _worktree_lock:
        _preparing_groups.add(group_id)
    try:
        while True:
            status = _held_status(run_id)
            if status == "cancelling":
                _finish_cancelled_hold(doc, run_id)
                runner._unregister_active_run(run_id)
                return
            if status != "running":
                return
            git_service.ensure_worktree(project_id, "", group_id, trigger="test_run_prepare")
            if run_availability(doc)["run_available"]:
                _release_held_run(doc, run_id)
                return
            cause = _worktree_cause(group_id)
            if not delays:
                break
            merge_run_meta(run_id, worktree_wait="retry")
            active.cancel_event.wait(delays.pop(0))
        _give_up_held_run(doc, run_id, cause)
    except Exception:  # noqa: BLE001 -- a held run must never stay held
        runner.logger.warning("worktree prepare failed for %s", run_id, exc_info=True)
        _give_up_held_run(doc, run_id, "internal_error")
    finally:
        with _worktree_lock:
            _preparing_groups.discard(group_id)
