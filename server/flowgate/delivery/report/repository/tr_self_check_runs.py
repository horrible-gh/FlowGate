"""TR Self-check runs repository.

Advisory self-check execution audit & one-active invariant store.
Does NOT store test222 verdicts (pass/fail/approved), raw secrets, or unbounded stdout.
"""
from __future__ import annotations

import json
import uuid

import sqlalchemy as sa

from flowgate.infra.db import dialect as _dialect
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.delivery.report.repository.tr_self_check_rows import (  # noqa: F401 (re-exported)
    _MAX_TAIL_BYTES, _MAX_DIAGNOSTIC_CHARS, SelfCheckAlreadyRunningError, DraftOwnerClosedError,
    SelfCheckHostCapacityError, CAPACITY_LOCK_ID, _lock_host_capacity, host_reservations, decide_reservation,
    _require_open_owner, compute_active_key, _validate_hash64, _is_active_key_unique_violation, _truncate_tail,
    _truncate_diagnostic, _normalize_row, get_run, _claim_fence, SelfCheckQuotaExhausted, verify_used,
    _progress_stamp, _equals, _below,
)
from flowgate.delivery.report.repository.tr_self_check_scopes import (  # noqa: F401 (re-exported)
    _PROGRESS_RANK, record_effective_progress, observe_effective_progress, _OWNER_KEYS,
    ProgressOwnerClosedError, _ensure_owner_scope, _require_progress_owner, managed_owner_token,
    close_owner_scopes, owned_cancel_runs, owned_cancel_run, register_owner_scope,
)
from flowgate.delivery.report.repository.tr_self_check_finish import (  # noqa: F401 (re-exported)
    finish_completed, finish_failed, finish_cancelled, record_result_summary,
)
from flowgate.delivery.report.repository.tr_self_check_queue_rows import (  # noqa: F401 (re-exported)
    QUEUED, QUEUE_TERMINAL, create_queued, _card_next_order, _end_queued, cancel_queued, fail_queued,
    queued_of_card, card_runs, list_queued, queue_position, _copies_in_use, _next_queued, host_active_runs,
    count_queued, claim_next_queued, renew_lease, _UNSPAWNED, release_expired_claims, queued_waiting_since,
    requeue_waited, requeue_recovered, group_open_runs, snapshot_cleanup_pending,
)

_r = tables.tr_self_check_runs.c


