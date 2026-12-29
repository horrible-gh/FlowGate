"""The periodic merge session sweep and the startup recovery of open merge sessions.

Split out of ``cleanup.py``. ``cleanup`` re-exports these names lazily (module ``__getattr__``), so
importing them from ``flowgate.delivery.gate.merge.cleanup`` keeps working without an import cycle.
This module never imports ``cleanup``; the TTL and orphan judgement it uses lives in ``cleanup_orphan``.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.infra.git.locks import manager as locks
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.locks import orphan_guard
from flowgate.delivery.gate.merge import session_claim
from flowgate.delivery.gate.publish.branch_merge import session_lock, session_unlock
from flowgate.infra.git.credentials import GitServiceError
from flowgate.delivery.gate.merge.cleanup_orphan import (
    _auto_abort_session, _emit_auto_aborted, _judge_orphan, _review_pending_ttl_expired, _session_ttl_expired,
    _ttl_expired,
)
from flowgate.delivery.gate.merge.conflict_state import update_moved

_log = logging.getLogger("flowgate.delivery.gate.merge.cleanup")


def _sweep_tr_session(session: dict, project_id: str) -> None:
    """The sweep's TR branch (088) — the same two outcomes, read off the group worktree.

    Orphan: the revert is no longer in flight, so somebody finished or unwound it outside
    FlowGate; close the row and put the group status back where the session found it, or
    the group would claim a conflict forever. TTL: hand it to the ordinary abort, which is
    the same restore a person's [give up] press performs.
    """
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(session["merge_id"])
    group_id = session["group_id"]
    context = _gs.db_git.session_context(session)
    state = _gs.db_git.get_state(group_id) or {}
    project_name = _gs._project_name(project_id)
    branch = state.get("branch") or context.get("branch")
    wt_path = _gs.src_root(project_name, branch) if (project_name and branch) else None
    if wt_path is None or not wt_path.is_dir():
        return   # slot gone — never guess, same rule as the base-checkout branch
    # a Graph attempt's conflicted merge has a MERGE_HEAD, never a REVERT_HEAD. Its orphan and TTL closes
    # both go through its abort under the group's G (no wait: a busy G is retried next cycle), which re-checks the
    # session and the merge under the lock and closes it only once the merge state is gone.
    if _gs.db_git.session_kind(session) == _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE:
        in_flight = _gs._rev_parse(wt_path, "MERGE_HEAD") is not None
        if in_flight:
            if context.get("review_state") == _gs.TR_CONFLICT_REVIEW_RESOLVED:
                if not _review_pending_ttl_expired(session):
                    return
            elif not _ttl_expired(session.get("touched_at") or session.get("created_at")):
                return
        try:
            _gs.abort_tr_conflict(group_id, merge_id, no_wait=True)
        except Exception:
            _log.warning(
                "graph attempt merge session sweep failed for merge %s", merge_id, exc_info=True
            )
            return
        _emit_auto_aborted(project_id, group_id, merge_id, "ttl_expired" if in_flight else "orphan_recovered")
        return
    in_flight = _gs._revert_in_flight(wt_path)
    if not in_flight:
        _gs.db_git.close_session(merge_id, "aborted")
        _gs._set_status(group_id, context.get("prev_status") or "waiting")
        _emit_auto_aborted(project_id, group_id, merge_id, "orphan_recovered")
        return
    if context.get("review_state") == _gs.TR_CONFLICT_REVIEW_RESOLVED:
        # resolved and waiting for the common review screen.
        if not _review_pending_ttl_expired(session):
            return
    elif not _ttl_expired(session.get("touched_at") or session.get("created_at")):
        return
    try:
        _gs.abort_tr_conflict(group_id, merge_id)
    except Exception:
        _log.warning(
            "tr conflict session auto-abort failed for merge %s", merge_id, exc_info=True
        )
        return
    _emit_auto_aborted(project_id, group_id, merge_id, "ttl_expired")


def _sweep_group_update_session(session: dict, project_id: str) -> None:
    """Recover a group update against the group worktree without changing its state."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(session["merge_id"])
    group_id = session["group_id"]
    context = _gs.db_git.session_context(session)
    state = _gs.db_git.get_state(group_id) or {}
    project_name = _gs._project_name(project_id)
    branch = state.get("branch") or context.get("branch")
    root = _gs.src_root(project_name, branch) if (project_name and branch) else None
    if root is None or not root.is_dir():
        return
    from flowgate.delivery.gate.merge.finalize.reconstruct import restore
    if context.get("reconstruct_head") and not _ttl_expired(session.get("touched_at") or session.get("created_at")):
        return
    merge_head = _gs._run_git(["rev-parse", "--verify", "MERGE_HEAD"], cwd=root)
    if merge_head.returncode != 0:
        restore(root, context)
        _gs.db_git.close_session(merge_id, "aborted")
        return
    if not _ttl_expired(session.get("touched_at") or session.get("created_at")):
        return
    if update_moved(context, root):
        return          # as a person's abort is refused: it waits for its resolution or for a Stop
    # task 3(b): audited on the session like every
    # other session abort (``ref_operations[].stderr_tail`` on failure).
    proc = _gs._abort_merge(root, merge_id=merge_id, reason="group_update_sweep_abort")
    if proc.returncode == 0:
        restore(root, context)
        _gs.db_git.close_session(merge_id, "aborted")
        _emit_auto_aborted(project_id, group_id, merge_id, "ttl_expired")
    else:
        _gs._record_abort_failure(merge_id, "sweep_abort", proc)


