"""Push reconciliation of a merge review session and its periodic sweep (moved from ``review``)."""
from __future__ import annotations

from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GIT_LOCAL_TIMEOUT_SEC, GitServiceError, PUSH_RECONCILE_RETRY_INTERVAL_SEC, RECONCILE_AUTO_RETRY_KINDS,
    RECONCILE_BACKOFF_MAX_SEC, RECONCILE_MAX_CYCLES, RECONCILE_MAX_INTEGRATIONS, REVIEW_STATE_RECONCILING,
    _MERGE_REVIEW_KINDS, _is_branch_merge_session, _log, db_git, merge_target, preserve, reconcile_plan,
)
from flowgate.delivery.gate.merge.review_common import (
    _session_project,
)
from flowgate.delivery.gate.merge.review_complete import (
    _complete_merge_review, _preserve_gate,
)
from flowgate.delivery.gate.merge.review_reconcile_state import (
    _ReconcileRun, _enter_auth_required, _enter_local_mismatch, _enter_retry_exhausted, _iso_is_due,
    _reconcile_ancestry, _reconcile_claim_lost, _reconcile_claim_ok, _reconcile_local_state,
    _reconcile_transient, _seconds_from_now_iso,
)
from flowgate.delivery.gate.merge.review_reconcile_steps import (
    _reconcile_complete, _reconcile_fetch, _reconcile_integrate, _reconcile_probe, _reconcile_repush,
    _reconcile_rewritten,
)
from flowgate.delivery.gate.merge.review_session_git import (
    _run_session_git,
)


def _reconcile_backoff_seconds(cycle: int) -> int:
    """§3.1: ``min(PUSH_RECONCILE_RETRY_INTERVAL_SEC * 2**(c-1), RECONCILE_BACKOFF_MAX_SEC)``."""
    c = max(int(cycle), 1)
    return min(PUSH_RECONCILE_RETRY_INTERVAL_SEC * 2 ** (c - 1), RECONCILE_BACKOFF_MAX_SEC)


