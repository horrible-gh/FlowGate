"""Approval and rejection of a merge review (moved from ``review``)."""
from __future__ import annotations

import uuid
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.delivery.gate.merge.review import (
    GIT_LOCAL_TIMEOUT_SEC, GitServiceError, MAX_CHAT_TURNS, PUSH_RECONCILE_RETRY_INTERVAL_SEC,
    RECONCILE_KIND_LOCAL_STATE_MISMATCH, REVIEW_PENDING_STATES, REVIEW_STATE_APPLYING, REVIEW_STATE_COMPLETED,
    REVIEW_STATE_RECONCILING, _GIT_IDENT, _MERGE_REVIEW_KINDS, _author_env_from_cfg, _is_branch_merge_session,
    _last_line, _merge_commit_subject, _merge_in_progress, _rev_parse, _unmerged_paths, _unmerged_paths_exact,
    apply_eol_separation, db_git, get_store, merge_target, now_iso, worktree_branch_name,
)
from flowgate.delivery.gate.merge.review_candidate import (
    _live_candidate_matches_snapshot, _refreeze_for_re_review,
)
from flowgate.delivery.gate.merge.review_common import (
    _module_of, _owner_kw, _session_project,
)
from flowgate.delivery.gate.merge.review_complete import (
    _conditionally_push_or_reconcile, _preserve_gate,
)
from flowgate.delivery.gate.merge.review_reconcile_state import (
    _enter_user_intervention, _seconds_from_now_iso,
)
from flowgate.delivery.gate.merge.review_session import (
    _merge_review_session, _review_session_of_owner,
)
from flowgate.delivery.gate.merge.review_session_git import (
    _abort_merge, _run_session_git,
)
from flowgate.delivery.gate.merge.review_validate import (
    _validate_review_changed_paths,
)

_file = tables.git_merge_session_file.c