def merge_session_sweep(sessions: Optional[list[dict]] = None) -> None:
    """Auto-recover abandoned / orphaned conflict sessions (0205 L §2.5).

    A caller may pass an already-read open-session list; without one this reads
    its own list (the periodic sweep-daemon path). For each open session: skip
    if the base checkout is gone (never guess); close it as an orphan if the
    merge left no MERGE_HEAD on disk; auto-abort it if it has been quiet past
    the TTL; otherwise leave it. Best-effort and fully isolated per session so
    one bad row cannot sink the pass.

    a group merge/review session is handled under its DB session claim
    (``session_claim``), re-read after the claim, and its orphan/TTL closes pass the
    recovery-evidence guard (``_judge_orphan`` / ``_auto_abort_session``). There is no
    sweep leader: every instance runs this pass, the per-session claim keeps two of them
    off the same session.
    """
    from flowgate.delivery.gate.merge import review as _gs
    if sessions is None:
        try:
            sessions = _gs.db_git.list_open_sessions()
        except Exception:
            _log.info("merge session sweep skipped (session table unavailable)", exc_info=True)
            return
    for session in sessions:
        try:
            if _gs.db_git.is_branch_merge_session(session):
                # an ordinary branch merge has no group and no
                # TTL abort — a conflict waiting for an AI or a person is not abandoned
                # because it is quiet. Only a record/workspace mismatch is flagged.
                from flowgate.delivery.gate.merge.branches import merge as branch_merge
                branch_merge.verify_open_attempt(session)
                continue
            group_id = session["group_id"]
            project_id = _gs._project_of_group(group_id)
            kind = _gs.db_git.session_kind(session)
            if kind == _gs.db_git.SESSION_KIND_GROUP_UPDATE:
                _gs._sweep_group_update_session(session, project_id)
                continue
            if kind in _gs.db_git.TR_SESSION_KINDS:
                # 088 — a TR conflict has no MERGE_HEAD anywhere and does not live in the
                # base checkout, so every branch below would call it an orphan and close it
                # while the conflicted revert sat on disk with nothing pointing at it.
                _sweep_tr_session(session, project_id)
                continue
            # a group merge/review session is processed under its session
            # claim; another instance processing it right now makes this pass skip it.
            # Every step below (reconcile, orphan, TTL, interrupted, completed) re-enters
            # the same claim.
            with session_claim.held(int(session["merge_id"]), session_claim.PURPOSE_SWEEP) as claim:
                if claim is None:
                    _log.info(
                        "merge session sweep: merge %s is being processed by another instance — skipped",
                        session.get("merge_id"),
                    )
                    continue
                _sweep_group_merge_session(session, project_id)
        except Exception:
            _log.warning(
                "merge session sweep failed for merge %s", session.get("merge_id"),
                exc_info=True,
            )


