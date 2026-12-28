"""Aborting a merge session and the administrator's force cleanup, plus the list of
sessions whose abort failed.

Split out of ``conflict.py``. ``conflict`` re-exports these names lazily (module
``__getattr__``), so importing them from ``flowgate.delivery.gate.merge.conflict`` keeps
working without an import cycle.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.repository.git_integration import (
    MERGE_REVIEW_SESSION_KINDS as _MERGE_REVIEW_KINDS,
    is_branch_merge_session as _is_branch_merge_session,
)
from flowgate.delivery.gate.publish import approval_intent
from flowgate.delivery.gate.merge.commit import _acquire_group_lock, _release_group_lock
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.credentials import GitServiceError
from flowgate.delivery.gate.merge.conflict_state import (
    BRANCH_MOVED,
    FORCE_CLEANUP_CODE,
    UPDATE_START_KEY,
    _abort_failed_error,
    _force_cleanup_plan,
    _merge_head_observed,
    update_moved,
)
from flowgate.delivery.gate.merge.conflict_tr_session import abort_tr_conflict

# The logger of ``conflict.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.conflict")


def _force_cleanup_scope(group_id: str, merge_id: int) -> tuple[dict, Path, object]:
    """``(session, root, target)`` of a session the administrator force cleanup may touch,
    or a 4xx. Only an open finalize ``merge`` session whose target is its OWN managed
    target workspace (the per-target reflection checkout) qualifies: the shared base
    checkout may hold other groups' work (the 0203 accident) and a group worktree IS the
    group branch, so neither is ever reset here."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.finalize import recovery
    session = _gs._review_session_of_owner(group_id, merge_id, None)
    if session.get("status") != "open":
        raise GitServiceError(409, "invalid_state", f"merge session {merge_id} is not open")
    if _gs.db_git.session_kind(session) != _gs.db_git.SESSION_KIND_MERGE or _is_branch_merge_session(session):
        raise GitServiceError(409, "force_cleanup_unsupported_session",
                              "force cleanup applies to a finalize merge session only")
    context = _gs.db_git.session_context(session)
    if recovery.supported(session) and (recovery.needed(context) or recovery.has_preservation(context)):
        raise GitServiceError(409, "recovery_required", "use the versioned preservation abort",
                              details={"recovery": recovery.projection(session)})
    target = merge_target.resolve_session_target(session)
    if (target.is_project_base or not target.managed_workspace
            or target.target_kind != "branch" or target.root is None):
        raise GitServiceError(
            409, "force_cleanup_unsupported_target",
            "force cleanup only resets a managed target workspace, never the shared base checkout",
            details={"target_branch": target.target_branch, "is_project_base": bool(target.is_project_base)},
        )
    merge_target.raise_if_not_workspace_owner(target)
    return session, target.root, target


def force_cleanup_preview(group_id: str, merge_id: int) -> dict:
    """``GET …/force-cleanup``: what the administrator force cleanup would reset."""
    session, root, target = _force_cleanup_scope(group_id, merge_id)
    return {"ok": True, "result": _force_cleanup_plan(session, root, target)}


