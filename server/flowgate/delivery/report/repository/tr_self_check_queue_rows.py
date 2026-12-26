"""The rows of the Self-check queue: inserting a queued request, cancelling and failing it,
the order and claim of the next request, its lease, the wait limit and re-queue, and the
lookups the queue workers and the card screens use.

Split out of ``tr_self_check_runs.py``, which imports every name here back, so
``flowgate.delivery.report.repository.tr_self_check_runs`` still exports them. This module must
not import ``tr_self_check_runs``.
"""
from __future__ import annotations

import json
import uuid
from typing import Callable

import sqlalchemy as sa

from flowgate.infra.db import dialect as _dialect
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.delivery.report.repository.tr_self_check_rows import (
    SelfCheckQuotaExhausted, _below, _equals, _lock_host_capacity, _normalize_row, _progress_stamp,
    _require_open_owner, _truncate_diagnostic, _validate_hash64, decide_reservation, get_run,
    host_reservations, verify_used,
)
from flowgate.delivery.report.repository.tr_self_check_scopes import _require_progress_owner

_r = tables.tr_self_check_runs.c


# ── 0053 1-B: the Self-check queue (migration 201) ──────────────────────────────
#
# A queue run is inserted as ``queued`` (no active_key, no reservation, no G). A queue worker
# claims it -- ``queued -> pending`` with a lease and its processor reservation, decided under
# the capacity lock like an admission -- and from then on the run follows the ordinary
# pending -> running -> terminal path, recovery and reaper included. Order: oldest request
# first (``queue_order``, microseconds, set once), projects alternating (the project whose last
# claim, ``queue_claimed_at``, is the oldest goes next). ``enqueued_at`` is the wait clock (the
# store's ``now_iso`` format); a system re-queue restarts it and keeps the order.

QUEUED = "queued"
QUEUE_TERMINAL = ("completed", "failed", "cancelled")