def _sweep_group_merge_session(session: dict, project_id: str) -> None:
    """One group merge/review session of the sweep, under its claim.

    The row is re-read first (``claim → fresh → decision``): a caller's list may be an
    old snapshot. The branches are the pre-the earlier implementation ones; only the two orphan closes go
    through :func:`_judge_orphan` now, and a session parked in ``recovery_hold`` gets no
    orphan/TTL judgement at all."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(session["merge_id"])
    fresh = _gs.db_git.get_session(merge_id)
    if fresh is None or fresh.get("status") != "open":
        session_claim.note(merge_id, "skipped")
        return
    session = fresh
    context = _gs.db_git.session_context(session)
    from flowgate.delivery.gate.merge.finalize import recovery
    if recovery.supported(session) and recovery.automatic_blocked(context):
        session_claim.note(merge_id, "abort_pending" if context.get("abort_progress") else "hold_kept")
        return
    review_state = context.get("review_state")
    if review_state == _gs.REVIEW_STATE_COMPLETED:
        # the review finished but the row was never closed.
        _finish_completed_review(session, project_id)
        return
    if review_state in (_gs.REVIEW_STATE_APPLYING, _gs.REVIEW_STATE_RECONCILING):
        # `approve_merge_review` already committed by this point, so
        # MERGE_HEAD is gone from disk exactly like a normal successful merge —
        # every branch below would misread that as an orphan and abort a session
        # that is mid-push or already pushed. This state belongs to
        # reconcile_push_session, not the orphan/TTL sweep.
        if review_state == _gs.REVIEW_STATE_RECONCILING:
            try:
                _gs.reconcile_push_session(merge_id, trigger="periodic")
            except Exception:
                _log.warning(
                    "merge review reconciliation failed for merge_id=%s",
                    merge_id, exc_info=True,
                )
        return
    # an attempt record exists from BEFORE its merge runs.
    # A live runner (its lock holder still owns the project lock) is left
    # alone; one whose runner is gone without ever reaching a conflict is
    # closed as interrupted. Neither is a conflict session.
    phase = merge_target.attempt_phase(session)
    if phase == merge_target.PHASE_IN_PROGRESS:
        return
    if phase == merge_target.PHASE_INTERRUPTED:
        _recover_interrupted(session, project_id, "interrupted")
        return
    if isinstance(context.get(orphan_guard.HOLD_KEY), dict):
        # parked for a person — no orphan / TTL judgement.
        session_claim.note(merge_id, "hold_kept")
        return
    # §9.1/§9.3: a workspace whose marker names another attempt is never
    # read as this session's orphan/TTL case — row and merge state stay.
    if merge_target.session_workspace_ownership(session) in (
        merge_target.OWN_MISMATCH, merge_target.OWN_STALE,
    ):
        _log.warning(
            "merge session %s: target workspace owned by another attempt — left intact",
            merge_id,
        )
        return
    base_root, is_base = merge_target.session_merge_root(session)
    if is_base:
        if base_root is None or not (base_root / ".git").exists():
            return   # checkout gone — do not touch (log only)
    elif base_root is None or not base_root.exists():
        # The managed workspace is gone: no merge state is left on disk to
        # protect, so the session is an orphan like a vanished MERGE_HEAD —
        # unless it carries recovery evidence (guard).
        _judge_orphan(session, project_id, at_boot=False, trigger=orphan_guard.TRIGGER_SWEEP_ORPHAN)
        return
    if not _gs._merge_in_progress(base_root):
        _judge_orphan(session, project_id, at_boot=False, trigger=orphan_guard.TRIGGER_SWEEP_ORPHAN)
        return
    # a resolved session waiting for its review has its own TTL. The TTL is
    # judged again on the row re-read under the TTL lock (``_auto_abort_session``).
    if not _session_ttl_expired(session, review_state):
        return
    _auto_abort_session(session, project_id, base_root, "ttl_expired")


def _recover_interrupted(session: dict, project_id: str, reason: str) -> None:
    """Close an interrupted finalize attempt under the attempt's workspace
    domain and R (the verdict may ask the remote), no wait (0669 unit 9b)."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        lock_ctx, held = session_lock(session, project_id, holder_kind="sweep", publish=True,
                                      mode=locks.NO_WAIT)
    except GitServiceError:
        return   # another git op in progress — try again next cycle
    try:
        fresh = _gs.db_git.get_session(int(session["merge_id"]))
        if fresh is None or fresh.get("status") != "open":
            return
        if merge_target.attempt_phase(fresh) != merge_target.PHASE_INTERRUPTED:
            return
        # under the sweep's claim, fenced before the change (no claim: no-op).
        session_claim.require(int(fresh["merge_id"]), "sweep_interrupted")
        outcome = merge_target.recover_interrupted_attempt(fresh, reason)
        if outcome == merge_target.ATTEMPT_INTERRUPTED:
            _emit_auto_aborted(project_id, fresh["group_id"], int(fresh["merge_id"]), reason)
    finally:
        session_unlock(lock_ctx, held)