def approve_merge_review(
    group_id: Optional[str], merge_id: int, *, attempt_id: str, review_fingerprint: str,
    authority: str, project_id: Optional[str] = None,
) -> dict:
    """· / the earlier implementation ``approve_snapshot``.

    ``authority`` is ``"human"`` (the person pressing [승인]) or ``"automatic"``
    (the internal call `submit_resolution` makes for its own auto_authority
    session, immediately after freezing and BEFORE ever returning a review screen
    to the client — an automatic approval never reaches this function through the
    public HTTP route).

    an ordinary branch merge (``project_id``, no group) is approved here
    too. It is never ``automatic``; before anything moves it re-checks that the target
    and source refs are where the merge started (stale target/source → 409, nothing
    changed), and it publishes through ``branch_merge.publish_reviewed`` with the push
    choice frozen when the attempt started."""
    session = _review_session_of_owner(group_id, merge_id, project_id)
    if db_git.session_kind(session) not in _MERGE_REVIEW_KINDS:
        raise GitServiceError(409, "review_not_ready", "not a general merge review session")
    is_branch_merge = _is_branch_merge_session(session)
    if is_branch_merge and authority != "human":
        raise GitServiceError(403, "human_authority_required", "a branch merge is approved by a person")
    project_id = _session_project(session)
    # unit 8b: the session target's G/W/B plus R (it commits and pushes) instead of
    # the project mutex.
    from flowgate.delivery.gate.publish import branch_merge as _bmp
    from flowgate.delivery.gate.merge import session_claim as _session_claim
    lock_ctx, lock_held = _bmp.session_lock(session, project_id, holder_kind="review_action", publish=True)
    try:
        session = db_git.get_session(merge_id)
        context = db_git.session_context(session)
        if authority == "automatic" and not context.get("auto_authority"):
            raise GitServiceError(403, "human_authority_required", "auto_authority was not recorded for this session")
        if authority == "automatic" and context.get("conflict_supersedes"):
            # a supersede declaration always needs a person's approval.
            raise GitServiceError(
                403, "human_authority_required",
                "a supersede declaration was recorded; a person must approve this merge",
            )
        from flowgate.delivery.gate.merge.finalize import recovery
        # Owner is re-validated after lock acquisition, including a concurrent abort.
        session = _review_session_of_owner(group_id, merge_id, project_id if is_branch_merge else None)
        context = db_git.session_context(session)
        if recovery.supported(session):
            replay = recovery.attempt_replay(session, attempt_id, review_fingerprint)
            if replay is not None:
                return replay
        elif context.get("approval_attempt_id") == attempt_id and context.get("merge_commit"):
            state = context.get("review_state")
            if state == REVIEW_STATE_COMPLETED:
                return {"ok": True, "result": {
                    "status": "already_applied", "review_state": state,
                    "merge_commit": (context.get("merge_commit") or "")[:7],
                }}
            return {"ok": True, "result": {
                "status": state or "reconciling", "review_state": state,
                "reconciliation_kind": context.get("reconciliation_kind"),
            }}
        if context.get("review_state") not in REVIEW_PENDING_STATES:
            raise GitServiceError(409, "review_not_ready", f"session is in state {context.get('review_state')!r}")
        if review_fingerprint != context.get("review_fingerprint"):
            raise GitServiceError(
                409, "stale_review", "the reviewed target has changed since this fingerprint was shown",
            )
        cfg = db_git.get_config(project_id) or {}
        # approve/commit/push run in the attempt's pinned target
        # root on its pinned branch — never a fresh read of project.base_branch.
        target = merge_target.resolve_session_target(session)
        base_root = target.root
        if base_root is None:
            raise GitServiceError(409, "invalid_state", "base checkout is not provisioned")
        base_branch = target.target_branch
        if is_branch_merge:
            from flowgate.delivery.gate.merge.branches import merge as _branch_merge
            _branch_merge.approval_precheck(session, context, target)

        pre_apply_review_state = context["review_state"]
        if recovery.supported(session):
            recovery.bind_attempt(session, context, attempt_id, review_fingerprint)
        context["review_state"] = REVIEW_STATE_APPLYING
        db_git.set_session_context(merge_id, context)

        if not _live_candidate_matches_snapshot(base_root, context):
            return _refreeze_for_re_review(group_id, merge_id, base_root, base_branch, context, "identity_mismatch")

        try:
            # the candidate is a MERGE, not a write plan — see
            # `_validate_review_changed_paths`' docstring for why an extension we
            # have no validator for must not veto a merge here.
            errors = _validate_review_changed_paths(
                base_root, context, unregistered_extension="skip",
            )
            if errors:
                recovery.archive_attempt(context, "pre_commit_validation_failed")
                context["approval_attempt_id"] = None
                context["review_state"] = pre_apply_review_state
                # an unregistered-extension rejection is a
                # distinct error code from an ordinary parser/compile failure.
                code = (
                    "unsupported_syntax_validation"
                    if any(e.get("validator") == "unsupported" for e in errors)
                    else "syntax_validation_failed"
                )
                context["last_error"] = {"code": code, "files": errors}
                db_git.set_session_context(merge_id, context)
                return {"ok": True, "result": {
                    "status": "pre_commit_validation_failed", "review_state": pre_apply_review_state,
                    "errors": errors,
                }}

            context["approval_attempt_id"] = attempt_id
            context["apply_phase"] = "committing"
            db_git.set_session_context(merge_id, context)

            if is_branch_merge:
                subject = _branch_merge.commit_subject(context, base_branch)
            else:
                state = db_git.get_state(group_id) or {}
                branch = (state.get("branch")
                          or worktree_branch_name(project_id, _module_of(group_id), group_id))
                subject = _merge_commit_subject(branch, base_branch)
            commit_proc = _run_session_git(
                merge_id, context, "commit", "approve_merge_review",
                [*_GIT_IDENT, "commit", "-m", subject],
                cwd=base_root, author_env=_author_env_from_cfg(cfg),
            )
            if commit_proc.returncode != 0:
                # A failed command can still have committed (response/DB loss). Only
                # an unchanged live merge proves that a new attempt is safe.
                if not _live_candidate_matches_snapshot(base_root, context):
                    context["apply_phase"] = "commit_unknown"
                    context["last_error"] = {"code": "commit_outcome_unknown"}
                    db_git.set_session_context(merge_id, context)
                    return {"ok": True, "result": recovery.replay_result(db_git.get_session(merge_id))}
                recovery.archive_attempt(context, "commit_creation_failed")
                context["approval_attempt_id"] = None
                context["apply_phase"] = None
                context["review_state"] = pre_apply_review_state
                context["last_error"] = {"code": "commit_creation_failed", "detail": _last_line(commit_proc.stderr)}
                db_git.set_session_context(merge_id, context)
                return {"ok": True, "result": {
                    "status": "commit_creation_failed", "review_state": pre_apply_review_state,
                }}
            commit_sha = _rev_parse(base_root, "HEAD")
            commit_tree = _rev_parse(base_root, "HEAD^{tree}")
            if commit_tree != context.get("snapshot_tree"):
                context["merge_commit"] = commit_sha
                context["apply_phase"] = "committed_local"
                failed = _preserve_gate(merge_id, context, base_root, project_id=project_id, group_id=group_id)
                if failed is not None:
                    return failed
                return _enter_user_intervention(merge_id, context, RECONCILE_KIND_LOCAL_STATE_MISMATCH,
                                               {"code": "commit_tree_mismatch"})
            context["merge_commit"] = commit_sha
            context["apply_phase"] = "committed_local"
            db_git.set_session_context(merge_id, context)
        except _session_claim.ClaimLost:
            raise
        except Exception:
            # Git and the context write are not atomic. Keep the attempt and frozen
            # tree/parents even when the commit's audit or SHA write failed. Recovery
            # proves HEAD before deciding whether any commit may be made again.
            fresh = db_git.session_context(db_git.get_session(merge_id))
            fresh["apply_phase"] = "commit_unknown"
            fresh["last_error"] = {"code": "commit_outcome_unknown"}
            db_git.set_session_context(merge_id, fresh)
            return {"ok": True, "result": recovery.replay_result(db_git.get_session(merge_id))}
        try:
            if is_branch_merge:
                return _branch_merge.publish_reviewed(
                    merge_id, session, project_id, base_root, cfg, base_branch, context,
                )
            return _conditionally_push_or_reconcile(
                group_id, merge_id, session, project_id, base_root, cfg, base_branch, context,
            )
        except _session_claim.ClaimLost:
            raise
        except Exception:
            # Reload: the completion transaction may already have consumed the intent.
            fresh = db_git.session_context(db_git.get_session(merge_id))
            if fresh.get("git_terminal"):
                fresh["last_error"] = {"code": "post_push_cleanup"}
            else:
                fresh["review_state"] = REVIEW_STATE_RECONCILING
                fresh["reconciliation_kind"] = "push_remote_unknown"
                fresh.setdefault("reconcile_attempt_count", 0)
                fresh.setdefault("reconcile_cycle_count", 0)
                fresh["reconcile_next_at"] = _seconds_from_now_iso(PUSH_RECONCILE_RETRY_INTERVAL_SEC)
                fresh["last_error"] = {"code": "push_exception", "detail": "unexpected_error"}
            db_git.set_session_context(merge_id, fresh)
            return {"ok": True, "result": recovery.replay_result(db_git.get_session(merge_id))}
    finally:
        _bmp.session_unlock(lock_ctx, lock_held)
        from flowgate.delivery.gate.decisions.recovery import resume_after_merge
        resume_after_merge(merge_id)


