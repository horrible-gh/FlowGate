"""Finalize state machine, group updates, push, and reopen operations.

Extracted from git_service.py (Appendix A).

The module was split by responsibility. What stays here: the constants, the approval
capability, the finalize state read, the locked body of the group update and the execute
options. The other code lives in the ``service_*`` modules of this folder and is re-exported
from here, so every name stays importable from this module.
"""
from __future__ import annotations

import importlib
import json
import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.infra.db.connection import get_store

from flowgate.delivery.gate.publish import approval_intent
from flowgate.infra.git.base.slot import default_base_commit_message
from flowgate.delivery.gate.merge.commit import (
    COMMIT_SUBJECT_MAX,
    _absorb_worker_edits,
    _artifact_payload,
    _merge_commit_subject,
)
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.command import git_failure_details
from flowgate.infra.git.credentials import GitServiceError, _author_env_from_cfg
from flowgate.infra.git.refs import (
    _ahead_of_base,
    _dirty_files,
    _full_sha_matches,
    _is_ancestor,
    _rev_parse,
    _unpushed_local_merge_of,
    _untracked_files,
    _worktree_untracked_summary_for_path,
)
from flowgate.infra.git.worktree.service import worktree_branch_name

# Code that moved to the module below is imported back, so every name keeps being importable
# from this module. It imports nothing that imports this module.
from flowgate.delivery.gate.merge.finalize.service_helpers import (  # noqa: F401 (re-exported)
    _UNTRACKED_MERGE_RE,
    _TRACKED_MERGE_RE,
    _attempt_error,
    _command_error,
    _domains_held,
    _domains_release,
    _group_lock,
    _group_unlock,
    _merge_commit_landed,
    _tracked_merge_blockers,
    _untracked_merge_blockers,
)

_log = logging.getLogger(__name__)

ACTION_VALUES = ("merge", "merge_only", "push", "commit_push", "commit_only", "wait")
APPROVAL_FINALIZE_ACTIONS = ("merge", "merge_only", "push", "commit_push")
FINALIZE_MAIN_CHOICES = ("merge", "merge_only", "wait")
FINALIZE_AUX_CHOICES = ("push",)


@dataclass(frozen=True)
class ApprovalFinalizeContext:
    """Unforgeable-in-HTTP capability for finalize-before-approval execution.

    0669 unit 6b (0666 D 3.7): the capability is a final_approval_publish job context,
    not a borrowed project lock. ``job_ctx`` is the job's ``job_store.JobContext``
    (its lease is what ``_validate_approval_context`` re-checks); the job already holds
    W or B plus R. ``lock_holder`` is ``job:{job_id}`` — the attempt record names it
    so ``merge_target.attempt_phase`` asks the job, not the project lock, whether the
    attempt's runner is alive. ``frozen_sha`` is what F3~F5 pinned: the merge/push
    source, re-checked against the Group branch right before Git runs. ``on_phase``
    records each publish phase (L 2.28) before the Git step it precedes.
    """

    doc_id: str
    group_id: str
    actor_user_id: str
    lock_holder: str = ""
    # the one-shot id this request would hand to a conflict session
    # so the deferred approval can be found again later. Generated per
    # final-approval REQUEST, never derived from the merge session it may create.
    approval_intent_id: str = ""
    job_ctx: Any = None
    frozen_sha: Optional[str] = None
    on_phase: Optional[Callable[..., None]] = None

    def phase(self, name: str, evidence: Optional[dict] = None) -> None:
        if self.on_phase is not None:
            self.on_phase(name, evidence or {})

# NR the approved v4 mockup drives the finalize
# UI from two INDEPENDENT axes (scope of application x push to remote) instead of a flat card
# list, so 6 actions fit where 4 used to. Published ADDITIVELY next to the legacy
# `choices`/`aux_choices` (which stay exactly as they were) so an older client
# keeps rendering while the axis client prefers this matrix. Display order is the
# approved one: merge → commit → wait.
FINALIZE_AXIS_SCOPES = ("merge", "commit", "none")
FINALIZE_AXIS_MATRIX = {
    "merge": {"push": "merge", "no_push": "merge_only"},
    "commit": {"push": "commit_push", "no_push": "commit_only"},
    "none": {"push": "push", "no_push": "wait"},
}