def create_pending(
    project_id: str,
    group_id: str,
    tr_doc_id: str | None,
    requested_by: str | None,
    policy_version: str,
    program: str,
    args: list[str],
    resolved_executable_path: str,
    resolved_executable_name: str,
    executable_origin: str,
    cwd_relative: str,
    timeout_seconds: int,
    env_keys: list[str],
    run_id: str | None = None,
    source_lock_holder: str | None = None,
    owner_token_id: str | None = None,
    draft_doc_ref: str | None = None,
    owner_instance_id: str | None = None,
    owner_marker: str | None = None,
    attempt_id: str | None = None,
    input_commit: str | None = None,
    host_node_key: str | None = None,
    host_capacity: tuple[int, int] | None = None,
    cpu_share_requested: int | None = None,
    progress_owner: dict | None = None,
) -> dict:
    """Atomically insert a pending self-check run row with active_key set.

    ``owner_instance_id`` (the server whose worker runs it) and ``owner_marker``
    (the run-unit process ownership record, tr_self_check_proof.owner_marker) land with the
    row, i.e. before anything is spawned, so recovery can judge even a run that never got
    to ``mark_running``.

    ``tr_doc_id=None`` is a draft run owned by a TR(new) token; it then needs both
    ``owner_token_id`` and ``draft_doc_ref`` (ck_selfcheck_owner, enforced here for MySQL).
    The owner token must still be open when the row commits (:func:`_require_open_owner`);
    otherwise :class:`DraftOwnerClosedError` and nothing is written, so no draft row can
    land after its registration's link and stay unlinked.

    ``attempt_id`` / ``input_commit`` (migration 162) name the Graph attempt tree a
    run executes in and the commit that tree started from; both land in the insert's
    transaction. A group worktree run writes neither column.

    ``host_node_key`` (migration 163) is the admitting server's host identifier
    (``instance_registry.node_key``), copied into the row in the insert's transaction so a
    baseline comparison never depends on instance registration rows that may be gone.

    ``host_capacity=(cap, serial reserve)`` makes the insert reserve processors for
    the run (D 3.5 (4)-(6)). In the same transaction, after the capacity lock: the Group's
    active run is checked again (the "already running" refusal stays first and distinct), the
    host's active and protected reservations are summed (:func:`host_reservations`), R is
    decided for ``cpu_share_requested`` and stored with the row as ``cpu_reservation``. When
    nothing is free, :class:`SelfCheckHostCapacityError` and nothing is written. Without
    ``host_capacity`` the row has no reservation (callers other than the admission path).
    """
    if tr_doc_id is None and not (owner_token_id and draft_doc_ref):
        raise ValueError("a draft self-check run needs owner_token_id and draft_doc_ref")
    store = get_store()
    active_key = compute_active_key(project_id, group_id)
    _validate_hash64(active_key, "active_key")
    rid = run_id or f"scr_{uuid.uuid4().hex[:24]}"
    now = now_iso()

    # Pre-check active to return existing run_id cleanly
    existing = get_active(project_id, group_id)
    if existing:
        raise SelfCheckAlreadyRunningError(
            f"A self-check run is already active for {project_id}/{group_id}",
            existing_run_id=existing["self_check_run_id"],
        )

    args_json = json.dumps(list(args), ensure_ascii=False)
    sorted_env_keys = sorted(list(set(env_keys)))
    env_keys_json = json.dumps(sorted_env_keys, ensure_ascii=False)

    try:
        with store.transaction():
            reservation = None
            # One short SQL fence for scope closure and admission, before G-run insert.
            if host_capacity is not None or progress_owner is not None:
                _lock_host_capacity(store)
            if progress_owner is not None:
                _require_progress_owner(store, progress_owner, project_id, group_id)
            if host_capacity is not None:
                limit, serial_reserve = host_capacity
                desired = min(max(1, int(cpu_share_requested or 1)), limit)
                existing = get_active(project_id, group_id)
                if existing:
                    raise SelfCheckAlreadyRunningError(
                        f"A self-check run is already active for {project_id}/{group_id}",
                        existing_run_id=existing["self_check_run_id"],
                    )
                total, protected = host_reservations(host_node_key, limit)
                reservation = decide_reservation(limit, serial_reserve, total, desired)
                if reservation is None:
                    raise SelfCheckHostCapacityError(limit, total, protected, 1, desired)
            draft = tr_doc_id is None
            lock_first = store.dialect != _dialect.SQLITE
            if draft and lock_first:
                _require_open_owner(store, owner_token_id)
            store._execute(sa.insert(tables.tr_self_check_runs).values(
                self_check_run_id=rid, project_id=project_id, group_id=group_id, tr_doc_id=tr_doc_id,
                owner_token_id=owner_token_id, draft_doc_ref=draft_doc_ref, requested_by=requested_by,
                policy_version=policy_version, program=program, args_json=args_json,
                resolved_executable_path=resolved_executable_path,
                resolved_executable_name=resolved_executable_name, executable_origin=executable_origin,
                cwd_relative=cwd_relative, timeout_seconds=timeout_seconds, env_keys_json=env_keys_json,
                status="pending", active_key=active_key, exit_code=None, timed_out=0, cancel_requested=0,
                source_changed_during_run=0, worktree_state_changed=0, recovery_state="none",
                cleanup_pending=0, created_at=now, updated_at=now, owner_instance_id=owner_instance_id,
                owner_marker=owner_marker))
            if progress_owner is not None:
                keys = ("scope_id", "ai_run_id", "hop_id", "provider_attempt_id",
                        "owner_token_id", "project_id", "group_id")
                if progress_owner["project_id"] != project_id or progress_owner["group_id"] != group_id:
                    raise ValueError("self-check progress owner leaves project/group")
                store._execute(sa.insert(tables.tr_self_check_run_progress).values(
                    {"self_check_run_id": rid, **{k: progress_owner[k] for k in keys},
                     "progress_at": _progress_stamp()}))
            if draft and not lock_first:
                _require_open_owner(store, owner_token_id)
            if source_lock_holder is not None:
                store._execute(
                    sa.update(tables.tr_self_check_runs).where(_r.self_check_run_id == rid)
                    .values(source_lock_holder=source_lock_holder))
            if attempt_id is not None:
                store._execute(
                    sa.update(tables.tr_self_check_runs).where(_r.self_check_run_id == rid)
                    .values(attempt_id=attempt_id, input_commit=input_commit))
            if host_node_key is not None:
                store._execute(
                    sa.update(tables.tr_self_check_runs).where(_r.self_check_run_id == rid)
                    .values(host_node_key=host_node_key))
            if reservation is not None:
                store._execute(
                    sa.update(tables.tr_self_check_runs).where(_r.self_check_run_id == rid)
                    .values(cpu_reservation=reservation, cpu_share_requested=cpu_share_requested))
    except Exception as exc:
        if _is_active_key_unique_violation(exc):
            conflict = get_active(project_id, group_id)
            if conflict is not None:
                raise SelfCheckAlreadyRunningError(
                    f"A self-check run is already active for {project_id}/{group_id}",
                    existing_run_id=conflict["self_check_run_id"],
                ) from exc
        raise

    return get_run(rid)  # type: ignore[return-value]


