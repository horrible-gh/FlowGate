"""Completion of a merge review, the preserve gate and the push-or-reconcile step (moved from ``review``)."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GIT_NET_TIMEOUT_SEC, GitServiceError, PUSH_RECONCILE_RETRY_INTERVAL_SEC, RECONCILE_KIND_PRESERVE_FAILED,
    REVIEW_STATE_COMPLETED, REVIEW_STATE_RECONCILING, SESSION_ACTION_DEFAULT, _cleanup_group_slot, _emit,
    _load_secret_for, _log, _scrub, approval_intent, current_instance_id, db_git,
    ensure_origin_matches_config, git_failure_cause, merge_target, now_iso, preserve, reconcile_plan,
)
from flowgate.delivery.gate.merge.review_common import (
    _emit_pending_changed, _set_status,
)
from flowgate.delivery.gate.merge.review_reconcile_state import (
    _ReconcileRun, _enter_auth_required, _reconcile_detail, _seconds_from_now_iso,
)
from flowgate.delivery.gate.merge.review_session_git import (
    _run_session_git, _session_claim_require,
)


def _complete_merge_review(
    group_id: str, merge_id: int, project_id: str, context: dict, *, pushed: bool,
) -> dict:
    # a final approval that a conflict parked
    # on this session is finished HERE — after the merge is really terminal, still
    # inside the project Git lock approve_merge_review holds, and BEFORE the
    # completion event goes out. Emitting first would let the refresh that event
    # triggers see "merged, but the document is still pending_review" and redraw the
    # finalize button this whole design exists to remove.
    from flowgate.delivery.gate.merge.finalize import recovery
    # Persist Git truth before any cleanup/approval transaction. A retry of the
    # remaining approval must never contact Git again.
    context["git_terminal"] = True
    context["pushed"] = pushed
    context["git_cleanup_done"] = False
    intent = approval_intent.intent_of_context(context)
    context["review_state"] = REVIEW_STATE_COMPLETED
    context["apply_phase"] = "completed"
    db_git.set_session_context(merge_id, context)
    merge_commit = context.get("merge_commit") or ""
    merge_commit_short = merge_commit[:7] or None
    if merge_target.is_manual_record(context.get(merge_target.TARGET_RECORD_KEY)):
        # : a reviewed manual merge ends like a clean one — ledger
        # ``none``, the Group slot kept, no approval to finish (it never carries one).
        _finish_reviewed_attempt(group_id, merge_id, project_id, merge_commit_short, pushed)
        db_git.consume_resolution_checkpoint(merge_id)
        fresh = db_git.session_context(db_git.get_session(merge_id))
        fresh["git_cleanup_done"] = True
        db_git.set_session_context(merge_id, fresh)
        return {"ok": True, "result": {
            "status": "merged", "review_state": REVIEW_STATE_COMPLETED,
            "merge_commit": merge_commit_short, "pushed": pushed,
            "group_status": "none", "worktree_kept": True,
        }}
    # ledger → the completed attempt, attempt row closed, only its
    # own workspace released. emit=False: the status row is written now (Git really
    # is terminal), but the git_pending_changed broadcast waits until the approval
    # decision below is known — otherwise a subscriber's refresh could land between
    # this write and commit_deferred_approval and see "merged" next to an AC still
    # pending_review. The group slot waits for that decision too (INV-4 below).
    _finish_reviewed_attempt(
        group_id, merge_id, project_id, merge_commit_short, pushed,
        emit=False, cleanup_slot=False,
    )
    fresh = db_git.session_context(db_git.get_session(merge_id))
    fresh["git_cleanup_done"] = True
    db_git.set_session_context(merge_id, fresh)
    db_git.consume_resolution_checkpoint(merge_id)
    approval = (
        approval_intent.commit_deferred_approval(group_id, merge_id, intent)
        if intent is not None else None
    )
    context = recovery.save_approval(merge_id, approval)
    approval = recovery.approval_view(context) if intent is not None else None
    # INV-4: the merge is never undone. When the approval transaction fails the slot
    # stays registered too, because the §3.9 re-approval runs against exactly this
    # state — Git already terminal, approval still owed.
    if approval is None or approval.get("approved"):
        _cleanup_group_slot(project_id, group_id)
    _emit_pending_changed(project_id, group_id, "merged")
    event = {
        "project": project_id, "group_id": group_id,
        "action": context.get("finalize_action") or SESSION_ACTION_DEFAULT,
        "status": "merged", "merge_commit": merge_commit_short, "pushed": pushed,
    }
    if approval is not None:
        # the Git completion is announced either way (it really
        # happened), but "Git finished" and "the approval finished" are two facts
        # and the payload says which of them is true.
        event["approval"] = approval
    _emit("git_finalize_done", project_id, group_id, event)
    # "merged" (not "completed") on the top-level `status` — the pre-existing
    # external contract every caller of resolve_conflicts/resolve-token already
    # matches on (git_routes.py's token-consume check, the resolver dialog, the
    # worker's HTTP tool reader). `review_state` is where the NEW completed/
    # reconciling/re_review vocabulary lives; `status` keeps meaning what it
    # always meant to keep this a non-breaking extension (the earlier implementation completion
    # criteria: existing TR/group-update flows unaffected).
    result = recovery.replay_result(db_git.get_session(merge_id), status="merged")
    return {"ok": True, "result": result}


def _finish_reviewed_attempt(
    group_id: str, merge_id: int, project_id: str, merge_commit_short: Optional[str],
    pushed: bool, *, emit: bool = True, cleanup_slot: bool = True,
) -> None:
    """Close a reviewed finalize attempt as completed: the row
    stays, the group ledger points at it, and only its own workspace is released.

    ``emit``/``cleanup_slot`` let the deferred final approval
    broadcast and tear the slot down itself once its decision is known.

    : a manual merge attempt (``origin=manual_merge``) keeps the Group
    slot and leaves the ledger at ``none`` instead."""
    target = merge_target.resolve_merge_id_target(merge_id)
    session = db_git.get_session(merge_id)
    if target is not None and merge_target.is_manual_session(session):
        full = (db_git.session_context(session).get("merge_commit") or "") or None
        merge_target.finish_manual_attempt(
            target, merge_commit=merge_commit_short, merge_commit_sha=full, pushed=pushed,
        )
        return
    # Ledger first: a crash before the close leaves an open row in review_state
    # `completed`, which startup/sweep finish (merge_target.finish_completed_review).
    _set_status(group_id, "merged", merge_id=merge_id, merge_commit=merge_commit_short, emit=emit)
    if session.get("status") != "done":
        merge_target.close_attempt(
            merge_id, merge_target.ATTEMPT_COMPLETED,
            result={"merge_commit": merge_commit_short, "pushed": pushed},
        )
    if cleanup_slot:
        _cleanup_group_slot(project_id, group_id)
    if target is not None and target.managed_workspace and not target.is_project_base and target.target_kind != "worktree":
        owner = merge_target.workspace_ownership(target)
        if owner != merge_target.OWN_ABSENT:
            _session_claim_require(merge_id, "complete_workspace_release")
            if owner != merge_target.OWN_OWNED or not merge_target.release_workspace(target):
                raise GitServiceError(500, "post_push_cleanup", "workspace cleanup is incomplete")
            _session_claim_require(merge_id, "after_complete_workspace_release")


def _enter_reconciling(
    merge_id: int, context: dict, kind: str, push: subprocess.CompletedProcess, *,
    schedule_retry: bool, expected_remote_head: Optional[str], secret: Optional[str] = None,
) -> dict:
    context["review_state"] = REVIEW_STATE_RECONCILING
    context["reconciliation_kind"] = kind
    if kind == "push_remote_unknown":
        stderr = _scrub(push.stderr, secret)
        lines = [line.strip() for line in stderr.splitlines() if line.strip()]
        context["last_error"] = {
            "code": "push_remote_unknown", "returncode": push.returncode,
            "cause": getattr(push, "cause", None) or git_failure_cause(push),
            "detail": (lines[-1] if lines else "git command failed")[:300],
            "local_sha": context.get("merge_commit"),
            "expected_remote_head": expected_remote_head or None,
            "at": now_iso(), "instance_id": current_instance_id(),
        }
    from flowgate.delivery.gate.merge.finalize import recovery
    recovery.remember_push(context)
    context["reconcile_attempt_count"] = int(context.get("reconcile_attempt_count") or 0)
    context["reconcile_next_at"] = _seconds_from_now_iso(PUSH_RECONCILE_RETRY_INTERVAL_SEC) if schedule_retry else None
    db_git.set_session_context(merge_id, context)
    return {"ok": True, "result": {
        "status": "reconciling", "review_state": REVIEW_STATE_RECONCILING,
        "reconciliation_kind": kind,
    }}


_PRESERVE_VALIDATION_REASONS = (
    preserve.REASON_MERGE_COMMIT_MISSING, preserve.REASON_COMMIT_MISSING,
    preserve.REASON_PARENT_MISMATCH, preserve.REASON_REMOTE_NOT_ANCESTOR,
)


def _enter_preserve_failed(merge_id: int, context: dict, result: dict, stage: str) -> dict:
    """park the session without touching Git any further.

    ``merge_commit``, ``approval_attempt_id``, ``apply_phase``, the approval intent and
    the local branch/HEAD stay exactly as they are; ``reconciling`` keeps the
    startup/sweep orphan and TTL protection, and the kind is outside
    ``RECONCILE_AUTO_RETRY_KINDS`` so no worker pushes, syncs or resets it."""
    context["last_error"] = preserve.failure_error(
        context, result, stage, now=now_iso(), instance_id=current_instance_id(),
    )
    context["review_state"] = REVIEW_STATE_RECONCILING
    context["reconciliation_kind"] = RECONCILE_KIND_PRESERVE_FAILED
    context["reconcile_next_at"] = None
    db_git.set_session_context(merge_id, context)
    return {"ok": True, "result": {
        "status": "reconciling", "review_state": REVIEW_STATE_RECONCILING,
        "reconciliation_kind": RECONCILE_KIND_PRESERVE_FAILED, "error": "preserve_failed",
    }}


def _preserve_gate(
    merge_id: int, context: dict, root: Path, *, stage: Optional[str] = None,
    project_id: Optional[str] = None, group_id: Optional[str] = None,
) -> Optional[dict]:
    """pin the approved resolution commit before any remote
    contact. None: preserved (``created``/``same``) and recorded in the session
    context, persisted BEFORE the caller goes on to push/query. Otherwise the
    ``preserve_failed`` response the caller returns as is.

    ``stage`` defaults to ``verify`` for a commit that fails its object/parent/remote
    checks and ``create`` for a ref read/write/verify failure; the reconcile entry
    passes ``reconcile_gate``."""
    result = preserve.ensure_preserved(
        root, merge_id, context, project_id=project_id, group_id=group_id,
    )
    if not result.get("ok"):
        if stage is None:
            stage = (preserve.STAGE_VERIFY if result.get("reason") in _PRESERVE_VALIDATION_REASONS
                     else preserve.STAGE_CREATE)
        return _enter_preserve_failed(merge_id, context, result, stage)
    keys = (preserve.KEY_REF, preserve.KEY_SHA, preserve.KEY_PARENTS, preserve.KEY_AT,
            preserve.KEY_ROUND, preserve.KEY_RETAIN)
    before = {key: context.get(key) for key in keys if key in context}
    try:
        preserve.record_preserved(context, result, now=now_iso())
        db_git.set_session_context(merge_id, context)
    except Exception:
        # §3.3: never push without the recorded preservation. The ref (if this call
        # wrote it) is recovered as `same` by the next entry.
        _log.warning("preserve record failed for merge_id=%s", merge_id, exc_info=True)
        for key in keys:
            context.pop(key, None)
        context.update(before)
        failed = {**result, "ok": False, "result": None, "reason": preserve.REASON_EXCEPTION}
        return _enter_preserve_failed(merge_id, context, failed, stage or preserve.STAGE_CREATE)
    return None


def _preserve_reset_gate(merge_id: int, context: dict, root: Path) -> Optional[dict]:
    """read-only re-verification right before an existing
    ``reset --hard ORIG_HEAD``. None: the reset may run; otherwise preserve_failed
    (``stage=reset_gate``) and the reset/refreeze must not run."""
    result = preserve.verify_preserved(root, context)
    if result.get("ok"):
        return None
    return _enter_preserve_failed(merge_id, context, result, preserve.STAGE_RESET_GATE)


def _conditionally_push_or_reconcile(
    group_id: str, merge_id: int, session: dict, project_id: str,
    base_root: Path, cfg: dict, base_branch: str, context: dict,
) -> dict:
    """conditional push — CAS on ``expected_remote_head`` via
    ``--force-with-lease`` (safe for a fast-forward update, not a history rewrite),
    with an explicit unknown-result branch instead of folding it into failure."""
    session_action = session.get("finalize_action") or SESSION_ACTION_DEFAULT
    if session_action == "merge_only":
        return _complete_merge_review(group_id, merge_id, project_id, context, pushed=False)
    # pin the approved resolution commit under refs/flowgate/preserve/
    # BEFORE the origin sync, the secret load and the push. A failure parks the session
    # at reconciling/preserve_failed with nothing pushed, synced or reset.
    preserve_failed = _preserve_gate(
        merge_id, context, base_root, project_id=project_id, group_id=group_id,
    )
    if preserve_failed is not None:
        return preserve_failed
    expected = context.get("expected_remote_head") or ""
    lease = f"{base_branch}:{expected}" if expected else base_branch
    # the review may have sat waiting for
    # approval long enough for the operator to repoint repo_url at a different
    # remote — this push must land on the CURRENTLY configured origin, not
    # whatever `origin` happened to point at when the base checkout was
    # provisioned. Raises (never pushes) if the sync itself fails.
    ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
    secret = _load_secret_for(cfg) or ""
    push = _run_session_git(
        merge_id, context, "push", "reviewed_publish",
        ["push", f"--force-with-lease={lease}", "origin", base_branch],
        cwd=base_root, timeout=GIT_NET_TIMEOUT_SEC,
        username=cfg.get("username"), secret=secret,
    )
    if push.returncode == 0:
        return _complete_merge_review(group_id, merge_id, project_id, context, pushed=True)
    # All initial failures use the same non-destructive observation machine. A lease
    # rejection alone is never evidence of a new conflict and never resets HEAD.
    result = _enter_reconciling(
        merge_id, context, "push_remote_unknown", push, schedule_retry=True,
        expected_remote_head=expected, secret=secret,
    )
    cause = getattr(push, "cause", None) or git_failure_cause(push)
    verdict = reconcile_plan.classify_push(push.returncode, cause, push.stderr)
    if verdict in (reconcile_plan.PUSH_AUTH, reconcile_plan.PUSH_PERMISSION):
        run = _ReconcileRun(merge_id=merge_id, context=context)
        return _enter_auth_required(run, "initial_push", verdict, push.returncode,
                                    _reconcile_detail(push.stderr, secret))
    return result


def get_merge_recovery(group_id: str, merge_id: int) -> dict:
    from flowgate.delivery.gate.merge.finalize import recovery
    return recovery.get(group_id, merge_id)


def mutate_merge_recovery(group_id: str, merge_id: int, action: str, **kwargs) -> dict:
    from flowgate.delivery.gate.merge.finalize import recovery
    return recovery.mutate(group_id, merge_id, action, **kwargs)