def recover_interrupted_claim(session: dict, project_id: str) -> bool:
    """the sweep's interrupted-attempt recovery, run on demand when a new
    attempt is planned onto a target this open attempt still claims.

    Same lock (the attempt's workspace domain + R, no wait) and the same re-read under it
    as :func:`_recover_interrupted`; a group finalize or a branch merge alike. True only
    when the claim was really settled (closed as interrupted, or reconciled to the merge
    that had already landed) — anything else leaves the row, the marker and the tree
    alone and the caller keeps its ``merge_target_busy`` refusal."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(session["merge_id"])
    try:
        lock_ctx, held = session_lock(session, project_id, holder_kind="sweep", publish=True,
                                      mode=locks.NO_WAIT)
    except GitServiceError:
        return False   # somebody is working on it right now — it is not dead
    try:
        fresh = _gs.db_git.get_session(merge_id)
        if fresh is None:
            return False
        if fresh.get("status") != "open":
            return True    # settled meanwhile (another sweep/plan pass)
        if merge_target.attempt_phase(fresh) != merge_target.PHASE_INTERRUPTED:
            return False
        outcome = merge_target.recover_interrupted_attempt(fresh, "interrupted_at_plan")
        if outcome is None:
            return False
        if _gs.db_git.is_branch_merge_session(fresh):
            from flowgate.delivery.gate.merge.branches import merge as branch_merge
            if outcome == merge_target.ATTEMPT_INTERRUPTED:
                branch_merge.record_event(merge_id, branch_merge.EV_FAILED, error="interrupted_at_plan")
        elif outcome == merge_target.ATTEMPT_INTERRUPTED:
            _emit_auto_aborted(project_id, fresh["group_id"], merge_id, "interrupted_at_plan")
        return True
    finally:
        session_unlock(lock_ctx, held)


def _finish_completed_review(session: dict, project_id: str) -> None:
    """Finish a completed review whose row was left open, under the session's workspace
    domain and R, no wait — the same locks a live approve holds until it has closed the
    row itself (0669 unit 9b)."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        lock_ctx, held = session_lock(session, project_id, holder_kind="sweep", publish=True,
                                      mode=locks.NO_WAIT)
    except GitServiceError:
        return   # another git op in progress — try again next cycle
    try:
        fresh = _gs.db_git.get_session(int(session["merge_id"]))
        if fresh is None or fresh.get("status") != "open":
            return
        from flowgate.delivery.gate.merge.finalize import recovery
        context = _gs.db_git.session_context(fresh)
        if context.get("review_state") != _gs.REVIEW_STATE_COMPLETED or recovery.automatic_blocked(context):
            return
        # under the sweep's claim, fenced before the change (no claim: no-op).
        session_claim.require(int(fresh["merge_id"]), "sweep_finish_completed")
        merge_target.finish_completed_review(fresh)
    finally:
        session_unlock(lock_ctx, held)


def _start_sweep_daemon() -> None:
    """Launch the periodic sweep loop once (0205 L §2.6). Idempotent.

    unit 5b (L 2.17.2, 2.26 steps 10~11): the loop is the unified sweep tick
    (``job_sweeper.run_forever``) — job workers, instance liveness, stale locks, expired
    job leases, job claims, recovery retry every SWEEP_TICK_SEC — and it still runs
    merge_session_sweep every SWEEP_INTERVAL_MIN (as ceil(1800 / tick) ticks).
    """
    from flowgate.delivery.gate.merge import review as _gs
    if _gs._sweep_daemon_started:
        return
    _gs._sweep_daemon_started = True
    import threading

    def _loop() -> None:
        from flowgate.delivery.gate.jobs import sweeper as job_sweeper
        job_sweeper.run_forever()

    threading.Thread(target=_loop, name="git-merge-sweep", daemon=True).start()