def create_queued(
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
    *,
    run_id: str,
    snapshot_path: str,
    queue_key: str,
    owner_token_id: str | None = None,
    draft_doc_ref: str | None = None,
    attempt_id: str | None = None,
    input_commit: str | None = None,
    cpu_share_requested: int | None = None,
    owner_marker: str | None = None,
    source_before: dict | None = None,
    progress_owner: dict | None = None,
    supersede_code: str | None = None,
    verify_limits: dict | None = None,
) -> dict:
    """Insert a ``queued`` run (0053 1-B). No active_key: a Group may queue any number of runs.

    The draft-owner rule (``_require_open_owner``) and the managed provider scope fence
    (``_require_progress_owner`` under the capacity lock) are the same as ``create_pending``'s,
    in the insert's transaction. ``source_before`` is the worktree identity the snapshot was
    taken from (``tr_self_check_service._probe``); it is stored as the run's *_before fields.

    rev2 -- the same card queuing again: with ``supersede_code`` the card's (``queue_key``)
    waiting requests OLDER than this one are cancelled with that code in the insert's own
    transaction. Every enqueue takes the capacity lock first, so enqueues of one card are
    serialized: the new row's ``queue_order`` is set under the lock above every order the card
    already has, and only rows below it are cancelled. Two requests of one card racing each
    other therefore end with exactly the later-committed one queued -- never both cancelled.
    The cancelled rows are returned in the result's ``superseded_runs`` (for snapshot removal
    and events; not a stored column)."""
    if tr_doc_id is None and not (owner_token_id and draft_doc_ref):
        raise ValueError("a draft self-check run needs owner_token_id and draft_doc_ref")
    before = source_before or {}
    for key in ("refs_hash", "index_hash", "status_hash"):
        _validate_hash64(before.get(key), "source_%s_before" % key)
    store = get_store()
    now = now_iso()
    args_json = json.dumps(list(args), ensure_ascii=False)
    env_keys_json = json.dumps(sorted(set(env_keys)), ensure_ascii=False)
    superseded: list[dict] = []
    with store.transaction():
        # rev2: every enqueue serializes on the capacity row (the claim takes it too), so the
        # card's order below and its supersede are decided against committed rows only.
        _lock_host_capacity(store)
        if progress_owner is not None:
            _require_progress_owner(store, progress_owner, project_id, group_id)
        if verify_limits is not None and verify_used(verify_limits["stage_key"], store) >= verify_limits["max_runs"]:
            raise SelfCheckQuotaExhausted()
        order = _card_next_order(store, queue_key)
        draft = tr_doc_id is None
        lock_first = store.dialect != _dialect.SQLITE
        if draft and lock_first:
            _require_open_owner(store, owner_token_id)
        store._execute(sa.insert(tables.tr_self_check_runs).values(
            self_check_run_id=run_id, project_id=project_id, group_id=group_id, tr_doc_id=tr_doc_id,
            owner_token_id=owner_token_id, draft_doc_ref=draft_doc_ref, requested_by=requested_by,
            policy_version=policy_version, program=program, args_json=args_json,
            resolved_executable_path=resolved_executable_path,
            resolved_executable_name=resolved_executable_name, executable_origin=executable_origin,
            cwd_relative=cwd_relative, timeout_seconds=timeout_seconds, env_keys_json=env_keys_json,
            status="queued", active_key=None, exit_code=None, timed_out=0, cancel_requested=0,
            source_changed_during_run=0, worktree_state_changed=0, recovery_state="none",
            cleanup_pending=0, created_at=now, updated_at=now, owner_marker=owner_marker,
            attempt_id=attempt_id, input_commit=input_commit, cpu_share_requested=cpu_share_requested,
            enqueued_at=now, snapshot_path=snapshot_path, queue_key=queue_key, queue_requeue_count=0,
            queue_order=order, source_head_before=before.get("head"),
            source_branch_before=before.get("branch"), source_refs_hash_before=before.get("refs_hash"),
            source_index_hash_before=before.get("index_hash"),
            source_status_hash_before=before.get("status_hash"),
            index_lock_before=(None if before.get("index_lock") is None
                               else int(bool(before.get("index_lock"))))))
        if progress_owner is not None:
            keys = ("scope_id", "ai_run_id", "hop_id", "provider_attempt_id",
                    "owner_token_id", "project_id", "group_id")
            store._execute(sa.insert(tables.tr_self_check_run_progress).values(
                {"self_check_run_id": run_id, **{k: progress_owner[k] for k in keys},
                 "progress_at": _progress_stamp()}))
        if draft and not lock_first:
            _require_open_owner(store, owner_token_id)
        if verify_limits is not None:
            store._execute(
                sa.update(tables.tr_self_check_runs).where(_equals(_r.self_check_run_id, run_id))
                .values(verify_stage_key=verify_limits["stage_key"], verify_max_runs=verify_limits["max_runs"],
                        verify_timeout_sec=verify_limits["run_timeout_sec"]))
        if supersede_code is not None:
            other = sa.null() if run_id is None else _r.self_check_run_id != run_id
            older = store._fetch_all(
                sa.select(_r.self_check_run_id)
                .where(_equals(_r.queue_key, queue_key), _r.status == "queued", other,
                       _r.queue_order < order)) or []
            for item in older:
                if store._execute_affected(
                        sa.update(tables.tr_self_check_runs)
                        .where(_equals(_r.self_check_run_id, item["self_check_run_id"]), _r.status == "queued",
                               _equals(_r.queue_key, queue_key), _r.queue_order < order)
                        .values(status="cancelled", error_code=supersede_code, cancel_requested=1,
                                finished_at=now, updated_at=now)):
                    superseded.append(item["self_check_run_id"])
    row = get_run(run_id)
    if row is not None:
        row["superseded_runs"] = [r for r in (get_run(rid) for rid in superseded) if r is not None]
    return row  # type: ignore[return-value]