# Actions that produce a commit and therefore need a commit subject from the
# operator. `push` is deliberately absent: since the 0331 contract fix it only
# ships existing commits and 409s on a dirty worktree, so asking for a message
# there would promise a commit the server will not make.
FINALIZE_COMMIT_ACTIONS = ("merge", "merge_only", "commit_push", "commit_only")


UNMERGE_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)

# RESPONSE/SSE label (not a persisted git state:
# the group_git_state.status CHECK has no such value). A wf_done group that
# produced NO work (its work branch sits at the base tip with a clean worktree —
# e.g. a pure R/CH/AC inquiry with no T) is auto-terminated: its slot is torn
# down (worktree removed, local branch force-deleted, ledger unregistered) with
# NO merge and NO push, so base never gets an empty `--no-ff` merge commit and
# origin never gets a leaked empty branch. The DB row is left status="none" +
# worktree_registered=0 (indistinguishable from an un-provisioned slot, which is
# exactly right — there is nothing to finalize); finalize/status responses report
# this label so callers can tell an auto-discard from a real merge/push.
DISCARDED_STATUS = "discarded"
NOOP_CONVERGEABLE_STATUSES = ("awaiting_choice",)

_NONE_STATE = {
    "branch": None, "base_branch": None, "status": "none", "default_action": None,
    "choices": [], "aux_choices": [], "action_axes": None,
    "ahead_count": None, "behind_count": None, "work_base_ref": None, "merge_id": None,
}


