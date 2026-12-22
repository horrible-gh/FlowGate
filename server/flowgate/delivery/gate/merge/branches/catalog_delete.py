"""Local branch deletion: the delete guards (resource, group, worktree and unmerged-commit
checks), the delete itself, and the removal of a branch's dedicated merge-target folder.

Split out of ``catalog.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.branches.catalog`` still exports them. This module must not
import ``catalog`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError
from flowgate.delivery.gate.merge.branches.catalog_names import (
    _WORKTREE_REGISTRY_UNSET,
    _attempt_branch_names,
    _branch_context,
    _dedicated_tree_verdict,
    _meta_lock,
    _one_line,
    _registered_worktrees_for_delete,
    internal_slot_owner,
)

# The logger of ``catalog.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.branches.catalog")


def _invalidate_check_targets(project_id: str) -> None:
    try:
        from flowgate.delivery.gate.merge.finalize.target_view import invalidate_check_targets
        invalidate_check_targets(project_id)
    except Exception:  # noqa: BLE001 -- a cache mark never fails the branch operation
        _log.warning("check target cache invalidation failed for %s", project_id, exc_info=True)


def _worktree_delete_guard(
    base_root: Path,
    name: str,
    worktrees=_WORKTREE_REGISTRY_UNSET,
    project_id: Optional[str] = None,
) -> tuple[Optional[str], dict]:
    """With ``project_id``, the branch's own dedicated merge-target tree does not
    block when it is idle (free) or a closed attempt's leftover (stale): the delete
    removes it first. Any other worktree holding the branch blocks."""
    if worktrees is _WORKTREE_REGISTRY_UNSET:
        worktrees = _registered_worktrees_for_delete(base_root)
    if worktrees is None:
        return "branch_worktree_state_unknown", {}
    for row in worktrees:
        if row.get("branch") == name:
            if project_id is not None and _dedicated_tree_verdict(
                    project_id, name, row["path"]) in ("free", "stale"):
                continue
            return "branch_checked_out_in_worktree", {
                "worktree_prunable": bool(row.get("prunable")),
            }
    return None, {}


def _delete_guard(
    project_id: str,
    name: str,
    *,
    worktrees=_WORKTREE_REGISTRY_UNSET,
) -> tuple[Optional[str], dict]:
    from flowgate.delivery.gate.merge import review as _gs
    cfg, base_root, base_branch = _branch_context(project_id)
    if not _gs._ref_exists(base_root, f"refs/heads/{name}"):
        return "branch_not_found", {}
    if name == base_branch:
        return "branch_is_base", {}
    owner = internal_slot_owner(project_id, name)
    if owner is not None:
        return "branch_is_internal_slot", {"connected_group_id": owner.get("group_id")}
    from flowgate.delivery.gate.merge.finalize.target import GRAPH_ATTEMPT_BRANCH_PREFIX
    if name.startswith(GRAPH_ATTEMPT_BRANCH_PREFIX) and name in _attempt_branch_names(project_id):
        return "branch_is_internal_attempt", {}
    # the branch currently pinned as this project's merge-target
    # suggestion cannot be deleted out from under it — it must be retargeted
    # or cleared (mt.set_project_default_target) first, same as base/internal
    # slot above.
    if (cfg or {}).get("default_merge_target") == name:
        return "branch_is_default_merge_target", {}
    # a group's durable work base is re-read for the
    # whole group lifecycle (provisioning, retry, reprovision, reopen); deleting it
    # would strand that group, so it is protected until the group is discarded or deleted.
    from flowgate.infra.git.base.group_work import groups_pinning_work_base
    pinning = groups_pinning_work_base(project_id, name)
    if pinning:
        return "branch_is_group_work_base", {"connected_group_ids": pinning}

    # every open finalize attempt pins its target (base or not), and a
    # non-base attempt no longer shows up as the base checkout's blocking session —
    # scan all of them, plus the one session that holds the base checkout.
    from flowgate.delivery.gate.merge.finalize.target import open_merge_attempts
    sessions = list(open_merge_attempts(project_id))
    base_holder = _gs.open_merge_session_of_project(project_id)
    if base_holder is not None and all(
        s.get("merge_id") != base_holder.get("merge_id") for s in sessions
    ):
        sessions.append(base_holder)
    for session in sessions:
        group_id = session.get("group_id")
        state = _gs.db_git.get_state(group_id) if group_id else None
        context = _gs.db_git.session_context(session)
        target = context.get("target_branch")
        # an open ordinary branch merge pins BOTH its branches —
        # the target it will land on and the source it merges from.
        source = (context.get("branch_merge") or {}).get("source_branch")
        if (state or {}).get("branch") == name or target == name or source == name:
            details = {
                "blocking_group_id": group_id,
                "merge_id": session.get("merge_id"),
            }
            if _gs.db_git.is_branch_merge_session(session):
                details["blocking_owner_type"] = _gs.db_git.OWNER_BRANCH_MERGE
                details["role"] = "target" if target == name else "source"
            return "branch_in_use", details

    worktree_reason, worktree_details = _worktree_delete_guard(
        base_root, name, worktrees, project_id=project_id
    )
    if worktree_reason:
        return worktree_reason, worktree_details
    return None, {}


def check_branch_delete(project_id: str, name: str) -> Optional[str]:
    """Return the first non-destructive deletion guard code, or ``None``."""
    reason, _ = _delete_guard(project_id, name)
    return reason


_DELETE_ERRORS = {
    "branch_not_found": (404, "local branch was not found"),
    "branch_is_base": (409, "base branch cannot be deleted"),
    "branch_is_internal_attempt": (409, "Graph attempt branch cannot be deleted"),
    "branch_is_internal_slot": (409, "registered group worktree branch cannot be deleted"),
    "branch_is_default_merge_target": (
        409, "branch set as the current integration target cannot be deleted",
    ),
    "branch_is_group_work_base": (
        409, "branch is the work base of an active group and cannot be deleted",
    ),
    "branch_in_use": (409, "branch is in use by an open merge"),
    "branch_checked_out_in_worktree": (
        409, "branch is checked out by a linked Git worktree",
    ),
    "branch_worktree_state_unknown": (
        409, "Git worktree state could not be verified; branch deletion is blocked",
    ),
}


def _raise_delete_guard(reason: str, details: dict) -> None:
    status, message = _DELETE_ERRORS[reason]
    raise GitServiceError(status, reason, message, details or None)


def _unmerged_commits(base_root: Path, base_branch: str, name: str) -> tuple[list[dict], bool]:
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(
        ["log", "--format=%H%x1f%cI%x1f%s", f"{base_branch}..{name}"], cwd=base_root
    )
    if proc.returncode != 0:
        return [], False
    lines = [line for line in (proc.stdout or "").splitlines() if line]
    commits = []
    for line in lines[:20]:
        parts = line.split("\x1f", 2)
        if len(parts) == 3:
            commits.append({"sha": parts[0], "committed_at": parts[1], "subject": parts[2]})
    return commits, len(lines) > 20


def delete_branch(project_id: str, name: str) -> dict:
    """Delete one local, merged branch; the corresponding remote ref is untouched."""
    from flowgate.delivery.gate.merge import review as _gs
    _, base_root, base_branch = _branch_context(project_id)
    reason, details = _delete_guard(project_id, name)
    if reason:
        _raise_delete_guard(reason, details)

    with _meta_lock(project_id):
        reason, details = _delete_guard(project_id, name)
        if reason:
            _raise_delete_guard(reason, details)
        had_remote = _gs._ref_exists(base_root, f"refs/remotes/origin/{name}")
        _remove_dedicated_workspace(project_id, base_root, base_branch, name)
        proc = _gs._run_git(["branch", "-d", name], cwd=base_root)
        if proc.returncode != 0:
            diagnostic = _one_line(proc.stderr)
            # The project lock only serializes FlowGate operations. An external Git
            # process can attach the branch to a worktree after our locked preflight,
            # so re-probe Git's registry before flattening the refusal to a generic 500.
            worktree_reason, worktree_details = _worktree_delete_guard(base_root, name)
            if worktree_reason:
                _raise_delete_guard(worktree_reason, worktree_details)
            if "not fully merged" in (proc.stderr or "").lower():
                commits, truncated = _unmerged_commits(base_root, base_branch, name)
                raise GitServiceError(
                    409,
                    "branch_unmerged_commits",
                    "branch has commits that are not merged into the base branch",
                    {"commits": commits, "truncated": truncated},
                    diagnostic=diagnostic,
                )
            raise GitServiceError(
                500, "branch_delete_failed", "Git could not delete the branch",
                diagnostic=diagnostic,
            )
        return {
            "ok": True,
            "branch": name,
            "deleted": True,
            "remote_counterpart_remains": had_remote,
        }


def _merged_for_delete(base_root: Path, name: str) -> Optional[bool]:
    """What ``git branch -d`` will decide: is ``name`` merged into its upstream (when
    it has one) or else into the base checkout's HEAD. ``None`` = not provable."""
    from flowgate.delivery.gate.merge import review as _gs
    upstream = _gs._run_git(
        ["rev-parse", "--verify", "--quiet", f"refs/heads/{name}@{{upstream}}"], cwd=base_root
    )
    reference = (upstream.stdout or "").strip() if upstream.returncode == 0 else ""
    proc = _gs._run_git(
        ["merge-base", "--is-ancestor", f"refs/heads/{name}", reference or "HEAD"], cwd=base_root
    )
    if proc.returncode == 0:
        return True
    if proc.returncode == 1:
        return False
    return None