def reconcile_push_session(merge_id: int, trigger: str = "periodic") -> Optional[dict]:
    """``reconcile_push_session`` — settles a session stuck in
    ``reconciling`` after a push whose result this process never learned.

    after the lock, the kind re-check and the the earlier implementation preservation gate, one
    reconcile *cycle* runs the non-destructive state machine of
    ``git/reconcile_plan.py``. It never discards the resolution commit: an unchanged
    remote gets the SAME preserved commit pushed again (``--force-with-lease`` on the
    exact remote SHA, a bounded number of cycles); a remote that already holds it is
    completed through the common completer; a remote ahead with another group's work
    is integrated off-tree (``merge-tree`` + ``commit-tree``), pinned, re-verified and
    pushed; only a real conflict, an unverifiable integration, rejected credentials,
    a rewritten remote or a spent budget is handed to a person. It never parks the
    session back at the pending-review state and its only reset is the verified
    hand-off reset."""
    session = db_git.get_session(merge_id)
    if session is None or db_git.session_kind(session) not in _MERGE_REVIEW_KINDS:
        return None
    group_id = session.get("group_id")
    is_branch_merge = _is_branch_merge_session(session)
    context = db_git.session_context(session)
    from flowgate.delivery.gate.merge.finalize import recovery
    if recovery.supported(session) and recovery.automatic_blocked(context):
        return None
    if context.get("review_state") != REVIEW_STATE_RECONCILING:
        return None
    if context.get("reconciliation_kind") not in RECONCILE_AUTO_RETRY_KINDS:
        return None
    if trigger != "server_startup" and not _iso_is_due(context.get("reconcile_next_at")):
        return None
    project_id = _session_project(session)
    # the session claim is taken after the unlocked pre-check and before
    # the lock (re-entered when a sweep/startup pass of this thread already holds it). A
    # busy claim is answered like a busy lock: None, nothing written. The outermost
    # release records the outcome; a dead process is freed by lease expiry / owner DEAD.
    from flowgate.delivery.gate.merge import session_claim as _session_claim
    claim = _session_claim.acquire(merge_id, _session_claim.PURPOSE_RECONCILE)
    if claim is None:
        return None

    def _locked() -> Optional[dict]:
        nonlocal session
        # unit 8b: the session target's G/W/B plus R (it asks the remote and may push or
        # move the target) instead of the project mutex.
        from flowgate.delivery.gate.publish import branch_merge as _bmp
        try:
            lock_ctx, lock_held = _bmp.session_lock(session, project_id, holder_kind="review_action",
                                               publish=True)
        except GitServiceError:
            return None
        try:
            session = db_git.get_session(merge_id)
            if session is None or session.get("status") != "open":
                return None   # closed meanwhile (completed / aborted elsewhere): nothing to do
            context = db_git.session_context(session)
            if recovery.supported(session) and recovery.automatic_blocked(context):
                return None
            if context.get("review_state") != REVIEW_STATE_RECONCILING:
                return {"ok": True, "result": {"status": context.get("review_state")}}
            # the auto-retry check above ran without the lock. Another caller
            # may have parked the session (e.g. reconciling/preserve_failed) while this one
            # waited, so the kind is re-checked on the fresh row BEFORE any context write,
            # preservation call, remote query or reset — a kind outside the auto-retry set
            # is left exactly as stored.
            kind = context.get("reconciliation_kind")
            if kind not in RECONCILE_AUTO_RETRY_KINDS:
                return {"ok": True, "result": {
                    "status": REVIEW_STATE_RECONCILING, "review_state": REVIEW_STATE_RECONCILING,
                    "reconciliation_kind": kind,
                }}
            # one more cycle of this round (counted even on server_startup,
            # which skips the due check) with an exponential back-off; the cumulative
            # reconcile_attempt_count keeps counting for the earlier implementation. A round whose budget is already
            # spent is not counted again — it is parked below without any remote contact.
            # (review rej_01M6ZWFPF1E6JE2M): the claim was taken before the lock and
            # may have been lost while this call waited for it (lease expired, another
            # instance took over). It is fenced HERE, before the first change under the lock
            # (cycle counters, preservation gate, remote contact). Every later session write
            # and audited Git command is fenced again (session_claim.require).
            if not _reconcile_claim_ok(merge_id, "reconcile_lock"):
                return _reconcile_claim_lost("reconcile_lock")
            if kind == "post_push_cleanup" and not context.get("git_terminal"):
                if is_branch_merge:
                    from flowgate.delivery.gate.merge.branches import merge as branch_merge
                    return branch_merge.complete_reviewed(merge_id, context, pushed=True)
                return _complete_merge_review(group_id, merge_id, project_id, context, pushed=True)
            if context.get("git_terminal"):
                recovery.retry_locked(session, context, "automatic_cleanup")
                return {"ok": True, "result": recovery.replay_result(db_git.get_session(merge_id))}
            cycles_before = int(context.get("reconcile_cycle_count") or 0)
            if cycles_before < RECONCILE_MAX_CYCLES:
                context["reconcile_cycle_count"] = cycles_before + 1
                context["reconcile_next_at"] = _seconds_from_now_iso(
                    _reconcile_backoff_seconds(cycles_before + 1))
            context["reconcile_attempt_count"] = int(context.get("reconcile_attempt_count") or 0) + 1
            db_git.set_session_context(merge_id, context)
            cfg = db_git.get_config(project_id) or {}
            # the remote ref asked about is the attempt's pinned target.
            target = merge_target.resolve_session_target(session)
            base_root = target.root
            base_branch = target.target_branch
            if base_root is None:
                return {"ok": True, "result": {"status": "retry_scheduled"}}
            # preservation gate (re-entry recovery included) BEFORE the remote
            # is asked. A session from before the earlier implementation gets its ref here if the commit passes the
            # object/parent checks; any failure parks it with no remote query and no reset.
            preserve_failed = _preserve_gate(
                merge_id, context, base_root, stage=preserve.STAGE_RECONCILE_GATE,
                project_id=project_id, group_id=group_id,
            )
            if preserve_failed is not None:
                return preserve_failed
            run = _ReconcileRun(
                group_id=group_id, merge_id=merge_id, project_id=project_id, context=context,
                root=base_root, branch=base_branch, cfg=cfg, is_branch=is_branch_merge,
                cycles_before=cycles_before,
            )
            return _reconcile_cycle(run)
        finally:
            _bmp.session_unlock(lock_ctx, lock_held)

    result = None
    try:
        try:
            result = _locked()
        except _session_claim.ClaimLost as lost:
            if lost.merge_id != int(merge_id):
                raise
            # A fenced write found the claim gone (e.g. after a slow push): nothing of this
            # processor was written from that point on; the other instance's result stands.
            _log.warning("reconcile of merge %s stopped: session claim lost before %s",
                         merge_id, lost.step)
            result = _reconcile_claim_lost(lost.step)
        return result
    finally:
        status = ((result or {}).get("result") or {}).get("status") if isinstance(result, dict) else None
        _session_claim.note(merge_id, f"reconcile:{status or 'none'}")
        _session_claim.release(claim)
        from flowgate.delivery.gate.decisions.recovery import resume_after_merge
        resume_after_merge(merge_id)