def get_run_for_doc(run_id: str, tr_doc_id: str) -> dict | None:
    """Lookup run ensuring it belongs to the given TR document."""
    row = get_store()._fetch_one(
        sa.select(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _equals(_r.tr_doc_id, tr_doc_id)))
    return _normalize_row(row)


def list_by_doc(
    tr_doc_id: str,
    limit: int = 20,
    cursor: tuple[str, str] | None = None,
) -> list[dict]:
    """List runs for a document ordered by created_at DESC, self_check_run_id DESC."""
    query = sa.select(tables.tr_self_check_runs).where(_equals(_r.tr_doc_id, tr_doc_id))

    if cursor is not None:
        cursor_created_at, cursor_run_id = cursor
        query = query.where(sa.or_(
            _below(_r.created_at, cursor_created_at),
            sa.and_(_equals(_r.created_at, cursor_created_at), _below(_r.self_check_run_id, cursor_run_id))))

    rows = get_store()._fetch_all(
        query.order_by(_r.created_at.desc(), _r.self_check_run_id.desc()).limit(limit))
    return [_normalize_row(r) for r in rows if r is not None]  # type: ignore[misc]


def get_run_for_owner(run_id: str, owner_token_id: str) -> dict | None:
    """Lookup a draft run ensuring it belongs to the given TR(new) token and is still unlinked."""
    row = get_store()._fetch_one(
        sa.select(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _equals(_r.owner_token_id, owner_token_id),
               _r.tr_doc_id.is_(None)))
    return _normalize_row(row)


def list_by_owner(owner_token_id: str, limit: int = 20) -> list[dict]:
    """List a TR(new) token's unlinked draft runs, created_at DESC, self_check_run_id DESC."""
    rows = get_store()._fetch_all(
        sa.select(tables.tr_self_check_runs)
        .where(_equals(_r.owner_token_id, owner_token_id), _r.tr_doc_id.is_(None))
        .order_by(_r.created_at.desc(), _r.self_check_run_id.desc()).limit(limit))
    return [_normalize_row(r) for r in rows if r is not None]  # type: ignore[misc]


def list_drafts_by_group(project_id: str, group_id: str, limit: int = 20) -> list[dict]:
    """List a group's unlinked draft runs, created_at DESC, self_check_run_id DESC."""
    rows = get_store()._fetch_all(
        sa.select(tables.tr_self_check_runs)
        .where(_equals(_r.project_id, project_id), _equals(_r.group_id, group_id), _r.tr_doc_id.is_(None))
        .order_by(_r.created_at.desc(), _r.self_check_run_id.desc()).limit(limit))
    return [_normalize_row(r) for r in rows if r is not None]  # type: ignore[misc]


def link_owner_runs(owner_token_id: str, tr_doc_id: str, project_id: str, group_id: str) -> int:
    """Attach a TR(new) token's draft runs to the TR it registered.

    Only rows of the same project/group that are still unlinked move; a linked row is never
    re-pointed. Active rows move too: their worker thread addresses them by run id only.
    """
    now = now_iso()
    return get_store()._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.owner_token_id, owner_token_id), _r.tr_doc_id.is_(None),
               _equals(_r.project_id, project_id), _equals(_r.group_id, group_id))
        .values(tr_doc_id=tr_doc_id, linked_at=now, updated_at=now))