def force_cleanup_merge(group_id: str, merge_id: int, *, actor: Optional[str] = None) -> dict:
    """Administrator-only way out of a merge session whose ``merge --abort`` fails
    (B section 1 3, the earlier implementation task 5). Under the same session lock as [abort]:

    1. the ordinary abort (index refresh + ``merge --abort``) is tried first;
    2. only if it fails: the session's own managed target workspace is reset to the
       target branch HEAD (``reset --hard <HEAD>``, ``merge --quit`` if MERGE_HEAD is
       still there) and verified (HEAD unchanged, no MERGE_HEAD, no unmerged path);
    3. the session closes ``aborted`` exactly like an [abort]: parked approval intent
       discarded, checkpoint invalidated, workspace released, group back to ``waiting``.

    Never touches the group branch, the group's result commits, the approval record or
    the pinned commit. Refuses when HEAD moved from the recorded merge baseline or the
    workspace has another branch checked out (nothing is guessed)."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.publish import branch_merge as bmp
    row = _gs._review_session_of_owner(group_id, merge_id, None)
    lock, held = bmp.session_lock(row, _gs._session_project(row), holder_kind="review_action", publish=True)
    try:
        session, root, target = _force_cleanup_scope(group_id, merge_id)
        plan = _force_cleanup_plan(session, root, target)
        if plan["workspace_exists"]:
            if not plan["head_matches_baseline"]:
                raise GitServiceError(
                    409, "force_cleanup_head_moved",
                    "the target workspace HEAD is not the merge's recorded base; left as it is",
                    details={"head": plan["head"], "baseline_head": plan["baseline_head"]},
                )
            if plan["checked_out_branch"] and plan["checked_out_branch"] != target.target_branch:
                raise GitServiceError(
                    409, "force_cleanup_branch_mismatch",
                    "the target workspace has another branch checked out; left as it is",
                    details={"checked_out_branch": plan["checked_out_branch"],
                             "target_branch": target.target_branch},
                )
        last_failure = plan.get("abort_failure")
        abort_reason = last_failure.get("reason") if isinstance(last_failure, dict) else None
        forced = False
        if plan["workspace_exists"] and (plan["merge_head"] or plan["unmerged_paths"]):
            proc = _gs._abort_merge(root, merge_id=merge_id, reason="admin_force_cleanup_abort")
            if proc.returncode:
                abort_reason = proc.reason
                head = plan["head"]
                reset = _gs._run_session_git(merge_id, None, "reset", FORCE_CLEANUP_CODE,
                                             ["reset", "--hard", head], cwd=root)
                if reset.returncode == 0 and _gs._rev_parse(root, "MERGE_HEAD") is not None:
                    _gs._run_session_git(merge_id, None, "merge", "admin_force_cleanup_quit",
                                         ["merge", "--quit"], cwd=root)
                if (reset.returncode != 0 or _gs._rev_parse(root, "MERGE_HEAD") is not None
                        or _gs._unmerged_paths(root) or _gs._rev_parse(root, "HEAD") != head):
                    failure = reset if reset.returncode else proc
                    _gs._record_abort_failure(merge_id, FORCE_CLEANUP_CODE, failure)
                    reason = _gs._git_reason_line(getattr(failure, "stderr", ""))
                    raise GitServiceError(
                        500, "force_cleanup_failed", "the target workspace could not be reset",
                        details={"reason": reason, "workspace": str(root), "merge_id": merge_id},
                        params={"reason": reason}, diagnostic=reason,
                    )
                forced = True
        _log.warning(
            "merge %s force cleanup by %s: workspace %s reset=%s head=%s abort_reason=%s discarded=%s",
            merge_id, actor, root, forced, plan["head"], abort_reason, plan["discarded_paths"],
        )
        _gs.db_git.invalidate_resolution_checkpoint_for_merge(merge_id)
        discarded = approval_intent.discard_intent(merge_id)
        closed = merge_target.close_session_attempt(
            session, merge_target.ATTEMPT_ABORTED,
            error={"code": FORCE_CLEANUP_CODE, "actor": actor, "forced": forced,
                   "abort_reason": abort_reason},
        )
        if not closed:
            raise GitServiceError(409, "merge_target_not_owner",
                                  "the target workspace is not this merge's; session left open")
        _gs._set_status(group_id, "waiting")
    finally:
        bmp.session_unlock(lock, held)
    return {"ok": True, "result": {
        "status": "aborted",
        "group_status": "waiting",
        "forced": forced,
        "already_cleaned": not forced and not (plan["merge_head"] or plan["unmerged_paths"]),
        "workspace": plan["workspace"],
        "target_branch": plan["target_branch"],
        "reset_head": plan["head"],
        "discarded_paths": sorted(set(plan["discarded_paths"]) | set(plan["unmerged_paths"])),
        "abort_reason": abort_reason,
        "workspace_released": not root.exists(),
        "branch_preserved": True,
        "final_approval_intent_discarded": discarded is not None,
    }}


def list_abort_failures(project_id: str) -> dict:
    """Open sessions of ``project_id`` marked "Cleanup failed" (``context.abort_failure``) — the
    administrator's view of what the sweep or a person could not abort."""
    from flowgate.delivery.gate.merge import review as _gs
    items = []
    for session in _gs.db_git.list_open_sessions():
        try:
            if _gs._session_project(session) != project_id:
                continue
        except Exception:
            continue
        context = _gs.db_git.session_context(session)
        failure = context.get("abort_failure")
        if not isinstance(failure, dict):
            continue
        target_branch = None
        try:
            if _gs.db_git.session_kind(session) in _MERGE_REVIEW_KINDS:
                target_branch = merge_target.resolve_session_target(session).target_branch
        except Exception:
            target_branch = None
        items.append({
            "merge_id": int(session["merge_id"]),
            "group_id": session.get("group_id"),
            "kind": _gs.db_git.session_kind(session),
            "target_branch": target_branch,
            "abort_failure": failure,
            "created_at": session.get("created_at"),
            "touched_at": session.get("touched_at"),
        })
    items.sort(key=lambda item: item["merge_id"])
    return {"ok": True, "result": {"project_id": project_id, "sessions": items}}