def _reconcile_cycle(run: _ReconcileRun) -> dict:
    from dataclasses import replace as _replace
    context = run.context
    merge_commit = context.get("merge_commit")
    changed = False
    if not context.get("publish_commit"):
        context["publish_commit"] = merge_commit
        changed = True
    if not context.get("publish_lease"):
        context["publish_lease"] = context.get("expected_remote_head")
        changed = True
    if changed:
        db_git.set_session_context(run.merge_id, context)
    inputs = reconcile_plan.Inputs(
        cycle_count=run.cycles_before, merge_commit=merge_commit,
        publish_commit=context.get("publish_commit"), publish_lease=context.get("publish_lease"),
        integrations=max(0, len(preserve.round_integrations(run.merge_id, context))
                         - int(context.get("reconcile_integration_budget_start") or 0)), 
        max_cycles=RECONCILE_MAX_CYCLES, max_integrations=RECONCILE_MAX_INTEGRATIONS,
    )
    restored = False
    while True:
        decision = reconcile_plan.decide(inputs)
        action = decision.action
        if action == reconcile_plan.NEED_LOCAL:
            verdict, run.local = _reconcile_local_state(run.root, inputs.publish_commit)
            inputs = _replace(inputs, local=verdict)
        elif action == reconcile_plan.RESTORE_LOCAL:
            verdict = reconcile_plan.LOCAL_MISMATCH
            if not restored:
                restored = True
                if not _reconcile_claim_ok(run.merge_id, "reconcile_restore_local"):
                    return _reconcile_claim_lost("reconcile_restore_local")
                ff = _run_session_git(
                    run.merge_id, context, "merge", "reconcile_restore_local",
                    ["merge", "--ff-only", inputs.publish_commit],
                    cwd=run.root, timeout=GIT_LOCAL_TIMEOUT_SEC,
                )
                verdict, run.local = _reconcile_local_state(run.root, inputs.publish_commit)
                if ff.returncode != 0:
                    verdict = reconcile_plan.LOCAL_MISMATCH
                    run.local["returncode"] = ff.returncode
                if verdict != reconcile_plan.LOCAL_OK:
                    verdict = reconcile_plan.LOCAL_MISMATCH
            inputs = _replace(inputs, local=verdict)
        elif action == reconcile_plan.LOCAL_STATE_MISMATCH:
            return _enter_local_mismatch(run, "local_state", run.local)
        elif action == reconcile_plan.NEED_PROBE:
            run.probe = _reconcile_probe(run)
            inputs = _replace(inputs, probe=reconcile_plan.Probe(run.probe.get("sha"), run.probe.get("cause")))
        elif action == reconcile_plan.NEED_FETCH:
            run.fetched = _reconcile_fetch(run)
            inputs = _replace(inputs, fetch=reconcile_plan.Probe(run.fetched.get("sha"), run.fetched.get("cause")))
        elif action == reconcile_plan.NEED_MERGE_ANCESTRY:
            inputs = _replace(inputs, merge_in_remote=_reconcile_ancestry(
                run.root, merge_commit, inputs.fetch.sha))
        elif action == reconcile_plan.NEED_LEASE_ANCESTRY:
            inputs = _replace(inputs, lease_in_remote=_reconcile_ancestry(
                run.root, inputs.publish_lease, inputs.fetch.sha))
        elif action == reconcile_plan.EXHAUSTED:
            return _enter_retry_exhausted(run, decision.reason)
        elif action == reconcile_plan.AUTH:
            source = run.fetched if decision.stage == "fetch" else run.probe
            source = source or {}
            return _enter_auth_required(run, decision.stage, decision.cause,
                                        source.get("returncode"), source.get("detail"))
        elif action == reconcile_plan.TRANSIENT:
            return _reconcile_transient(run, inputs, decision.reason)
        elif action == reconcile_plan.COMPLETE:
            tip = inputs.fetch.sha if inputs.fetch is not None and inputs.fetch.sha else inputs.probe.sha
            return _reconcile_complete(run, tip)
        elif action == reconcile_plan.REPUSH:
            return _reconcile_repush(run, inputs)
        elif action == reconcile_plan.INTEGRATE:
            return _reconcile_integrate(run, inputs, inputs.fetch.sha)
        elif action == reconcile_plan.REWRITTEN:
            return _reconcile_rewritten(run, inputs.probe.sha)
        else:  # pragma: no cover - the table has no other action
            raise RuntimeError(f"unknown reconcile action {action!r}")


def reconcile_due_merge_review_sessions(
    trigger: str, sessions: Optional[list[dict]] = None
) -> None:
    """Scan open general-merge sessions for a due reconciliation.

    A caller may pass an already-read open-session list; without one this reads
    its own list (the periodic sweep-daemon path).
    """
    for session in (sessions if sessions is not None else db_git.list_open_sessions()):
        if db_git.session_kind(session) not in _MERGE_REVIEW_KINDS:
            continue
        context = db_git.session_context(session)
        if context.get("review_state") != REVIEW_STATE_RECONCILING:
            continue
        try:
            reconcile_push_session(int(session["merge_id"]), trigger=trigger)
        except Exception:
            _log.warning(
                "merge review reconciliation failed for merge_id=%s", session.get("merge_id"),
                exc_info=True,
            )
