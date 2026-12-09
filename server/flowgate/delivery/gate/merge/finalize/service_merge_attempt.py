"""One pinned finalize merge attempt: fetch, merge, push, and the conflict session it can open.

Split out of ``service.py``. ``service`` re-exports this name lazily (module ``__getattr__``),
so importing it from ``flowgate.delivery.gate.merge.finalize.service`` keeps working without
an import cycle.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

from flowgate.delivery.gate.publish import approval_intent
from flowgate.delivery.gate.merge.commit import _artifact_payload, _merge_commit_subject
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.command import git_failure_details
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.refs import _ahead_of_base, _dirty_files, _rev_parse
from flowgate.delivery.gate.merge.finalize.service import ApprovalFinalizeContext
from flowgate.delivery.gate.merge.finalize.service_approval import _frozen_mismatch
from flowgate.delivery.gate.merge.finalize.service_helpers import (
    _command_error,
    _merge_commit_landed,
    _untracked_merge_blockers,
)

# The logger of ``service.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.service")


def _finalize_merge_attempt(
    group_id: str, project_id: str, cfg: dict, attempt: "merge_target.MergeTargetContext",
    action: str, branch: str, base_root: Path, *, username, secret, author_env,
    excluded_artifacts: list[str], staged_new_file_count: int,
    approval_context: Optional[ApprovalFinalizeContext] = None,
    finish_merged: Callable[..., dict],
    recheck_after_sync: bool = False,
) -> dict:
    """Run one pinned finalize attempt in its target root (lock held by caller).

    ``merge_root`` is the shared base checkout for a base target and the managed
    workspace for any other target; ``target_branch`` is the attempt's pinned
    branch. The base checkout is never switched to another branch."""
    from flowgate.delivery.gate.merge import review as _gs
    target_branch = attempt.target_branch
    if not attempt.is_project_base:
        merge_target.prepare_workspace(attempt)
    merge_root = attempt.root
    if merge_root is None:
        raise GitServiceError(409, "invalid_state", "target checkout is not available")
    if attempt.is_project_base:
        # last line before merging in the shared base checkout — it
        # may have been switched while this attempt waited on its locks.
        merge_target.raise_if_base_checkout_off_branch(project_id, attempt.base_branch)
    if attempt.is_project_base and _gs._dirty(base_root, include_untracked=False):
        # E3 — never auto-stash the server's own checkout. Name the dirty files
        # so the FE can tell the operator exactly what to commit or revert in
        # the header Git panel instead of showing a bare 500.
        # 409, not 500: a user-resolvable precondition, in
        # line with the invalid_state/git_busy family; code+details unchanged.
        raise GitServiceError(
            409, "base_dirty",
            "base checkout has local modifications; operator intervention required",
            details={"files": _dirty_files(base_root, include_untracked=False)},
        )
    # One repository: a fetch from the base checkout refreshes the remote refs
    # the managed workspace reads as well (the base working tree is untouched).
    proc = _gs._run_session_git(
        attempt.merge_id, None, "fetch", "finalize_remote_sync",
        ["fetch", "origin"],
        cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
    )
    if proc.returncode != 0:
        raise _command_error(proc, "fetch")
    if approval_context is not None:
        approval_context.phase("fetched", {"merge_id": attempt.merge_id})
    synced_from = _rev_parse(merge_root, "HEAD") if recheck_after_sync else None
    if _gs._ref_exists(merge_root, f"refs/remotes/origin/{target_branch}"):
        proc = _gs._run_session_git(attempt.merge_id, None, "merge", "finalize_remote_sync",
                                    ["merge", "--ff-only", f"origin/{target_branch}"], cwd=merge_root)
        if proc.returncode != 0:
            failure_details = git_failure_details(proc, "merge")
            if failure_details["cause"] != "unknown":
                raise _command_error(proc, "merge")
            if attempt.is_project_base:
                raise GitServiceError(  # E4
                    500, "base_diverged",
                    "base checkout has local-only commits and cannot fast-forward",
                    details={"stage": "merge", "cause": "conflict_other"},
                    diagnostic=_gs._last_line(proc.stderr),
                )
            raise GitServiceError(
                500, "target_diverged",
                "target branch has local-only commits and cannot fast-forward",
                details={"target_branch": target_branch, "stage": "merge", "cause": "conflict_other"},
                diagnostic=_gs._last_line(proc.stderr),
            )
    if recheck_after_sync:
        #  ③: what origin already had may contain the group's commits;
        # merging now would record the fetched tip as this attempt's merge commit.
        remaining = _ahead_of_base(merge_root, "HEAD", f"refs/heads/{branch}")
        if remaining is None:
            raise GitServiceError(409, "invalid_state", "commits to merge cannot be counted",
                                  details={"reason": "ahead_unmeasurable"})
        if remaining == 0:
            raise GitServiceError(
                409, "nothing_to_merge", "the target already contains this group's commits",
                details={"reason": "target_synced_contains",
                         "target_fast_forwarded": _rev_parse(merge_root, "HEAD") != synced_from},
            )
    # pin the merge inputs BEFORE git merge so a crash between the merge
    # commit / push and the attempt close is reconciled by recovery, not guessed.
    # the same exact inputs of THIS merge let a lost command result
    # be judged against git's own facts instead of the return code (below).
    pre_merge_head = _rev_parse(merge_root, "HEAD")
    branch_tip = _rev_parse(merge_root, f"refs/heads/{branch}")
    merge_source = branch
    if approval_context is not None and approval_context.frozen_sha:
        # unit 6b (L 2.28): the approval merges the frozen SHA, never the branch
        # name; a branch that moved since the freeze is a permanent mismatch.
        if branch_tip != approval_context.frozen_sha:
            raise _frozen_mismatch(branch, branch_tip, approval_context.frozen_sha)
        merge_source = approval_context.frozen_sha
    expected_remote_head = _rev_parse(merge_root, f"refs/remotes/origin/{target_branch}")
    merge_target.record_merge_inputs(
        attempt,
        pre_head=pre_merge_head,
        source_head=branch_tip,
        expected_remote_head=expected_remote_head,
    )
    if approval_context is not None:
        approval_context.phase("merge_inputs_recorded", {
            "merge_id": attempt.merge_id, "pre_head": pre_merge_head, "source_head": branch_tip,
        })
    _gs._set_status(group_id, "merging")
    # the merge commit carries a conventional Merge subject, NOT the
    # work subject — the absorb commit above already holds finalize_subject().
    # Reusing it here stamped two commits of identical title+diff onto origin.
    proc = _gs._run_session_git(
        attempt.merge_id, None, "merge", "finalize_merge",
        [*_gs._GIT_IDENT, "-c", "merge.conflictStyle=zdiff3", "-c", "rerere.enabled=false",
         "-c", "rerere.autoupdate=false", "merge", "--no-ff", "-m",
         _merge_commit_subject(branch, target_branch), merge_source],
        cwd=merge_root, author_env=author_env,
    )
    merge_landed = proc.returncode == 0
    files: list[str] = []
    if not merge_landed:
        # A non-zero result (a timeout kill is -1) is not yet a verdict: git may
        # have written the merge commit and then been held by housekeeping
        #. Conflicts are checked FIRST and keep their own path.
        files_proc = _gs._run_git(["diff", "--name-only", "--diff-filter=U"], cwd=merge_root)
        files = [l.strip() for l in (files_proc.stdout or "").splitlines() if l.strip()]
        if not files and _merge_commit_landed(merge_root, pre_merge_head, branch_tip):
            _log.warning(
                "finalize %s: git merge returned %s (%s) but merge commit %s of %s "
                "is in %s — continuing as a successful merge",
                group_id, proc.returncode, _gs._last_line(proc.stderr),
                _rev_parse(merge_root, "HEAD", short=True), branch, target_branch,
            )
            # A process killed after its commit can leave MERGE_HEAD behind;
            # forget it without touching HEAD, index or worktree.
            if _rev_parse(merge_root, "MERGE_HEAD"):
                _gs._run_session_git(attempt.merge_id, None, "merge", "finalize_merge_quit",
                                     ["merge", "--quit"], cwd=merge_root)
            merge_landed = True
    if merge_landed:
        wants_push = action == "merge"
        landed_head: Optional[str] = None
        if approval_context is not None:
            landed_head = _rev_parse(merge_root, "HEAD")
            approval_context.phase("merged", {"merge_commit": landed_head})
            if wants_push:
                approval_context.phase("push_started", {
                    "h0": expected_remote_head, "h1": landed_head,
                    "remote_ref": f"refs/heads/{target_branch}",
                })
        if wants_push:
            push = _gs._run_session_git(
                attempt.merge_id, None, "push", "finalize_publish",
                ["push", "origin", target_branch],
                cwd=merge_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if push.returncode != 0:
                # E6 — atomicity: never report merged unless the push landed.
                # Rewind exactly the merge this request made; the slot stays.
                _gs._run_session_git(attempt.merge_id, None, "reset", "finalize_push_failed",
                                     ["reset", "--hard", pre_merge_head or "ORIG_HEAD"], cwd=merge_root)
                _gs._set_status(group_id, "waiting")
                raise _command_error(push, "push", "push_rejected", "Git push was rejected")
            if approval_context is not None:
                approval_context.phase("pushed", {"remote_head": landed_head})
        head = _gs._run_git(["rev-parse", "--short", "HEAD"], cwd=merge_root)
        # finish_merged completes the attempt after the ledger write.
        return finish_merged((head.stdout or "").strip() or None, wants_push, attempt)

    # Merge failed: conflicts keep MERGE_HEAD and become a session; anything
    # else is rolled back to waiting.
    if not files:
        # one non-conflict failure has a specific,
        # user-fixable cause and used to arrive as a bare 500 — an untracked
        # file sitting in the base checkout on a path the merge wants to
        # create. The E3 guard cannot catch it (that guard is tracked-only, by
        # design), so this is where it must be named. git refuses BEFORE
        # starting the merge here, so `merge --abort` below is a harmless no-op.
        blockers = _untracked_merge_blockers(proc.stderr)
        _gs._abort_merge(merge_root, merge_id=attempt.merge_id, reason="finalize_merge_abort")
        _gs._set_status(group_id, "waiting")
        if blockers is not None:
            raise GitServiceError(
                409, "base_untracked_conflict",
                "the merge is blocked by uncommitted new files in the base "
                "checkout; commit or remove them, then retry",
                details={"files": blockers, "stage": "merge", "cause": "conflict_other"},
            )
        raise _command_error(proc, "merge")
    # the review gate's `resolver_baseline` and its
    # eventual `expected_remote_head` CAS-push condition both need the exact
    # inputs this merge attempt started from, captured now while MERGE_HEAD is
    # still the one this conflict is about — a later fetch/merge on this base
    # checkout must never be mistaken for the same merge.
    review_base_head = _rev_parse(merge_root, "HEAD")
    review_merge_head = _rev_parse(merge_root, "MERGE_HEAD")
    review_expected_remote_head = _rev_parse(merge_root, f"refs/remotes/origin/{target_branch}")
    session_context = {
        "review_state": None,
        "auto_authority": False,
        "resolver_baseline": {
            "base_head": review_base_head,
            "merge_head": review_merge_head,
            "expected_remote_head": review_expected_remote_head,
        },
    }
    # a conflict that interrupts a FINAL APPROVAL
    # parks that approval here — in the same context write that turns the attempt
    # into a conflict session, so an "open conflict session, no intent" orphan (a
    # merge nobody could ever approve) is never produced. A plain manual finalize
    # passes no context and its session keeps exactly the shape it always had.
    if approval_context is not None and approval_context.approval_intent_id:
        session_context[approval_intent.INTENT_KEY] = approval_intent.build_intent(
            approval_intent_id=approval_context.approval_intent_id,
            group_id=group_id,
            ac_doc_id=approval_context.doc_id,
            requested_by=approval_context.actor_user_id,
            git_action=action,
        )
    merge_id = attempt.merge_id
    # The attempt record becomes the conflict session: same merge_id, conflict
    # files attached, target context unchanged.
    merge_target.mark_conflict(attempt, files, session_context)
    # a file whose sides differ only in CRLF/LF merges
    # cleanly on normalised text — it is resolved here, before any resolver sees it,
    # and a real conflict keeps only its real chunks. 0594: 10 files / 28 chunks
    # became 6 / 24.
    _gs.apply_eol_separation(merge_id, merge_root)
    from flowgate.infra.git import rerere_checkpoint
    _gs._set_status(group_id, "conflict", merge_id=merge_id)
    recovery = rerere_checkpoint.start_session(group_id, merge_id, merge_root)
    # L: DO NOT transfer the lock to the session. The conflict wait
    # is expressed by the persistent 'conflict' state + open session. Both callers
    # are jobs (0669 units 6b/9a) that release their own locks when this returns.
    session = _gs.db_git.get_session(merge_id)
    _gs._emit("git_merge_conflict", project_id, group_id, {
        "project": project_id, "group_id": group_id,
        "merge_id": merge_id, "conflict_count": len(files),
        "conflict_since": session.get("created_at") if session else None,
    })
    return {
        "ok": True,
        "result": {
            "action": action, "status": "conflict", "merge_commit": None,
            "pushed": False, "merge_id": merge_id, "conflict_files": files,
            "checkpoint_recovery": recovery,
            # None for a manual finalize conflict: only an approval-coupled one
            # parks an intent here ("no intent is forced on every session").
            "approval_intent_id": (
                session_context.get(approval_intent.INTENT_KEY) or {}
            ).get("approval_intent_id"),
            "target_branch": target_branch,
            "unmerge_supported": attempt.unmerge_supported,
            **_artifact_payload(excluded_artifacts, staged_new_file_count),
        },
    }