def abort_merge(group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None,
                keep_commits: bool = False) -> dict:
    """``keep_commits``: the conflict of a pull or chat card is closed also when the branch moved on since; the commits
    stay (a Stop has to come to its end)."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.publish import branch_merge as bmp
    row = _gs._review_session_of_owner(group_id, merge_id, project_id)
    if _gs.db_git.session_kind(row) != _gs.db_git.SESSION_KIND_MERGE or _is_branch_merge_session(row):
        return _abort_merge_locked(group_id, merge_id, project_id=project_id, keep_commits=keep_commits)
    lock, held = bmp.session_lock(row, _gs._session_project(row), holder_kind="review_action", publish=True)
    try:
        # The implementation re-reads owner, phase and recovery evidence under this lock.
        return _abort_merge_locked(group_id, merge_id, project_id=project_id)
    finally:
        bmp.session_unlock(lock, held)


def _undo_merge(root: Path, merge_id: int) -> bool:
    """Undo the session's merge in ``root``. True: there was none any more, only what it left was cleaned."""
    from flowgate.delivery.gate.merge import review as _gs
    # a workspace that is observably no
    # longer merging — MERGE_HEAD absent and no unmerged path — has nothing to abort.
    # It is "already cleaned": the session closes exactly like a successful abort.
    # An unobservable MERGE_HEAD (a failed read) is never taken as absent.
    if _merge_head_observed(root) is not False:
        proc = _gs._abort_merge(root, merge_id=merge_id, reason="user_abort")
        if proc.returncode:
            _gs._record_abort_failure(merge_id, "user_abort", proc)
            raise _abort_failed_error(proc, merge_id)
        return False
    if _gs._unmerged_paths(root):
        # MERGE_HEAD is gone but conflict stages remain in the index: undo them
        # the way `merge --abort` itself does (`reset --merge`, which keeps any
        # unrelated local change and refuses rather than lose one).
        _gs._run_git(["update-index", "-q", "--refresh"], cwd=root)
        proc = _gs._run_session_git(merge_id, None, "merge", "user_abort_reset_merge",
                                    ["reset", "--merge"], cwd=root)
        if proc.returncode or _gs._unmerged_paths(root):
            proc.reason = _gs._git_reason_line(proc.stderr)
            _gs._record_abort_failure(merge_id, "user_abort", proc)
            raise _abort_failed_error(proc, merge_id)
    _log.info("merge %s: MERGE_HEAD already gone in %s — closing as already cleaned",
              merge_id, root)
    return True


def _undo_update_at_its_start(group_id: str, merge_id: int, project_id: str, root: Path) -> bool:
    """``_undo_merge`` of a pull that names the commit it started from (``UPDATE_START_KEY``): checked and undone in one
    hold of the Group's G, and refused with nothing changed when the branch holds another commit since."""
    from flowgate.delivery.gate.merge import review as _gs
    lock = _acquire_group_lock(project_id, group_id, "group_update")
    if lock is None:
        raise GitServiceError(409, "git_busy", f"another git operation is in progress for '{project_id}'")
    try:
        fresh = _gs.db_git.get_session(merge_id)
        if fresh is None or fresh.get("status") != "open":
            raise GitServiceError(409, "invalid_state", f"merge session {merge_id} is no longer open")
        if update_moved(_gs.db_git.session_context(fresh), root):
            raise GitServiceError(409, "invalid_state", "the branch moved since the pull started",
                                  details={"reason": BRANCH_MOVED})
        return _undo_merge(root, merge_id)
    finally:
        _release_group_lock(lock)


