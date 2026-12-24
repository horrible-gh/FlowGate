"""Terminal writes of a Self-check run: completed, failed and cancelled, and the result
summary recorded once the run has ended.

Split out of ``tr_self_check_runs.py``, which imports every name here back, so
``flowgate.delivery.report.repository.tr_self_check_runs`` still exports them. This module must
not import ``tr_self_check_runs``.
"""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.delivery.report.repository.tr_self_check_rows import (
    _claim_fence, _equals, _truncate_diagnostic, _truncate_tail, _validate_hash64, get_run,
)

_r = tables.tr_self_check_runs.c


def finish_completed(
    run_id: str,
    *,
    exit_code: int | None = None,
    timed_out: bool = False,
    stdout_tail: str | None = None,
    stderr_tail: str | None = None,
    source_head_after: str | None = None,
    source_branch_after: str | None = None,
    source_refs_hash_after: str | None = None,
    source_index_hash_after: str | None = None,
    source_status_hash_after: str | None = None,
    index_lock_after: int | None = None,
    source_changed_during_run: bool = False,
    worktree_state_changed: bool = False,
    cleanup_pending: bool = False,
    cleanup_error: str | None = None,
    claim: str | None = None,
) -> dict | None:
    """Atomic terminal transition to completed, clearing active_key. ``claim``: a queue
    worker's claim fence (``_claim_fence``)."""
    store = get_store()
    now = now_iso()
    _validate_hash64(source_refs_hash_after, "source_refs_hash_after")
    _validate_hash64(source_index_hash_after, "source_index_hash_after")
    _validate_hash64(source_status_hash_after, "source_status_hash_after")
    fence, fence_params = _claim_fence(claim)
    affected = store._execute_affected(
        "UPDATE tr_self_check_runs SET"
        " status = 'completed',"
        " active_key = NULL,"
        " exit_code = ?,"
        " timed_out = ?,"
        " stdout_tail = ?,"
        " stderr_tail = ?,"
        " source_head_after = ?,"
        " source_branch_after = ?,"
        " source_refs_hash_after = ?,"
        " source_index_hash_after = ?,"
        " source_status_hash_after = ?,"
        " index_lock_after = ?,"
        " source_changed_during_run = ?,"
        " worktree_state_changed = ?,"
        " cleanup_pending = ?,"
        " cleanup_error = ?,"
        " finished_at = ?,"
        " updated_at = ?"
        " WHERE self_check_run_id = ? AND status IN ('pending', 'running') AND recovery_state = 'none'" + fence,
        [
            exit_code, 1 if timed_out else 0,
            _truncate_tail(stdout_tail), _truncate_tail(stderr_tail),
            source_head_after, source_branch_after, source_refs_hash_after,
            source_index_hash_after, source_status_hash_after, index_lock_after,
            1 if source_changed_during_run else 0, 1 if worktree_state_changed else 0,
            1 if cleanup_pending else 0, _truncate_diagnostic(cleanup_error),
            now, now, run_id, *fence_params,
        ],
    )
    if affected == 0:
        return None
    return get_run(run_id)