def _open_sessions_after(sessions: list[dict], touched: set[int]) -> list[dict]:
    """Refresh only rows this startup path may have changed, retaining open ones."""
    from flowgate.delivery.gate.merge import review as _gs
    if not touched:
        return sessions
    result: list[dict] = []
    for session in sessions:
        merge_id = int(session["merge_id"])
        if merge_id not in touched:
            result.append(session)
            continue
        try:
            fresh = _gs.db_git.get_session(merge_id)
        except Exception:
            # A failed refresh must not risk a duplicate orphan abort/event.
            continue
        if fresh and (fresh.get("status") or "") == "open":
            result.append(fresh)
    return result


def _startup_group_session(session: dict, project_id: str) -> bool:
    """One group merge/review session at boot, under its startup claim. The
    branches are the pre-the earlier implementation ones; the orphan close goes through:func:`_judge_orphan`
    (``at_boot``). True when this path may have changed the row (``touched``).

    The listed ``session`` is only a candidate. The judgement
    runs on the row re-read under the session's workspace domain + R (``sweep``, no wait:
    the same lock the sweep's completed/interrupted recoveries hold; busy is left to the
    sweep) — claim → session_lock → fresh re-read (still open?) → the pre-the earlier implementation decisions →
    unlock. A row completed, aborted or parked for a person by someone else after the list
    was read is judged as it is now, and every change is preceded by the claim fence. The
    orphan case is handed to :func:`_judge_orphan` after the unlock; it takes the lock
    again and re-reads the row itself."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(session["merge_id"])
    try:
        lock_ctx, held = session_lock(session, project_id, holder_kind="sweep", publish=True,
                                      mode=locks.NO_WAIT)
    except GitServiceError:
        session_claim.note(merge_id, "skipped")
        _log.info("startup: merge %s workspace is busy — left to the periodic sweep", merge_id)
        return False
    try:
        fresh = _gs.db_git.get_session(merge_id)
        if fresh is None or fresh.get("status") != "open":
            # Settled after the list was read (completed / aborted elsewhere).
            session_claim.note(merge_id, "skipped")
            return True
        session = fresh
        group_id = session.get("group_id")
        context = _gs.db_git.session_context(session)
        from flowgate.delivery.gate.merge.finalize import recovery
        if recovery.supported(session) and recovery.automatic_blocked(context):
            session_claim.note(merge_id, "abort_pending" if context.get("abort_progress") else "hold_kept")
            return False
        review_state = context.get("review_state")
        if review_state == _gs.REVIEW_STATE_COMPLETED:
            # the review finished (ledger may already say
            # merged) but the process died before the row was closed.
            if not session_claim.check(merge_id, "startup_finish_completed"):
                return False
            merge_target.finish_completed_review(session)
            return True
        if review_state in (_gs.REVIEW_STATE_APPLYING, _gs.REVIEW_STATE_RECONCILING):
            # the commit already landed by this
            # point, so MERGE_HEAD is gone exactly like an ordinary successful
            # merge — re-affirm 'conflict' (still not merged from the group's
            # point of view) and let the immediate reconcile scan below settle
            # push-unknown/post-push-cleanup sessions without waiting a full
            # PUSH_RECONCILE_RETRY_INTERVAL_SEC.
            if not session_claim.check(merge_id, "startup_reaffirm"):
                return False
            _gs._set_status(group_id, "conflict", merge_id=merge_id)
            return True
        # every lock is stale at boot, so an attempt that
        # never reached a conflict was interrupted by the restart itself.
        # (The pre-restart lock row is still present until the force-release
        # below, so the live-runner test is skipped here: at boot nothing runs.)
        boot_phase = merge_target.attempt_phase(session, at_boot=True)
        if boot_phase == merge_target.PHASE_IN_PROGRESS:
            # unit 6b: only a final approval job's attempt reads as in
            # progress at boot; that job settles it itself when it resumes.
            return False
        if boot_phase != merge_target.PHASE_CONFLICT:
            # A merge that already landed is reconciled to completed; one that
            # did not is closed as interrupted; an unprovable one stays open.
            if not session_claim.check(merge_id, "startup_interrupted"):
                return False
            outcome = merge_target.recover_interrupted_attempt(session, "interrupted_by_restart")
            if outcome == merge_target.ATTEMPT_INTERRUPTED:
                _emit_auto_aborted(project_id, group_id, merge_id, "interrupted_by_restart")
            return True
        # §9.1/§9.3: a workspace owned by another attempt is left as it is.
        if merge_target.session_workspace_ownership(session) in (
            merge_target.OWN_MISMATCH, merge_target.OWN_STALE,
        ):
            _log.warning(
                "startup: merge %s target workspace owned by another attempt — left intact",
                merge_id,
            )
            return False
        # The conflict lives where the attempt pinned it: the base checkout
        # for a base/legacy target, the deterministic managed workspace
        # (recomputed from the recorded target) otherwise.
        base_root, _is_base = merge_target.session_merge_root(session)
        merge_head_exists = bool(
            base_root and base_root.exists() and _gs._merge_in_progress(base_root)
        )
        if merge_head_exists:
            # Re-affirm the status only (§2.6).
            if not session_claim.check(merge_id, "startup_reaffirm"):
                return False
            _gs._set_status(group_id, "conflict", merge_id=merge_id)
            return False
    finally:
        session_unlock(lock_ctx, held)
    # no MERGE_HEAD is no longer enough to close the session — the
    # guard re-reads the row and the disk under the lock and closes only a session
    # without recovery evidence; one with evidence is resumed or held.
    _judge_orphan(session, project_id, at_boot=True, trigger=orphan_guard.TRIGGER_STARTUP_ORPHAN)
    return True


# ── Boot recovery (P scenario 7 / L) ───────────────
# Startup recovery lives in git/cleanup.py; it releases every stale project lock,
# including tr2: holders, without a prefix allowlist.


def startup_recovery() -> None:
    """Heal conflict sessions, then sweep + start the daemon at boot (0205 L §2.6).

    A live MERGE_HEAD session is left in 'conflict' (state re-affirmed) but no lock
    is re-acquired — the base is protected by the state gate, not a mutex (0205
    ). Sessions with no MERGE_HEAD go through the orphan guard (closed
    only without recovery evidence, otherwise resumed or held), each group session under
    its startup claim. Finally a sweep reclaims TTL-expired sessions and the daemon
    repeats it periodically."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        sessions = _gs.db_git.list_open_sessions()
        touched: set[int] = set()
        for session in sessions:
            merge_id = session["merge_id"]
            group_id = session.get("group_id")
            try:
                if _gs.db_git.is_branch_merge_session(session):
                    # workspace / owner marker / MERGE_HEAD /
                    # attempt state / conflict files / review state are compared with the
                    # record; a mismatch is flagged interrupted (never read as success).
                    from flowgate.delivery.gate.merge.branches import merge as branch_merge
                    branch_merge.verify_open_attempt(session, at_boot=True)
                    touched.add(int(merge_id))
                    continue
                project_id = _gs._project_of_group(group_id)
                kind = _gs.db_git.session_kind(session)
                if kind == _gs.db_git.SESSION_KIND_GROUP_UPDATE:
                    # Its MERGE_HEAD lives in the group worktree; never rewrite group status.
                    continue
                if kind in _gs.db_git.TR_SESSION_KINDS:
                    # 088 — re-affirm the status and leave the on-disk question to the
                    # sweep at the end of this function, which knows where to look.
                    _gs._set_status(group_id, "conflict", merge_id=merge_id)
                    continue
                # each group merge/review session is recovered under its
                # session claim. A session another live instance is processing right now
                # (claim held, lease valid, owner ALIVE) is left to it entirely.
                with session_claim.held(int(merge_id), session_claim.PURPOSE_STARTUP) as claim:
                    if claim is None:
                        _log.info(
                            "startup: merge %s is being processed by another instance — left to it",
                            merge_id,
                        )
                        continue
                    if _startup_group_session(session, project_id):
                        touched.add(int(merge_id))
            except Exception:
                _log.warning("git session recovery failed for merge %s", merge_id, exc_info=True)
        # unit 9c: no project lock rows are written any more, so there is nothing
        # to force-release here. Domain locks left by a dead instance are reclaimed by
        # the lock manager's stale judgement (L 2.9) and the job sweeper.
        # The original snapshot is only a candidate-id list here; reconcile_push_session
        # re-reads each row and re-checks its guard before changing it.
        _gs.reconcile_due_merge_review_sessions("server_startup", sessions=sessions)
        # Sweep consumes context/timestamps, so refresh rows startup/reconcile could change.
        _gs.merge_session_sweep(sessions=_open_sessions_after(sessions, touched))
        _gs._start_sweep_daemon()
    except Exception:
        # Table may not exist yet (pre-migration boot) — recovery is best-effort.
        _log.info("git startup recovery skipped", exc_info=True)