def _card_next_order(store, queue_key: str) -> str:
    """The ``queue_order`` of a card's new request, under the capacity lock: now (UTC,
    microseconds), raised above the card's highest order when the clock did not move past it,
    so a card's requests are strictly ordered by the order they were stored in."""
    from datetime import datetime, timedelta
    order = _progress_stamp()
    top = store._fetch_one(
        sa.select(sa.func.max(_r.queue_order).label("top")).where(_equals(_r.queue_key, queue_key)))
    highest = (top or {}).get("top")
    if highest and highest >= order:
        order = (datetime.fromisoformat(highest) + timedelta(microseconds=1)).isoformat(timespec="microseconds")
    return order


def _end_queued(run_id: str, status: str, error_code: str | None, cancel: bool,
                detail: str | None = None) -> dict | None:
    now = now_iso()
    affected = get_store()._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status == "queued")
        .values(status=status, error_code=error_code,
                cancel_requested=1 if cancel else _r.cancel_requested,
                stderr_tail=sa.func.coalesce(_truncate_diagnostic(detail), _r.stderr_tail),
                finished_at=now, updated_at=now))
    return get_run(run_id) if affected else None


def cancel_queued(run_id: str, error_code: str | None = None) -> dict | None:
    """CAS queued -> cancelled (a waiting request that never started). None = not queued."""
    return _end_queued(run_id, "cancelled", error_code, True)


def fail_queued(run_id: str, error_code: str, detail: str | None = None) -> dict | None:
    """CAS queued -> failed with ``error_code`` (wait limit, snapshot failure); ``detail`` (the
    reason) goes to ``stderr_tail``. None = not queued."""
    return _end_queued(run_id, "failed", error_code, False, detail)


def queued_of_card(queue_key: str, *, exclude_run_id: str | None = None) -> list[dict]:
    """The card's queued (not started) runs, oldest first."""
    rows = get_store()._fetch_all(
        sa.select(tables.tr_self_check_runs)
        .where(_equals(_r.queue_key, queue_key), _r.status == "queued")
        .order_by(_r.queue_order.asc(), _r.self_check_run_id.asc()))
    return [_normalize_row(r) for r in rows if r and r["self_check_run_id"] != exclude_run_id]


def card_runs(queue_key: str, limit: int = 20) -> list[dict]:
    """The card's queue runs, newest first."""
    rows = get_store()._fetch_all(
        sa.select(tables.tr_self_check_runs).where(_equals(_r.queue_key, queue_key))
        .order_by(_r.queue_order.desc(), _r.self_check_run_id.desc()).limit(limit))
    return [_normalize_row(r) for r in rows if r is not None]  # type: ignore[misc]


def list_queued(limit: int = 500) -> list[dict]:
    """Every queued run in queue order (oldest request first)."""
    rows = get_store()._fetch_all(
        sa.select(tables.tr_self_check_runs).where(_r.status == "queued")
        .order_by(_r.queue_order.asc(), _r.self_check_run_id.asc()).limit(limit))
    return [_normalize_row(r) for r in rows if r is not None]  # type: ignore[misc]


def queue_position(run_id: str) -> int | None:
    """1-based place of a queued run in the whole queue's order; None when it is not queued."""
    row = get_run(run_id)
    if not row or row["status"] != QUEUED:
        return None
    order = row["queue_order"]
    ahead = get_store()._fetch_one(
        sa.select(sa.func.count().label("n")).select_from(tables.tr_self_check_runs)
        .where(_r.status == "queued",
               sa.or_(_below(_r.queue_order, order),
                      sa.and_(_equals(_r.queue_order, order), _r.self_check_run_id < run_id))))
    return int(ahead["n"]) + 1


def _copies_in_use(store, copy_of: Callable[[dict], str | None]) -> set[str]:
    """the test copies (worktrees) the active (pending / running) runs are using. A run's
    copy is the ``copy_key`` its claim stored (``claim_next_queued``, migration 233): one value
    every worker reads from the store and kept until the run ends, so a run whose request can no
    longer be read on disk still holds its copy. Only a run claimed before that column existed
    falls back to ``copy_of``; a run whose copy is unknown (not a queue run) holds none."""
    rows = store._fetch_all(
        sa.select(_r.self_check_run_id, _r.snapshot_path, _r.copy_key)
        .where(_r.status.in_(["pending", "running"]),
               sa.or_(_r.copy_key.is_not(None), _r.snapshot_path.is_not(None)))) or []
    return {copy for copy in (r["copy_key"] or copy_of(r) for r in rows) if copy}