def _remove_dedicated_workspace(project_id: str, base_root: Path, base_branch: str, name: str) -> None:
    """Before ``git branch -d`` (under the lock, after every delete guard passed):
    remove the branch's dedicated merge-target folder when it is idle (free) or a
    closed attempt's leftover (stale). busy/mismatch is never touched (the guards
    already refused a busy one or a registered mismatched tree). An unmerged branch
    is refused here, before its folder is removed; the folder is never re-created
    after a later ``git branch -d`` refusal (the next merge makes it).

    The branch and its folder go away together: when the folder cannot be fully
    removed, or a folder that must not be touched (mismatch with no registered tree;
    busy is refused earlier as ``branch_in_use``) is still there, this raises
    ``branch_workspace_cleanup_failed`` and ``git branch -d`` is never run.

    The folder is the branch's source folder (``src_root``): only a provable dedicated
    worktree of the branch (or an empty folder) is removed. Anything else found there —
    an unregistered folder, a link, a worktree of another branch — is left with its
    content and the delete is refused with ``branch_workspace_path_conflict``."""
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    from flowgate.delivery.gate.merge.finalize.target_workspace import (
        _absent_or_emptied, _dedicated_tree, _remove_workspace,
    )
    wdir = merge_target.marker_dir(project_id, name)
    tree = merge_target.merge_tree_dir(project_id, name)
    resolved_tree = tree.resolve()
    registered = any(
        row.get("branch") == name and Path(row["path"]).resolve() == resolved_tree
        for row in (_registered_worktrees_for_delete(base_root) or [])
    )

    def on_disk() -> bool:
        return tree.exists() or tree.is_symlink() or wdir.exists()

    if not on_disk() and not registered:
        return
    if not _absent_or_emptied(tree) and not _dedicated_tree(tree, name, base_root):
        raise GitServiceError(
            409,
            "branch_workspace_path_conflict",
            "the branch's folder is not its dedicated worktree; it was left as it is and the branch was not deleted",
            {"reason": "not_dedicated_worktree"},
        )
    verdict, _ = merge_target.inspect_workspace(project_id, name)
    if verdict not in ("free", "stale"):
        if on_disk():
            _raise_workspace_cleanup_failed(name, verdict)
        return
    if _merged_for_delete(base_root, name) is False:
        commits, truncated = _unmerged_commits(base_root, base_branch, name)
        raise GitServiceError(
            409,
            "branch_unmerged_commits",
            "branch has commits that are not merged into the base branch",
            {"commits": commits, "truncated": truncated},
        )
    removed = _remove_workspace(wdir, base_root, tree=tree, branch=name)
    _invalidate_check_targets(project_id)
    if not removed or on_disk():
        _log.warning("dedicated worktree of branch %s was not fully removed: %s, %s", name, tree, wdir)
        _raise_workspace_cleanup_failed(name, verdict)


def _raise_workspace_cleanup_failed(name: str, verdict: str) -> None:
    """Refuse the delete while ``name``'s dedicated folder is still on disk: deleting
    the branch alone would leave the folder behind, and a later branch of the same
    name would then skip its dedicated worktree (the folder already exists)."""
    raise GitServiceError(
        409,
        "branch_workspace_cleanup_failed",
        "the branch's dedicated merge-target folder could not be removed; the branch was not deleted",
        {"workspace_verdict": verdict},
    )