def get_active(project_id: str, group_id: str) -> dict | None:
    """Return currently active run for (project_id, group_id) if any."""
    key = compute_active_key(project_id, group_id)
    row = get_store()._fetch_one(
        sa.select(tables.tr_self_check_runs)
        .where(_r.active_key == key, _r.status.in_(["pending", "running"])))
    return _normalize_row(row)


def claim_held(run_id: str, claim: str) -> bool:
    """Whether ``claim`` is still the run's current queue claim (``queue_lease_owner``)."""
    row = get_store()._fetch_one(
        sa.select(_r.self_check_run_id)
        .where(_equals(_r.self_check_run_id, run_id), _equals(_r.queue_lease_owner, claim),
               _r.status.in_(["pending", "running"])))
    return row is not None


def mark_running(
    run_id: str,
    *,
    claim: str | None = None,
    source_lock_holder: str | None = None,
    process_owner_kind: str | None = None,
    target_pid: int | None = None,
    target_start_identity: str | None = None,
    supervisor_pid: int | None = None,
    supervisor_start_identity: str | None = None,
    source_head_before: str | None = None,
    source_branch_before: str | None = None,
    source_refs_hash_before: str | None = None,
    source_index_hash_before: str | None = None,
    source_status_hash_before: str | None = None,
    index_lock_before: int | None = None,
) -> dict | None:
    """Transition run from pending to running and persist process ownership metadata.
    ``claim``: a queue worker's claim fence (``_claim_fence``)."""
    store = get_store()
    now = now_iso()
    _validate_hash64(source_refs_hash_before, "source_refs_hash_before")
    _validate_hash64(source_index_hash_before, "source_index_hash_before")
    _validate_hash64(source_status_hash_before, "source_status_hash_before")
    fence, fence_params = _claim_fence(claim)
    affected = store._execute_affected(
        "UPDATE tr_self_check_runs SET"
        " status = 'running',"
        " started_at = COALESCE(started_at, ?),"
        " updated_at = ?,"
        " source_lock_holder = ?,"
        " process_owner_kind = ?,"
        " target_pid = ?,"
        " target_start_identity = ?,"
        " supervisor_pid = ?,"
        " supervisor_start_identity = ?,"
        " source_head_before = ?,"
        " source_branch_before = ?,"
        " source_refs_hash_before = ?,"
        " source_index_hash_before = ?,"
        " source_status_hash_before = ?,"
        " index_lock_before = ?"
        " WHERE self_check_run_id = ? AND status = 'pending' AND recovery_state = 'none'" + fence,
        [
            now, now, source_lock_holder, process_owner_kind,
            target_pid, target_start_identity, supervisor_pid, supervisor_start_identity,
            source_head_before, source_branch_before, source_refs_hash_before,
            source_index_hash_before, source_status_hash_before, index_lock_before,
            run_id, *fence_params,
        ],
    )
    if affected == 0:
        return None
    return get_run(run_id)


def mark_spawn_started(run_id: str, process_owner_kind: str, claim: str | None = None) -> bool:
    """the stamp a spawn writes before its first Popen -- ``process_owner_kind``
    on a pending row with no process recorded yet. From then on a missing target record
    means "a process may exist that no record names" (``tr_self_check_proof.tree_state``),
    not "nothing was spawned". CAS: pending, recovery_state none, no spawn stamped yet;
    False = do not spawn.

    : a queue worker passes its ``claim``; the stamp is written only while that
    claim is the run's current one. The same row is what ``release_expired_claims`` needs
    unstamped, so the stamp and a lease hand-over exclude each other: either this worker
    stamps (and the run is never handed over) or the run was handed over (and this worker
    never spawns)."""
    fence, fence_params = _claim_fence(claim)
    store = get_store()
    with store.transaction():
        _lock_host_capacity(store)
        row = store._fetch_one("SELECT * FROM tr_self_check_runs WHERE self_check_run_id = ?", [run_id])
        if (not row or row["status"] != "pending" or row["cancel_requested"]
                or row["process_owner_kind"] is not None
                or (claim is not None and row.get("queue_lease_owner") != claim)):
            return False
        if row.get("verify_stage_key") and verify_used(row["verify_stage_key"], store) >= row["verify_max_runs"]:
            raise SelfCheckQuotaExhausted()
        return store._execute_affected(
            "UPDATE tr_self_check_runs SET process_owner_kind = ?,"
            " verify_started_count = verify_started_count + CASE WHEN verify_stage_key IS NULL THEN 0 ELSE 1 END"
            " WHERE self_check_run_id = ? AND status = 'pending' AND recovery_state = 'none' AND cancel_requested = 0"
            " AND process_owner_kind IS NULL AND target_pid IS NULL AND supervisor_pid IS NULL" + fence,
            [process_owner_kind, run_id, *fence_params],
        ) > 0