def _next_queued(store, copy_of: Callable[[dict], str | None] | None = None) -> dict | None:
    """The queue's next run: projects alternate (the project whose last queue claim is the
    oldest, or that never had one, goes first; ties by its oldest request), oldest request
    first inside a project. Cancel-requested rows are skipped (their cancel ends them).

    rev2: every project with a waiting request is a candidate however long the queue is --
    each project's oldest request is taken over the WHOLE queue (one row per project) before
    the alternation picks a project; nothing cuts the queue to its first N rows.

    ``copy_of`` names the test copy (``{work}/test/flow``, ``{work}/test/line/NN``: the
    worktree) a run uses. One run per worktree at a time: a request whose copy an active run is
    using is skipped and the next one is taken -- in the same project first, then in the next
    project of the alternation. Runs of different copies (``flow`` and a line, two lines) start
    side by side. A request whose copy is unknown is never skipped (it fails on its own when it
    starts). Without ``copy_of`` nothing is skipped."""
    firsts = store._fetch_all(
        sa.select(_r.project_id, sa.func.min(_r.queue_order).label("first_order"))
        .where(_r.status == "queued", _r.cancel_requested == 0).group_by(_r.project_id)) or []
    if not firsts:
        return None
    first = {r["project_id"]: r["first_order"] or "" for r in firsts}
    projects = sorted(first)
    last: dict[str, str] = {}
    for at in range(0, len(projects), 500):
        chunk = projects[at:at + 500]
        for r in store._fetch_all(
                sa.select(_r.project_id, sa.func.max(_r.queue_claimed_at).label("last_claim"))
                .where(_r.queue_claimed_at.is_not(None), _r.project_id.in_(chunk))
                .group_by(_r.project_id)) or []:
            last[r["project_id"]] = r["last_claim"]
    order = sorted(projects, key=lambda p: (last.get(p) is not None, last.get(p) or "", first[p], p))
    if copy_of is None:
        return store._fetch_one(
            sa.select(tables.tr_self_check_runs)
            .where(_r.status == "queued", _r.cancel_requested == 0, _r.project_id == order[0])
            .order_by(_r.queue_order.asc(), _r.self_check_run_id.asc()).limit(1))
    busy = _copies_in_use(store, copy_of)
    for project in order:
        for row in store._fetch_all(
                sa.select(tables.tr_self_check_runs)
                .where(_r.status == "queued", _r.cancel_requested == 0, _r.project_id == project)
                .order_by(_r.queue_order.asc(), _r.self_check_run_id.asc())) or []:
            copy = copy_of(row) if busy else None
            if copy is None or copy not in busy:
                return row
    return None


def host_active_runs(host_node_key: str | None, exclude: list[str] | None = None) -> int:
    """How many active (pending/running) runs count against the host, by the same rule as
    ``host_reservations``. ``exclude``: run ids left out (claimed runs still waiting for
    the command RAM budget -- the status counts them as waiting, not running)."""
    active = (sa.select(sa.func.count().label("n")).select_from(tables.tr_self_check_runs)
              .where(_r.status.in_(["pending", "running"])))
    if host_node_key is not None:
        active = active.where(sa.or_(_r.host_node_key == host_node_key, _r.host_node_key.is_(None)))
    ids = sorted(set(exclude or []))[:500]
    if ids:
        active = active.where(_r.self_check_run_id.not_in(ids))
    row = get_store()._fetch_one(active) or {}
    return int(row.get("n") or 0)


def count_queued() -> int:
    """Requests waiting in the queue (not cancelled)."""
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("n")).select_from(tables.tr_self_check_runs)
        .where(_r.status == "queued", _r.cancel_requested == 0)) or {}
    return int(row.get("n") or 0)