def _finalize_state(group_id: str, *, preview_ac: bool = False) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    project_id = _gs._project_of_group(group_id)
    cfg = _gs.db_git.get_config(project_id)
    state = _gs.db_git.get_state(group_id)
    if cfg is None or not cfg.get("enabled") or state is None:
        return {"ok": True, "state": {
            "group_id": group_id, **_NONE_STATE, "base_remote_behind_count": None,
        }}

    persisted_status = state.get("status") or "none"
    stored_clean_retry = approval_intent.clean_retry_of_state(state)
    retry_status = (stored_clean_retry or {}).get("terminal_status")
    retry_matches_state = (
        retry_status in {"merged", "pushed"} and retry_status == persisted_status
    ) or (
        retry_status in {"discarded", "archived", "stashed"}
        and persisted_status == "none"
    )
    clean_retry = stored_clean_retry if retry_matches_state else None
    status = retry_status if clean_retry is not None else persisted_status
    if (
        not state.get("worktree_registered")
        and persisted_status not in _gs.CLEANUP_STATUSES
        and clean_retry is None
    ):
        return {"ok": True, "state": {
            "group_id": group_id, **_NONE_STATE, "base_remote_behind_count": None,
        }}
    # Lazy none→awaiting_choice transition: the workflow module never
    # calls into git; the first state query after wf_done realizes the transition.
    # a proven no-work group is auto-discarded here instead of being
    # gated — it has nothing to finalize, so report it as the empty NONE state.
    if status == "none" and _gs._group_root_wf_done(group_id):
        status = _gs._decide_pending_transition(project_id, cfg, state, group_id)
        if status != "awaiting_choice":
            # discarded (torn down, no merge/push) or none (discard lock busy —
            # retry next query): either way there is no finalize gate to show.
            return {"ok": True, "state": {
                "group_id": group_id, **_NONE_STATE, "base_remote_behind_count": None,
            }}
    # an ALREADY-pending slot with nothing to merge must lose the
    # gate too, not just a slot entering it now ("the document still shows a merge section").
    elif _gs._resolve_pending_noop(project_id, cfg, state, group_id, status) != status:
        return {"ok": True, "state": {
            "group_id": group_id, **_NONE_STATE, "base_remote_behind_count": None,
        }}

    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    work_base_ref = _gs.resolve_group_work_base_ref(project_id, group_id, config=cfg) or base_branch
    branch = state.get("branch")
    ahead = behind = None
    project_name = _gs._project_name(project_id)
    base_remote_behind = None
    if project_name and _gs.git_available():
        base_root = _gs.src_root(project_name, base_branch)
        _base_remote_ahead, base_remote_behind = _gs._base_ahead_behind(base_root, work_base_ref)
        if (base_root / ".git").exists():
            source_ref = _gs._worktree_start_point(base_root, work_base_ref)
            if source_ref.startswith("origin/"):
                base_remote_behind = 0
            proc = _gs._run_git(
                ["rev-list", "--left-right", "--count", f"{source_ref}...{branch}"],
                cwd=base_root,
            )
            if proc.returncode == 0:
                m = re.match(r"^\s*(\d+)\s+(\d+)\s*$", proc.stdout or "")
                if m:
                    behind, ahead = int(m.group(1)), int(m.group(2))

    # Display status for response: may differ from persisted status for preview_ac.
    # At this point, if status is 'none', the root must be wf_in_progress
    # (else lines 2336-2343 would have transitioned it when root is wf_done).
    # When preview_ac=True and status=='none', show a preliminary awaiting_choice
    # for the AC approval dialog.
    display_status = status
    if status == "none" and preview_ac:
        # but only when the group actually has something to
        # finalize. Faking the gate unconditionally is what put a merge/push
        # choice block into the AC approval dialog of a group with no work at all
        # ("there is nothing to merge, but the merge dialog still appears"), and then rode that stale
        # choice into an approval whose finalize could only fail: by the time it
        # ran, the approval's own no-work auto-discard had already unregistered
        # the slot, so the operator got "Git integration is not active" as a
        # warning toast plus an auto-opened Git panel.
        if _gs._group_has_changes(cfg, state, project_name, group_id) is not False:
            display_status = "awaiting_choice"

    # Suggested commit message: only meaningful
    # while the group awaits a commit-producing choice; null otherwise.
    if display_status in ("awaiting_choice", "waiting"):
        subject, source = _gs.resolve_commit_message(group_id)
        commit_message: Optional[dict] = {"suggested": subject, "source": source}
    else:
        commit_message = None

    actionable = display_status in ("awaiting_choice", "waiting")
    open_session = _gs.db_git.get_open_session_by_group(group_id)
    group_update_merge_id = (
        open_session.get("merge_id")
        if open_session is not None
        and _gs.db_git.session_kind(open_session) == _gs.db_git.SESSION_KIND_GROUP_UPDATE
        else None
    )
    # The finalize panel's own "Awaiting approval" entry
    # badge needs to tell a still-resolving conflict (review_state is None/absent)
    # apart from one already sitting in resolved_pending_review/re_review/
    # applying/reconciling — this endpoint is the only state poll GitFinalizePanel
    # makes, so the review gate's phase has to ride along with it rather than
    # forcing a second round-trip to GET .../review just to render a badge.
    review_state = None
    reconciliation_kind = None
    conflict_kind = None
    if display_status == "conflict" and state.get("merge_id") is not None:
        try:
            merge_session = _gs.db_git.get_session(int(state["merge_id"]))
        except Exception:
            merge_session = None
        if merge_session is not None and _gs.db_git.session_kind(merge_session) == _gs.db_git.SESSION_KIND_MERGE:
            merge_context = _gs.db_git.session_context(merge_session)
            review_state = merge_context.get("review_state")
            reconciliation_kind = merge_context.get("reconciliation_kind")
        elif merge_session is not None and _gs.db_git.session_kind(merge_session) in _gs.db_git.TR_SESSION_KINDS:
            # a resolved TR conflict waits on the same review screen, so it
            # is published in the same vocabulary (its own context keeps 'resolved').
            conflict_kind = _gs.db_git.session_kind(merge_session)
            if _gs.db_git.session_context(merge_session).get("review_state") == _gs.TR_CONFLICT_REVIEW_RESOLVED:
                review_state = _gs.REVIEW_STATE_PENDING
    # the ledger's merge_id now also points at a COMPLETED attempt (a
    # merged group keeps its attempt so the real target survives a restart). The
    # response keeps its old meaning — a merge_id is only published while it names
    # an actionable conflict session — and the target rides along separately.
    ledger_merge_id = state.get("merge_id") if status == "conflict" else None
    recovery_view = None
    if state.get("merge_id"):
        from flowgate.delivery.gate.merge.finalize import recovery
        recovery_row = _gs.db_git.get_session(int(state["merge_id"]))
        if recovery.supported(recovery_row):
            recovery_context = _gs.db_git.session_context(recovery_row)
            if recovery.needed(recovery_context) or recovery.has_preservation(recovery_context):
                recovery_view = recovery.projection(recovery_row)
                if not recovery_view['approval']['approved'] and recovery_row.get('status') != 'aborted':
                    ledger_merge_id = state['merge_id']
    finalize_target = None
    try:
        if status == "conflict":
            pinned = merge_target.fixed_target_of_group(group_id)
            finalize_target = pinned.public() if pinned is not None else None
        elif status == "merged":
            done = merge_target.completed_target_of_state(state)
            finalize_target = done.public() if done is not None else None
    except Exception:
        _log.warning("finalize target lookup failed for %s", group_id, exc_info=True)
    return {"ok": True, "state": {
        "group_id": group_id,
        "branch": branch,
        "base_branch": base_branch,
        "work_base_ref": work_base_ref,
        # an omitted finalize target means the work base. The UI shows
        # the recorded floor and warns before a non-base merge_only it cannot unmerge.
        "default_target": work_base_ref,
        "default_target_unmerge_supported": work_base_ref == base_branch,
        **_work_base_view(group_id, state),
        "status": display_status,
        "default_action": cfg.get("default_finalize_action") or "wait",
        "choices": list(FINALIZE_MAIN_CHOICES if actionable else ()),
        "aux_choices": list(FINALIZE_AUX_CHOICES if actionable else ()),
        # Additive: the axis client renders from this and
        # ignores choices/aux_choices; a client that does not know the key falls
        # back to the legacy card list untouched above.
        "action_axes": {
            "scopes": list(FINALIZE_AXIS_SCOPES),
            "matrix": {k: dict(v) for k, v in FINALIZE_AXIS_MATRIX.items()},
            "commit_actions": list(FINALIZE_COMMIT_ACTIONS),
        } if actionable else None,
        "ahead_count": ahead,
        "behind_count": behind,
        # Local-ref-only measurement: state polling never fetches the network.
        "base_remote_behind_count": base_remote_behind,
        "merge_id": group_update_merge_id or ledger_merge_id,
        "merge_commit": (clean_retry or {}).get("merge_commit") or state.get("merge_commit"),
        "review_state": review_state,
        "recovery": recovery_view,
        "reconciliation_kind": reconciliation_kind,
        # (additive): tr_revert / tr_reapply when the conflict is a TR one.
        "conflict_kind": conflict_kind,
        # the coupling marker. True means this
        # group's Git is finishing a final approval that is still waiting, so no
        # surface may offer a NEW finalize — only "go resolve the conflict". The
        # same fact the finalize() guard above rejects on, so the screen and the
        # server never disagree about it.
        "final_approval_bound": approval_intent.group_is_final_approval_bound(group_id),
        # A11/B8: terminal Git with an unconsumed intent is approval-only retry.
        "approval_pending": (
            display_status in approval_intent.CLEAN_TERMINAL_STATUSES
            and (clean_retry is not None or approval_intent.find_intent_session(group_id)[1] is not None)
        ),
        # Additive: the attempt's pinned target (conflict) or the
        # completed attempt's actual target (merged); null for legacy/no attempt.
        "finalize_target": finalize_target,
        "commit_message": commit_message,
        # True only for the display-only pre-approval preview;
        # the persisted status is still 'none'. Advisory for the FE.
        "preview": preview_ac,
    }}