def finish_failed(
    run_id: str,
    *,
    error_code: str | None = None,
    exit_code: int | None = None,
    timed_out: bool = False,
    stdout_tail: str | None = None,
    stderr_tail: str | None = None,
    source_head_after: str | None = None,
    source_branch_after: str | None = None,
    source_refs_hash_after: str | None = None,
    source_index_hash_after: str | None = None,
    source_status_hash_after: str | None = None,
    index_lock_after: int | None = None,
    source_changed_during_run: bool = False,
    worktree_state_changed: bool = False,
    cleanup_pending: bool = False,
    cleanup_error: str | None = None,
    claim: str | None = None,
) -> dict | None:
    """Atomic terminal transition to failed, clearing active_key. ``claim``: a queue worker's
    claim fence (``_claim_fence``)."""
    store = get_store()
    now = now_iso()
    _validate_hash64(source_refs_hash_after, "source_refs_hash_after")
    _validate_hash64(source_index_hash_after, "source_index_hash_after")
    _validate_hash64(source_status_hash_after, "source_status_hash_after")
    fence, fence_params = _claim_fence(claim)
    affected = store._execute_affected(
        "UPDATE tr_self_check_runs SET"
        " status = 'failed',"
        " active_key = NULL,"
        " error_code = ?,"
        " exit_code = ?,"
        " timed_out = ?,"
        " stdout_tail = ?,"
        " stderr_tail = ?,"
        " source_head_after = ?,"
        " source_branch_after = ?,"
        " source_refs_hash_after = ?,"
        " source_index_hash_after = ?,"
        " source_status_hash_after = ?,"
        " index_lock_after = ?,"
        " source_changed_during_run = ?,"
        " worktree_state_changed = ?,"
        " cleanup_pending = ?,"
        " cleanup_error = ?,"
        " finished_at = ?,"
        " updated_at = ?"
        " WHERE self_check_run_id = ? AND status IN ('pending', 'running') AND recovery_state = 'none'" + fence,
        [
            error_code, exit_code, 1 if timed_out else 0,
            _truncate_tail(stdout_tail), _truncate_tail(stderr_tail),
            source_head_after, source_branch_after, source_refs_hash_after,
            source_index_hash_after, source_status_hash_after, index_lock_after,
            1 if source_changed_during_run else 0, 1 if worktree_state_changed else 0,
            1 if cleanup_pending else 0, _truncate_diagnostic(cleanup_error),
            now, now, run_id, *fence_params,
        ],
    )
    if affected == 0:
        return None
    return get_run(run_id)


def finish_cancelled(
    run_id: str,
    *,
    exit_code: int | None = None,
    stdout_tail: str | None = None,
    stderr_tail: str | None = None,
    source_head_after: str | None = None,
    source_branch_after: str | None = None,
    source_refs_hash_after: str | None = None,
    source_index_hash_after: str | None = None,
    source_status_hash_after: str | None = None,
    index_lock_after: int | None = None,
    source_changed_during_run: bool = False,
    worktree_state_changed: bool = False,
    cleanup_pending: bool = False,
    cleanup_error: str | None = None,
    claim: str | None = None,
) -> dict | None:
    """Atomic terminal transition to cancelled with the post-run source identity. ``claim``: a
    queue worker's claim fence (``_claim_fence``)."""
    store = get_store()
    now = now_iso()
    _validate_hash64(source_refs_hash_after, "source_refs_hash_after")
    _validate_hash64(source_index_hash_after, "source_index_hash_after")
    _validate_hash64(source_status_hash_after, "source_status_hash_after")
    fence, fence_params = _claim_fence(claim)
    affected = store._execute_affected(
        "UPDATE tr_self_check_runs SET"
        " status = 'cancelled',"
        " active_key = NULL,"
        " exit_code = ?,"
        " stdout_tail = ?,"
        " stderr_tail = ?,"
        " source_head_after = ?,"
        " source_branch_after = ?,"
        " source_refs_hash_after = ?,"
        " source_index_hash_after = ?,"
        " source_status_hash_after = ?,"
        " index_lock_after = ?,"
        " source_changed_during_run = ?,"
        " worktree_state_changed = ?,"
        " cleanup_pending = ?,"
        " cleanup_error = ?,"
        " finished_at = ?,"
        " updated_at = ?"
        " WHERE self_check_run_id = ? AND status IN ('pending', 'running') AND recovery_state = 'none'" + fence,
        [
            exit_code, _truncate_tail(stdout_tail), _truncate_tail(stderr_tail),
            source_head_after, source_branch_after, source_refs_hash_after,
            source_index_hash_after, source_status_hash_after, index_lock_after,
            1 if source_changed_during_run else 0, 1 if worktree_state_changed else 0,
            1 if cleanup_pending else 0, _truncate_diagnostic(cleanup_error),
            now, now, run_id, *fence_params,
        ],
    )
    if affected == 0:
        return None
    return get_run(run_id)

def record_result_summary(run_id: str, result_summary: str | None, environment_evidence: str | None) -> dict | None:
    """(D 3.2): the result block summary of a run that already completed normally.

    Written after, and apart from, the terminal write: only a ``completed`` row that did not
    time out and has no summary yet moves, and no status, exit code or source field is
    touched. None = nothing written."""
    affected = get_store()._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status == "completed", _r.timed_out == 0,
               _r.recovery_state == "none", _r.result_summary.is_(None))
        .values(result_summary=result_summary, environment_evidence=environment_evidence))
    if affected == 0:
        return None
    return get_run(run_id)