def claim_next_queued(instance_id: str, lease_until: str, host_node_key: str | None,
                      host_capacity: tuple[int, int], *, max_runs: int | None = None,
                      max_share: int | None = None,
                      copy_of: Callable[[dict], str | None] | None = None) -> dict | None:
    """Claim the queue's next run for a worker of ``instance_id``: ``queued -> pending`` with the
    lease, the owning instance, the host and the processor reservation (decided exactly as an
    admission does, under the capacity lock, from the host's active and protected runs). None =
    nothing queued or no processor free -- the request waits; it is never refused.

    rev2: ``queue_lease_owner`` is a token new for every claim (``<instance>/<random>``), not the
    instance id, so two claims of one run -- even by workers of the same instance after a lease
    hand-over -- never match each other. The worker passes it as ``claim`` to every write it
    makes on the run (``_claim_fence``).

    (the Self-check command line): ``max_runs`` -- at most that many active runs on the
    host (0 = none start); ``max_share`` -- no run is granted more processors than that.

    ``copy_of`` -- the test copy (worktree) of a run; a queued run whose copy an active
    run is using is skipped (``_next_queued``). The claim stores the claimed run's copy in
    ``copy_key``, where every worker's later claim reads it until the run ends. Claims are
    serialized on the capacity lock, so two workers never start two runs of one copy."""
    store = get_store()
    limit, serial_reserve = host_capacity
    with store.transaction():
        _lock_host_capacity(store)
        if max_runs is not None and host_active_runs(host_node_key) >= max_runs:
            return None
        total, _protected = host_reservations(host_node_key, limit)
        if limit - total < 1:
            return None
        row = _next_queued(store, copy_of)
        if row is None:
            return None
        desired = min(max(1, int(row.get("cpu_share_requested") or 1)), limit)
        if max_share is not None:
            desired = max(1, min(desired, max_share))
        reservation = decide_reservation(limit, serial_reserve, total, desired)
        if reservation is None:
            return None
        now = now_iso()
        claim = f"{instance_id}/{uuid.uuid4().hex}"
        copy_key = copy_of(row) if copy_of is not None else None
        affected = store._execute_affected(
            sa.update(tables.tr_self_check_runs)
            .where(_equals(_r.self_check_run_id, row["self_check_run_id"]), _r.status == "queued",
                   _r.cancel_requested == 0)
            .values(status="pending", queue_lease_owner=claim, queue_lease_until=lease_until,
                    owner_instance_id=instance_id, host_node_key=host_node_key, cpu_reservation=reservation,
                    started_at=now, queue_claimed_at=_progress_stamp(), copy_key=copy_key, updated_at=now))
    return get_run(row["self_check_run_id"]) if affected else None


def renew_lease(run_id: str, claim: str, lease_until: str) -> bool:
    """The claiming worker keeps its lease while it drives the run. False = ``claim`` is no
    longer the run's claim (handed over, ended): the worker must stop driving the run. Two
    renewals in one second write the same ``lease_until``, so the run is matched, not counted."""
    held = (_equals(_r.self_check_run_id, run_id), _equals(_r.queue_lease_owner, claim),
            _r.status.in_(["pending", "running"]))
    return get_store()._execute_matched(
        sa.update(tables.tr_self_check_runs).where(*held).values(queue_lease_until=lease_until),
        sa.select(_r.self_check_run_id).where(*held)) > 0


_UNSPAWNED = (_r.status == "pending", _r.enqueued_at.is_not(None), _r.recovery_state == "none",
              _r.process_owner_kind.is_(None), _r.target_pid.is_(None), _r.supervisor_pid.is_(None))