def _abort_merge_locked(group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None,
                        keep_commits: bool = False) -> dict:
    """Manual [abort] — discard this merge attempt and preserve the work branch
    (0205 P scenario 9). Shares its end state with the auto-recovery sweep; only
    the trigger differs. The merge:{id} release is now best-effort legacy cleanup
    (0205 §2.1 stopped holding that lock). _set_status already broadcasts
    git_pending_changed so the badge clears immediately (0184 lesson).

    088: a TR conflict session arrives here from the same button on the same panel row,
    and `merge --abort` has nothing to abort in a group worktree — it is delegated whole
    to :func:`abort_tr_conflict` rather than given a second endpoint to learn."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.finalize import recovery
    row = _gs._review_session_of_owner(group_id, merge_id, project_id)
    if recovery.supported(row) and (recovery.needed(_gs.db_git.session_context(row))
                                    or recovery.has_preservation(_gs.db_git.session_context(row))):
        raise GitServiceError(409, "recovery_required", "use the versioned preservation abort",
                              details={"recovery": recovery.projection(row)})
    session, _cfg, project_id, root = _gs._session_context(group_id, merge_id, **({"project_id": project_id} if project_id else {}))
    kind = _gs.db_git.session_kind(session)
    if _is_branch_merge_session(session):
        # no group status to return to — the attempt itself records
        # `aborted`, its tokens/run are stopped and only its own workspace is released.
        from flowgate.delivery.gate.merge.branches import merge as _branch_merge
        return _branch_merge.abort(project_id, merge_id)
    if kind in _gs.db_git.TR_SESSION_KINDS:
        return abort_tr_conflict(group_id, merge_id, keep_commits=keep_commits)
    if kind == _gs.db_git.SESSION_KIND_MERGE:
        # ownership is proven BEFORE git touches the target
        # root. A workspace whose marker names another owner keeps its MERGE_HEAD,
        # index and conflict files, and this session stays open (fail-closed 409).
        merge_target.raise_if_not_workspace_owner(merge_target.resolve_session_target(session))
    already_cleaned = False
    if root.exists():
        if (kind == _gs.db_git.SESSION_KIND_GROUP_UPDATE and not keep_commits
                and _gs.db_git.session_context(session).get(UPDATE_START_KEY)):
            already_cleaned = _undo_update_at_its_start(group_id, merge_id, project_id, root)
        else:
            already_cleaned = _undo_merge(root, merge_id)
    if kind == _gs.db_git.SESSION_KIND_GROUP_UPDATE:
        from flowgate.delivery.gate.merge.finalize.reconstruct import restore
        restore(root, _gs.db_git.session_context(session))
        _gs.db_git.close_session(merge_id, "aborted")
        return {"ok": True, "result": {
            "status": "aborted", "branch_preserved": True,
            "already_cleaned": already_cleaned,
        }}
    # abort ends the Git attempt this final approval
    # was riding on, so its parked intent is discarded — never carried over to a
    # later session. The AC stays pending_review and the root stays in progress, so
    # pressing Final approval again simply starts over with a fresh intent id. Note this is
    # the ONLY discard path besides the §3.3 validity mismatch: a review rejection or
    # a re-review does NOT get here and must leave the intent alone.
    if kind == _gs.db_git.SESSION_KIND_MERGE:
        _gs.db_git.invalidate_resolution_checkpoint_for_merge(merge_id)
    discarded = approval_intent.discard_intent(merge_id)
    # an attempt records `aborted` and releases only its own
    # workspace (owner marker match); a legacy row is closed exactly as before.
    merge_target.close_session_attempt(
        session, merge_target.ATTEMPT_ABORTED, error={"code": "user_abort"},
    )
    _gs._set_status(group_id, "waiting")
    return {"ok": True, "result": {
        "status": "waiting", "branch_preserved": True,
        "final_approval_intent_discarded": discarded is not None,
        "already_cleaned": already_cleaned,
    }}