def record_spawn_ownership(
    run_id: str,
    *,
    process_owner_kind: str | None = None,
    target_pid: int | None = None,
    target_start_identity: str | None = None,
    supervisor_pid: int | None = None,
    supervisor_start_identity: str | None = None,
    claim: str | None = None,
) -> bool:
    """what a spawn learnt about the run's processes, stored as soon as it is
    known (right after each Popen, and again when a failed spawn is held) so a later
    reaper proves the tree from it. Only adds: a recorded value is never cleared.
    ``claim``: a queue worker's claim fence (``_claim_fence``). A repeated record writes what
    the row already holds, so the run is matched, not counted. False = the run ended or is
    another claim's."""
    held = [_equals(_r.self_check_run_id, run_id), _r.status.in_(["pending", "running"])]
    if claim is not None:
        held.append(_r.queue_lease_owner == claim)
    coalesce = sa.func.coalesce
    return get_store()._execute_matched(
        sa.update(tables.tr_self_check_runs).where(*held).values(
            process_owner_kind=coalesce(process_owner_kind, _r.process_owner_kind),
            target_pid=coalesce(target_pid, _r.target_pid),
            target_start_identity=coalesce(target_start_identity, _r.target_start_identity),
            supervisor_pid=coalesce(supervisor_pid, _r.supervisor_pid),
            supervisor_start_identity=coalesce(supervisor_start_identity, _r.supervisor_start_identity)),
        sa.select(_r.self_check_run_id).where(*held)) > 0


def clear_spawn_started(run_id: str, claim: str | None = None) -> bool:
    """Undo ``mark_spawn_started`` when the spawn knows it created no process (Popen
    raised). Only while no process is recorded. ``claim``: a queue worker's claim fence -- a
    worker that lost its claim never clears the stamp of the worker that took the run over."""
    fence, fence_params = _claim_fence(claim)
    return get_store()._execute_affected(
        "UPDATE tr_self_check_runs SET process_owner_kind = NULL,"
        " verify_started_count = CASE WHEN verify_started_count > 0 THEN verify_started_count - 1 ELSE 0 END"
        " WHERE self_check_run_id = ? AND status = 'pending' AND process_owner_kind IS NOT NULL"
        " AND target_pid IS NULL AND supervisor_pid IS NULL" + fence,
        [run_id, *fence_params],
    ) > 0


def request_cancel(run_id: str) -> bool:
    """CAS 0 -> 1 for cancel_requested on an active or queued run."""
    store = get_store()
    now = now_iso()
    affected = store._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status.in_(["queued", "pending", "running"]),
               _r.cancel_requested == 0)
        .values(cancel_requested=1, updated_at=now))
    return affected > 0


def mark_recovering(run_id: str, claim: str | None = None) -> dict | None:
    """CAS none -> recovering on orphan active run. ``claim``: a queue worker's claim fence
    (``_claim_fence``) -- a worker that lost its claim never holds the new claimant's run."""
    store = get_store()
    now = now_iso()
    fence, fence_params = _claim_fence(claim)
    affected = store._execute_affected(
        "UPDATE tr_self_check_runs SET recovery_state = 'recovering', updated_at = ?"
        " WHERE self_check_run_id = ? AND status IN ('pending', 'running') AND recovery_state = 'none'" + fence,
        [now, run_id, *fence_params],
    )
    if affected == 0:
        return None
    return get_run(run_id)


def claim_recovering(run_id: str) -> str | None:
    """The CAS of ``mark_recovering`` without its read back (reclaim gate).

    Returns the ``updated_at`` the CAS wrote -- the caller's handle for
    ``abandon_recovering`` -- or None when the row was not an active ``none`` row. Nothing
    runs between the commit and the return, so a caller that got no stamp back never
    holds a fence it does not know of unless the store itself failed after committing."""
    now = now_iso()
    affected = get_store()._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status.in_(["pending", "running"]),
               _r.recovery_state == "none")
        .values(recovery_state="recovering", updated_at=now))
    return now if affected else None