def release_expired_claims(now: str) -> list[str]:
    """Claims whose lease lapsed before anything was spawned go back to the queue, keeping their
    order, so another worker takes them over. A run that may have a process is never touched
    here: it stays for the recovery / reaper proof (``tr_self_check_service``)."""
    store = get_store()
    rows = store._fetch_all(
        sa.select(_r.self_check_run_id)
        .where(*_UNSPAWNED, _r.queue_lease_until.is_not(None), _below(_r.queue_lease_until, now))) or []
    released = []
    for row in rows:
        if store._execute_affected(
                sa.update(tables.tr_self_check_runs)
                .where(_equals(_r.self_check_run_id, row["self_check_run_id"]), *_UNSPAWNED,
                       _below(_r.queue_lease_until, now))
                .values(status="queued", queue_lease_owner=None, queue_lease_until=None,
                        owner_instance_id=None, cpu_reservation=None, started_at=None,
                        updated_at=now_iso())):
            released.append(row["self_check_run_id"])
    return released


def queued_waiting_since(cutoff: str) -> list[dict]:
    """Queued runs whose wait clock (``enqueued_at``) started before ``cutoff``."""
    rows = get_store()._fetch_all(
        sa.select(tables.tr_self_check_runs)
        .where(_r.status == "queued", _below(_r.enqueued_at, cutoff)).order_by(_r.queue_order.asc()))
    return [_normalize_row(r) for r in rows if r is not None]  # type: ignore[misc]


def requeue_waited(run_id: str, expected_enqueued_at: str) -> dict | None:
    """The system's one re-queue of a run that waited past the limit: the wait clock restarts,
    the order (``queue_order``) is kept, the count goes up. CAS on the clock it read."""
    now = now_iso()
    affected = get_store()._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status == "queued",
               _equals(_r.enqueued_at, expected_enqueued_at))
        .values(enqueued_at=now, queue_requeue_count=_r.queue_requeue_count + 1, updated_at=now))
    return get_run(run_id) if affected else None


def requeue_recovered(run_id: str, owner_marker: str | None = None) -> dict | None:
    """A queue run interrupted by a restart, after the recovery proof (owner dead, tree empty)
    took it into ``recovering``: back to ``queued`` with its snapshot, order and request, the
    process records cleared and the wait clock restarted. Same CAS as
    ``finish_recovered_interrupted``; only queue runs (``enqueued_at`` set) move."""
    now = now_iso()
    affected = get_store()._execute_affected(
        sa.update(tables.tr_self_check_runs)
        .where(_equals(_r.self_check_run_id, run_id), _r.status.in_(["pending", "running"]),
               _r.recovery_state == "recovering", _r.enqueued_at.is_not(None), _r.cancel_requested == 0)
        .values(status="queued", recovery_state="none", recovery_reason=None, enqueued_at=now,
                queue_lease_owner=None, queue_lease_until=None, owner_instance_id=None, cpu_reservation=None,
                started_at=None, process_owner_kind=None, target_pid=None, target_start_identity=None,
                supervisor_pid=None, supervisor_start_identity=None, cancel_requested=0,
                owner_marker=sa.func.coalesce(owner_marker, _r.owner_marker), updated_at=now))
    return get_run(run_id) if affected else None


def group_open_runs(project_id: str, group_id: str) -> list[dict]:
    """The Group's queued, claimed and running runs (legacy G run included), oldest first."""
    rows = get_store()._fetch_all(
        sa.select(tables.tr_self_check_runs)
        .where(_equals(_r.project_id, project_id), _equals(_r.group_id, group_id),
               _r.status.in_(["queued", "pending", "running"]))
        .order_by(_r.created_at.asc(), _r.queue_order.asc(), _r.self_check_run_id.asc()))
    return [_normalize_row(r) for r in rows if r is not None]  # type: ignore[misc]


def snapshot_cleanup_pending(limit: int = 50) -> list[dict]:
    """Ended queue runs whose snapshot removal failed, for the next pass to retry."""
    rows = get_store()._fetch_all(
        sa.select(tables.tr_self_check_runs)
        .where(_r.cleanup_pending == 1, _r.snapshot_path.is_not(None),
               _r.status.in_(["completed", "failed", "cancelled"]))
        .order_by(_r.finished_at.asc()).limit(limit))
    return [_normalize_row(r) for r in rows if r is not None]  # type: ignore[misc]