def reject_merge_review(
    group_id: Optional[str], merge_id: int, *, reason: str, provider_id: Optional[str],
    provider_pinned: bool, start_run: "Callable[[Optional[str]], Optional[str]]",
    project_id: Optional[str] = None,
) -> dict:
    """``reject_and_return_to_resolver``.

    Restores the conflict by re-running the ORIGINAL merge (same base_head,
    same merge_head, captured in ``resolver_baseline`` at session creation) —
    git's merge algorithm is deterministic over the same two inputs, so this
    regenerates byte-identical conflict markers without needing a separate
    file-by-file snapshot of the pre-resolution working tree. ``start_run`` is
    supplied by the caller (the API layer already knows how to build a
    resolve_conflict mention/token; this module must not reach into it) and is
    invoked with the new run's id filled in once known, mirroring every other
    ``issue_builder``/``ai_run_id`` seam in this codebase."""
    session, context, project_id, base_root, base_branch = _merge_review_session(
        group_id, merge_id, **_owner_kw(project_id),
    )
    is_branch_merge = _is_branch_merge_session(session)
    if context.get("review_state") not in REVIEW_PENDING_STATES:
        raise GitServiceError(409, "review_not_ready", f"session is in state {context.get('review_state')!r}")
    baseline = context.get("resolver_baseline") or {}
    base_head = baseline.get("base_head")
    merge_head = baseline.get("merge_head")
    if not base_head or not merge_head:
        raise GitServiceError(409, "restoration_verification_failed", "no resolver baseline recorded for this session")

    # unit 8b: the session target's G/W/B (the conflict is restored in its
    # workspace) instead of the project mutex.
    from flowgate.delivery.gate.publish import branch_merge as _bmp
    lock_ctx, lock_held = _bmp.session_lock(session, project_id, holder_kind="review_action")
    try:
        # (AI review finding): the checks above ran WITHOUT the lock,
        # so an approval (or another rejection) may have moved this session in the
        # meantime. Re-read and re-check here: restoring the conflict from a
        # context read before that transition would both undo it in the checkout
        # and write that transition's bookkeeping back out of a pre-transition copy.
        context = db_git.session_context(db_git.get_session(merge_id))
        if context.get("abort_progress"):
            raise GitServiceError(409, "recovery_aborting", "the preservation abort is incomplete")
        if context.get("review_state") not in REVIEW_PENDING_STATES:
            raise GitServiceError(409, "review_not_ready", f"session is in state {context.get('review_state')!r}")
        baseline = context.get("resolver_baseline") or {}
        base_head = baseline.get("base_head")
        merge_head = baseline.get("merge_head")
        if not base_head or not merge_head:
            raise GitServiceError(409, "restoration_verification_failed", "no resolver baseline recorded for this session")
        if _merge_in_progress(base_root):
            _abort_merge(base_root, merge_id=merge_id, context=context,
                         reason="reject_merge_review_abort", timeout=GIT_LOCAL_TIMEOUT_SEC)
        current_head = _rev_parse(base_root, "HEAD")
        if current_head != base_head:
            context["review_state"] = REVIEW_STATE_RECONCILING
            context["reconciliation_kind"] = "restoration_verification_failed"
            context["last_error"] = {"code": "base_head_moved"}
            db_git.set_session_context(merge_id, context)
            raise GitServiceError(
                409, "restoration_verification_failed",
                "the base checkout has moved since this merge started",
            )
        # Merge by the group's BRANCH NAME, not the raw merge_head sha: git's own
        # conflict-marker label (">>>>>>> <name>") comes from whatever ref name was
        # given to `merge`, and the original conflict was created the same way
        # (finalize()'s `merge ... branch`). Merging the bare sha would still
        # conflict on the same content but relabel every ">>>>>>> branch" marker
        # as ">>>>>>> <sha>" — byte-DIFFERENT from what the AI/human saw before,
        # which is exactly the identity this restore promises. merge_head is kept
        # as the integrity check: if the branch has moved, its tip no longer
        # matches the sha this session was frozen against, and that mismatch (not
        # a silently-different merge) is what must fail restoration.
        if is_branch_merge:
            # an ordinary branch merge was started from its SOURCE branch name.
            branch = (context.get("branch_merge") or {}).get("source_branch") or merge_head
        else:
            state = db_git.get_state(group_id) or {}
            branch = (state.get("branch")
                      or worktree_branch_name(project_id, _module_of(group_id), group_id))
        # a reconcile hand-off re-based the conflict on the remote tip and
        # re-merged the RESOLUTION commit (``merge_ref``), not the group branch. Restoring
        # that conflict means merging the same SHA again and checking MERGE_HEAD against it.
        merge_ref = baseline.get("merge_ref")
        if merge_ref:
            branch = merge_ref
            merge_head = merge_ref
        # review: a CLEAN hand-off (re_review after a failed re-verification) has
        # no conflict to restore — restoring it is the same clean merge of the resolution
        # onto F, i.e. the candidate the session was handed back with.
        clean_restore = bool(merge_ref) and baseline.get("clean") is True
        # _GIT_IDENT for the same reason finalize()'s original merge carries it:
        # `git merge` refuses with "Committer identity unknown" before it does any
        # work when the checkout has no user.name/user.email, and FlowGate never
        # relies on ambient git config. Without it a rejection could only ever end
        # at restoration_verification_failed on a server that has none — the merge
        # never ran, so no marker could come back.
        redo = _run_session_git(
            merge_id, context, "merge", "reject_merge_review",
            [*_GIT_IDENT, "-c", "merge.conflictStyle=zdiff3", "-c", "rerere.enabled=false",
             "-c", "rerere.autoupdate=false", "merge", "--no-commit", "--no-ff", branch],
            cwd=base_root, timeout=GIT_LOCAL_TIMEOUT_SEC,
        )
        # A reconcile hand-off stored its paths in their real form (NUL-separated query);
        # every other session keeps the line form its rows were written with.
        remaining = _unmerged_paths_exact(base_root) if merge_ref else _unmerged_paths(base_root)
        original_paths = {row["path"] for row in db_git.session_files(merge_id)}
        redo_merge_head = _rev_parse(base_root, "MERGE_HEAD")
        if clean_restore:
            restored = redo.returncode == 0 and redo_merge_head == merge_head and not remaining
        else:
            restored = (redo.returncode != 0 and redo_merge_head == merge_head
                        and set(remaining) == original_paths)
        if not restored:
            context["review_state"] = REVIEW_STATE_RECONCILING
            context["reconciliation_kind"] = "restoration_verification_failed"
            context["last_error"] = {"code": "restoration_verification_failed"}
            db_git.set_session_context(merge_id, context)
            raise GitServiceError(
                409, "restoration_verification_failed",
                "could not restore the original conflict markers",
            )
        for key in (
            "snapshot_tree", "snapshot_manifest", "review_fingerprint", "changes",
            "resolver_run_id", "resolver_provider", "approval_attempt_id",
            "merge_commit", "apply_phase", "last_error", "held_test_operations",
            "resolver_kinds",
        ):
            context.pop(key, None)
        db_git.set_session_context(merge_id, context)
        # Reset every file's resolved flag — the redo merge put fresh markers back.
        for row in db_git.session_files(merge_id):
            get_store()._execute(
                sa.update(tables.git_merge_session_file)
                .where(_file.merge_id == merge_id, _file.path == row["path"])
                .values(resolved=0, resolved_at=None)
            )
        context["auto_authority"] = False
        context["review_state"] = None
        conversation = context.get("conversation") or []
        conversation.append({
            "turn_id": str(uuid.uuid4()), "role": "human", "message": reason,
            "provider_id": provider_id, "status": "rejected", "created_at": now_iso(),
        })
        context["conversation"] = conversation[-MAX_CHAT_TURNS:]
        db_git.set_session_context(merge_id, context)
        # the redo merge brought back the same line-ending-only conflicts
        # the session opened with; take them out again exactly as finalize did.
        apply_eol_separation(merge_id, base_root)
    finally:
        _bmp.session_unlock(lock_ctx, lock_held)

    run_id = start_run(reason)
    if is_branch_merge:
        from flowgate.delivery.gate.merge.branches import merge as _branch_merge
        _branch_merge.note_review_rejected(session, run_id)
    return {"ok": True, "result": {
        "status": "returned_to_resolver", "review_state": None,
        "instruction_generation": int(context.get("instruction_generation") or 0),
        "resolver_run_id": run_id,
    }}