def abandon_recovering(run_id: str, claimed_at: str) -> int:
    """Undo a ``claim_recovering`` whose caller failed before writing any outcome:
    recovering -> none, only while the row is still active, still ``recovering`` and not
    written since the claim (``updated_at`` as the claim left it). 0 = not undone."""
    return get_store()._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status.in_(["pending", "running"]),
               _r.recovery_state == "recovering", _equals(_r.updated_at, claimed_at))
        .values(recovery_state="none", updated_at=now_iso()))


def mark_recovery_incomplete(run_id: str, reason: str) -> dict | None:
    """Mark recovery incomplete, retaining active status and active_key."""
    store = get_store()
    now = now_iso()
    affected = store._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status.in_(["pending", "running"]),
               _r.recovery_state == "recovering")
        .values(recovery_state="incomplete", recovery_reason=_truncate_diagnostic(reason), updated_at=now))
    if affected == 0:
        return None
    return get_run(run_id)


def retry_recovery_incomplete(run_id: str) -> dict | None:
    """CAS incomplete -> recovering for an explicit recovery retry."""
    store = get_store()
    affected = store._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status.in_(["pending", "running"]),
               _r.recovery_state == "incomplete")
        .values(recovery_state="recovering", updated_at=now_iso()))
    return get_run(run_id) if affected else None


def finish_recovered_interrupted(
    run_id: str,
    *,
    cleanup_pending: bool = False,
    cleanup_error: str | None = None,
) -> dict | None:
    """Mark recovered after interruption by restart, clearing active_key."""
    store = get_store()
    now = now_iso()
    affected = store._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status.in_(["pending", "running"]),
               _r.recovery_state == "recovering")
        .values(status="failed", error_code="interrupted_by_restart", recovery_state="recovered",
                active_key=None, cleanup_pending=1 if cleanup_pending else 0,
                cleanup_error=_truncate_diagnostic(cleanup_error), finished_at=now, updated_at=now))
    if affected == 0:
        return None
    return get_run(run_id)


def finish_recovered_cancelled(run_id: str) -> dict | None:
    """A cancel of a run no worker of this process drives, after the release proof
    (a): cancelled, recovered, active_key cleared.

    Same CAS as ``finish_recovered_interrupted``: only a row this caller took into
    ``recovering`` moves."""
    store = get_store()
    now = now_iso()
    affected = store._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status.in_(["pending", "running"]),
               _r.recovery_state == "recovering")
        .values(status="cancelled", recovery_state="recovered", active_key=None, finished_at=now,
                updated_at=now))
    if affected == 0:
        return None
    return get_run(run_id)


def list_orphan_active_runs() -> list[dict]:
    """Return pending/running rows that may need startup recovery."""
    rows = get_store()._fetch_all(
        sa.select(tables.tr_self_check_runs)
        .where(_r.status.in_(["pending", "running"]),
               _r.recovery_state.in_(["none", "recovering", "incomplete"]))
        .order_by(_r.created_at.asc()))
    return [_normalize_row(r) for r in rows if r is not None]  # type: ignore[misc]


def list_recovery_incomplete_project_ids() -> list[str]:
    """Return project IDs that have active runs in recovery_incomplete state."""
    rows = get_store()._fetch_all(
        sa.select(_r.project_id).distinct()
        .where(_r.recovery_state == "incomplete", _r.status.in_(["pending", "running"])))
    return [r["project_id"] for r in rows if r and "project_id" in r]


def has_group_recovery_incomplete(project_id: str, group_id: str) -> bool:
    """Active recovery_incomplete run of this Group (0666 L 2.24.3; idx on project_id, group_id).

    only a run admitted before the queue (``enqueued_at IS NULL``) ran in the Group's
    worktree under its G, so only such a run keeps the Group closed. A queue run executes in its
    own snapshot and holds no G: an unproved one keeps its execution slot (its reservation stays
    in :func:`host_reservations`), never the Group."""
    row = get_store()._fetch_one(
        sa.select(_r.self_check_run_id)
        .where(_equals(_r.project_id, project_id), _equals(_r.group_id, group_id),
               _r.recovery_state == "incomplete", _r.status.in_(["pending", "running"]),
               _r.enqueued_at.is_(None))
        .limit(1))
    return row is not None