def _work_base_view(group_id: str, state: dict) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    try:
        view = _gs.describe_group_work_base(state)
    except Exception:
        _log.warning("work base view failed for %s", group_id, exc_info=True)
        return {}
    return {key: view.get(key) for key in (
        "work_base_sha", "work_base_sync_sha", "work_base_state", "work_base_reason",
    )}


def _update_from_base_locked(group_id, cfg, state, project_id, base_root, wt_path,
                             *, lock_ctx=None, require_clean=False, reconstruct=False, before_update=None,
                             actor=None) -> dict:
    """Run the existing update while the Group's G and group lease are held. The base
    checkout's part (gate, dirty check, fetch, fast-forward, start point) runs under B
    and R on ``lock_ctx`` (0669 unit 9a), released before the Group merge.
    A pull that moved the branch is recorded together with the job of its card, asked for by ``actor``.
    ``before_update`` is told where the pull starts; what it answers is kept in the context of a conflict session."""
    from flowgate.delivery.gate.jobs import store as job_store
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.locks import manager as locks
    if lock_ctx is None:
        lock_ctx = locks.current_context() or locks.new_context("req")
    if require_clean and _gs._dirty(wt_path, include_untracked=True):
        raise GitServiceError(409, "uncommitted_changes", "commit changes before updating the worktree")
    base_held = _domains_held(lock_ctx, project_id, ("B", "R"))
    try:
        _gs.guard_base_free(project_id)
        if _gs._dirty(base_root, include_untracked=False):
            raise GitServiceError(
                409, "base_dirty", "base checkout has local modifications",
                details={"files": _dirty_files(base_root, include_untracked=False)},
            )
        base_branch = (cfg.get("base_branch") or "main").strip() or "main"
        work_base_ref = _gs.resolve_group_work_base_ref(project_id, group_id, config=cfg) or base_branch
        username = cfg.get("username")
        secret = _gs._load_secret_for(cfg) or ""
        # the operator-facing "update from
        # base" action is exactly the surface that must reflect a repo_url change.
        _gs.ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
        proc = _gs._run_git(
            ["fetch", "origin"], cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC,
            username=username, secret=secret,
        )
        if proc.returncode != 0:
            # _run_git already retried a passing failure; say why the last
            # try failed (timeout / network / auth / ...) so the screen can name it.
            raise _command_error(proc, "fetch")
        if work_base_ref == base_branch and _gs._ref_exists(base_root, f"refs/remotes/origin/{base_branch}"):
            proc = _gs._run_git(["merge", "--ff-only", f"origin/{base_branch}"], cwd=base_root)
            if proc.returncode != 0:
                ahead, _behind = _gs._base_ahead_behind(base_root, base_branch)
                if ahead is not None and ahead > 0:
                    raise GitServiceError(
                        500, "base_diverged",
                        "base checkout has local-only commits and cannot fast-forward",
                    )
                raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))

        source_ref = _gs._worktree_start_point(base_root, work_base_ref)
    finally:
        _domains_release(lock_ctx, base_held)
    # an unverified floor is confirmed by an
    # administrator first, and the source must still contain the current floor
    # (a reset/rewritten work base would move the floor backwards).  The merge
    # then uses the exact SHA that gets recorded, not the moving ref name.
    from flowgate.infra.git.base import scope as scope_base
    try:
        pinned = scope_base.guard_update_source(
            project_id, group_id, wt_path, source_ref=source_ref, config=cfg,
        )
    except GitServiceError as exc:
        # Nothing to absorb is never an error: a Flow whose floor is not usable yet
        # answers no_change when its HEAD already contains the source (no merge, no
        # floor write), so a run's Fetch does not stop on a record it does not need.
        if reconstruct or exc.code not in (scope_base.ERR_UNVERIFIED, scope_base.ERR_DIVERGED):
            raise
        source_sha = scope_base.rev_commit(wt_path, source_ref)
        try:
            contained = bool(source_sha) and scope_base.is_ancestor(wt_path, source_sha, "HEAD")
        except scope_base.FloorCheckFailed:
            contained = False
        if not contained:
            raise
        return {"ok": True, "result": {
            "status": "no_change", "branch": state.get("branch"),
            "source_ref": source_ref, "source_sha": source_sha,
            "result_head": scope_base.rev_commit(wt_path, "HEAD"),
            "floor_unusable": exc.code,
        }}
    source_sha = pinned["source_sha"]
    floor_before = pinned["floor_sha"]
    if reconstruct:
        from flowgate.delivery.gate.merge.finalize import reconstruct as rebuild
        return rebuild.apply(group_id, project_id, wt_path, cfg, state, pinned)
    if not require_clean:
        _absorb_worker_edits(
            wt_path, f"chore: preserve {group_id} work before base update",
            _author_env_from_cfg(cfg),
        )
    before = _gs._run_git(["rev-parse", "HEAD"], cwd=wt_path)
    kept = None
    if before_update is not None:
        kept = before_update({"head": (before.stdout or "").strip(), "source_sha": source_sha,
                              "source_ref": source_ref, "floor_before": floor_before})
    # zdiff3, like the finalize merge. Without the base block the update
    # conflict had no "both sides changed" evidence at all: the one-side-dropped check never ran on
    # it and the resolver could not see what each side had changed.
    proc = _gs._run_git(
        [*_gs._GIT_IDENT, "-c", "merge.conflictStyle=zdiff3",
         "merge", "--no-ff", source_sha, "-m",
         f"Merge base '{work_base_ref}' into '{state['branch']}'"],
        cwd=wt_path, author_env=_author_env_from_cfg(cfg),
    )
    if proc.returncode != 0:
        untracked_blockers = _untracked_merge_blockers(proc.stderr)
        tracked_blockers = _tracked_merge_blockers(proc.stderr)
        if untracked_blockers is not None or tracked_blockers is not None:
            _gs._abort_merge(wt_path)
            blockers = (untracked_blockers or []) + (tracked_blockers or [])
            raise GitServiceError(
                409, "group_untracked_conflict",
                "group update is blocked by local worktree files",
                details={
                    "group_id": group_id, "files": blockers, "scope": "group",
                    "untracked_files": untracked_blockers or [],
                    "tracked_files": tracked_blockers or [],
                },
            )
        # the old undefined probe name is gone; refs._unmerged_paths is the same probe.
        conflicts = _gs._unmerged_paths(wt_path)
        if conflicts:
            merge_id = _gs.db_git.create_session(
                group_id, conflicts, kind=_gs.db_git.SESSION_KIND_GROUP_UPDATE,
                context={"prev_status": state.get("status") or "none",
                         "branch": state.get("branch"),
                         # recorded only when the resolution commits.
                         "source_ref": source_ref, "source_sha": source_sha,
                         "floor_before": floor_before, **(kept or {})},
            )
            # conflict kinds + line-ending-only separation; nothing left -> committed now,
            # so the run does not wait on the session. A failed commit undoes the merge, closes
            # the session as aborted and raises here (the Git run gets the error, never a
            # "conflict" whose files are all resolved).
            from flowgate.delivery.gate.merge.conflict import settle_new_update_session
            eol, committed = settle_new_update_session(group_id, merge_id, wt_path, cfg)
            if committed is not None:
                return {"ok": True, "result": {
                    "status": "updated", "branch": state.get("branch"),
                    "source_ref": source_ref, "source_sha": source_sha,
                    "result_head": committed.get("result_head"),
                    "merge_id": merge_id, "eol_only_paths": eol.get("eol_only") or [],
                }}
            # An update conflict is announced like a merge conflict, so the
            # open Git tab reads the conflict card at once instead of on the next tab switch.
            _gs._emit("git_merge_conflict", project_id, group_id, {
                "project": project_id, "group_id": group_id,
                "merge_id": merge_id, "conflict_count": len(conflicts), "kind": "group_update",
            })
            return {"ok": True, "result": {
                "status": "conflict", "merge_id": merge_id,
                "conflict_files": conflicts,
                "source_ref": source_ref, "source_sha": source_sha,
            }}
        _gs._abort_merge(wt_path)
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))
    after = _gs._run_git(["rev-parse", "HEAD"], cwd=wt_path)
    before_sha = (before.stdout or "").strip()
    changed = before_sha != (after.stdout or "").strip()

    def ask_card(head: str) -> None:
        job_store.insert_pull_card(project_id, group_id, start_head=before_sha, result_head=head, requested_by=actor)

    try:
        recorded = scope_base.record_update(
            project_id, group_id, wt_path, source_ref=source_ref, source_sha=source_sha,
            floor_before=floor_before, path="clean" if changed else "no_change", config=cfg,
            recorded_with=ask_card if changed else None,
        )
    except Exception:
        # An update is never reported successful with a floor that does not match
        # it: undo this merge (the preserve commit above stays) and fail.
        if changed and before_sha:
            _gs._run_git(["reset", "--hard", before_sha], cwd=wt_path)
        raise
    return {"ok": True, "result": {
        "status": "updated" if changed else "no_change",
        "branch": state.get("branch"),
        "source_ref": source_ref, "source_sha": source_sha,
        "result_head": recorded["result_head"],
    }}