def set_cleanup_result(
    run_id: str,
    *,
    cleanup_pending: bool,
    cleanup_error: str | None = None,
) -> dict | None:
    """Update cleanup outcome without affecting status or exit_code."""
    store = get_store()
    now = now_iso()
    affected = store._execute_affected(
        sa.update(tables.tr_self_check_runs).where(_equals(_r.self_check_run_id, run_id))
        .values(cleanup_pending=1 if cleanup_pending else 0,
                cleanup_error=_truncate_diagnostic(cleanup_error), updated_at=now))
    if affected == 0:
        return None
    return get_run(run_id)


def purge_old_terminal(cutoff_iso: str, batch_size: int = 500) -> int:
    """Purge terminal rows older than cutoff. Protects active/recovering/incomplete rows."""
    store = get_store()
    candidates = store._fetch_all(
        sa.select(_r.self_check_run_id)
        .where(_r.status.in_(["completed", "failed", "cancelled"]), _below(_r.finished_at, cutoff_iso),
               _r.cleanup_pending == 0, _r.recovery_state.not_in(["recovering", "incomplete"]),
               _r.active_key.is_(None))
        .order_by(_r.finished_at.asc()).limit(batch_size))
    if not candidates:
        return 0

    ids = [r["self_check_run_id"] for r in candidates]
    return store._execute_affected(
        sa.delete(tables.tr_self_check_runs)
        .where(_r.self_check_run_id.in_(ids), _r.status.in_(["completed", "failed", "cancelled"]),
               _below(_r.finished_at, cutoff_iso), _r.cleanup_pending == 0,
               _r.recovery_state.not_in(["recovering", "incomplete"]), _r.active_key.is_(None)))


def record_stop_reason(run_id: str, reason: str | None) -> None:
    get_store()._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status.in_(["pending", "running"]),
               _r.cancel_requested == 1)
        .values(recovery_reason=reason))


def mark_ended_by_user(row: dict, actor_user_id: str) -> dict | None:
    """Explicit operator override. Audit and terminal CAS commit together."""
    from flowgate.flow.workflow.repository import workflow_events
    store = get_store()
    rid, now = row["self_check_run_id"], now_iso()
    with store.transaction():
        changed = store._execute_affected(
            sa.update(tables.tr_self_check_runs)
            .where(_equals(_r.self_check_run_id, rid), _r.status.in_(["pending", "running"]),
                   _r.cancel_requested == 1, _equals(_r.updated_at, row["updated_at"]))
            .values(status="cancelled", recovery_state="recovered", recovery_reason="marked_ended_by_user",
                    error_code="selfcheck_marked_ended", active_key=None, finished_at=now, updated_at=now))
        if not changed:
            return None
        workflow_events.create({"event_type": "selfcheck_mark_ended", "project_id": row["project_id"],
            "group_id": row["group_id"], "actor_user_id": actor_user_id,
            "from_state": row["status"], "to_state": "cancelled",
            "metadata": json.dumps({"self_check_run_id": rid, "stop_reason": row.get("recovery_reason"),
                                    "process_exit_confirmed": False})})
    return get_run(rid)


def force_end_by_user(run_id: str, actor_user_id: str | None) -> dict | None:
    """Command execution screen [Force stop]: an operator ends a started run now, with no owner-server or
    tree proof and no prior stop request. Audit and terminal CAS commit together. None = the run
    is not started (or already ended)."""
    from flowgate.flow.workflow.repository import workflow_events
    store = get_store()
    row = get_run(run_id)
    if row is None or row["status"] not in ("pending", "running"):
        return None
    now = now_iso()
    with store.transaction():
        changed = store._execute_affected(
            sa.update(tables.tr_self_check_runs)
            .where(_equals(_r.self_check_run_id, run_id), _r.status.in_(["pending", "running"]))
            .values(status="cancelled", recovery_state="recovered", recovery_reason="force_ended_by_user",
                    error_code="selfcheck_force_ended", cancel_requested=1, active_key=None, finished_at=now,
                    updated_at=now))
        if not changed:
            return None
        workflow_events.create({"event_type": "selfcheck_force_end", "project_id": row["project_id"],
            "group_id": row["group_id"], "actor_user_id": actor_user_id,
            "from_state": row["status"], "to_state": "cancelled",
            "metadata": json.dumps({"self_check_run_id": run_id, "process_exit_confirmed": False})})
    return get_run(run_id)