@dataclass(frozen=True)
class ExecuteOptions:
    """How ``_finalize_execute`` runs (0066 D#1 §3-6(6)). The defaults are finalize's
    own behavior; only the manual merge job changes them."""

    snapshot_conversations: bool = True
    absorb: bool = True
    # "work_base": the no-work check counts from the group's work base (finalize);
    # "target": from the local target branch the merge lands on (manual merge).
    no_work_basis: str = "work_base"
    # "discard": slot cleanup + ``discarded`` (finalize); "refuse": 409 nothing_to_merge.
    no_work: str = "discard"
    recheck_after_sync: bool = False
    origin: Optional[str] = None
    # Unpushed-merge recovery records its own completed attempt row (§3-6(7-1)).
    record_recovery: bool = False
    # "cleanup": ledger ``merged`` + slot cleanup (finalize); "keep": slot kept, ``none``.
    on_success: str = "cleanup"


DEFAULT_EXECUTE = ExecuteOptions()
MANUAL_MERGE_EXECUTE = ExecuteOptions(
    snapshot_conversations=False, absorb=False, no_work_basis="target", no_work="refuse",
    recheck_after_sync=True, origin=merge_target.ORIGIN_MANUAL_MERGE, record_recovery=True,
    on_success="keep",
)


# ── names that moved to modules importing this one ───────────────────────────────────
#
# These modules import this one at load time, and they import the document, lock and Git
# modules that import it, so importing them here would add an import cycle. ``service.<name>``
# and ``from ...service import <name>`` load them on first use instead (module ``__getattr__``,
# PEP 562).
_LAZY_EXPORTS = {
    "service_state": (
        "_group_root_wf_done", "_groups_root_wf_done", "_group_ac_doc_id", "_group_ac_doc_ids",
        "_group_has_changes", "_auto_discard_group", "_decide_pending_transition",
        "realize_wf_done_transition", "_resolve_pending_noop", "group_finalize_is_noop",
        "approval_git_in_flight", "approval_job_of_group", "get_finalize_state",
    ),
    "service_update": (
        "_finalize_context", "_guard_group_update_ai_idle", "update_from_base",
        "group_update_untracked_recover",
    ),
    "service_approval": (
        "_validate_approval_context", "_approval_job_lease_live", "_frozen_mismatch",
        "_check_frozen_source", "_terminal_retry_result", "precheck_approve_git_action",
        "precheck_approve_git_target", "run_approve_git_action", "complete_approve_git_action",
    ),
    "service_merge_attempt": ("_finalize_merge_attempt",),
    "service_execute": ("_finalize_execute", "_finish_unpushed_merge_recovery", "_finalize_result"),
    "service_finalize": ("finalize", "manual_push", "unmerge"),
    "service_reopen": (
        "reopen_group_git", "_terminal_preflight", "finish_terminal_reopen",
        "_base_checkout_ready", "raise_if_git_session_blocks_reopen",
    ),
}
_LAZY_OWNER = {name: module for module, names in _LAZY_EXPORTS.items() for name in names}


def __getattr__(name: str):
    module = _LAZY_OWNER.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__package__}.{module}"), name)
    globals()[name] = value
    return value
