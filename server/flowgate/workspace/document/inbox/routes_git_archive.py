"""Reversible Git group archive of the inbound endpoint: the archive record, preserving a group under named
refs, restoring and purging it, and the finalize originals saved before the archive seam is installed.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel

from flowgate.workspace.project.repository import groups as db_groups
from flowgate.account.settings.repository import system_settings as db_settings
from flowgate.delivery.gate.merge import review as git_service
from flowgate.workspace.document.inbox.routes_git_archive_refs import (  # noqa: F401 - re-exported
    _archive_preserve_locked, _emit_git_archive_refresh, _GATE_ARCHIVE_LOG, _git_archive_error,
    _git_archive_existing_ref, _git_archive_key, _GIT_ARCHIVE_KEY_PREFIX, _git_archive_line_plan,
    _git_archive_line_refs, _git_archive_record, _git_archive_record_lines, _git_archive_ref_segment,
    _git_archive_run, _GIT_ARCHIVE_STATUSES, _project_git_archives, _require_git_archive_group_permission,
    _save_git_archive_record,
)


# ── Reversible Git group archive (MirageGlass sqyjx6bt v4) ──────
#
# This router is registered before the legacy Git router.  The compatibility
# seam below adds the approved seventh finalize result without duplicating the
# mature merge/push implementation: named refs preserve the branch and every
# uncommitted file, the group is hidden only after cleanup, and restore/purge
# remain explicit archive-only operations.


class GitArchiveBody(BaseModel):
    reason: Optional[str] = None


class GitArchiveRestoreBody(BaseModel):
    # a gate checkpoint of the group (``kind`` gate_checkpoint in the archive list);
    # without it the v0.1 group archive restore runs as before.
    archive_id: Optional[str] = None



def _archive_group_git(
    group_id: str,
    reason: Optional[str] = None,
    actor_user_id: Optional[str] = None,
    approval_context: Optional[Any] = None,
    *,
    require_finalize_choice: bool = True,
    flow_folders: bool = False,
) -> dict:
    """Pin branch/worktree state to named refs, then release and hide the slot.

    0669 unit 8b: a manual archive is an ``archive_preserve`` job (G + M, no project
    mutex); the approval-coupled one runs inline in the approval job with M from its
    context (``services/git/archive_publish.py``).

    ``require_finalize_choice=False`` is the Flow archive (``flow_archive.change``): the
    Flow's own ``archive_eligibility`` decided it may be archived, so a fresh request does
    not have to wait for a finalize choice (a Graph Flow's slot is usually ``none``).
    ``flow_folders=True`` (the Flow archive too) makes the job also delete what the slot
    release leaves of the Flow's folder (``flow_folders.remove``, under the job's M), so a
    job that waits for a lock finishes that part as well."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.delivery.gate.publish import archive as archive_publish

    group = db_groups.get_by_id(group_id)
    if group is None:
        _git_archive_error(404, "not_found", f"group '{group_id}' not found")
    project_id = group.get("project_id") or (group_id.split(".", 1)[0] if group_id else "")
    cfg = git_service.db_git.get_config(project_id)
    if cfg is None or not cfg.get("enabled"):
        _git_archive_error(
            409, "invalid_state",
            f"git integration is not enabled for project '{project_id}'",
        )
    borrowed_lock = approval_context is not None
    if approval_context is not None:
        git_service._validate_approval_context(
            approval_context, group_id, project_id
        )

    existing = _git_archive_record(group_id)
    state = git_service.db_git.get_state(group_id)
    if existing and existing.get("status") == "archived":
        if (
            state is not None and state.get("worktree_registered")
            and not borrowed_lock
        ):
            _git_archive_error(
                409,
                "archive_already_exists",
                f"group '{group_id}' already has a completed archive; "
                "restore or permanently delete it before archiving new work",
            )
        return {"ok": True, "result": {**existing, "idempotent": True}}
    if existing and existing.get("status") != "archiving":
        _git_archive_error(
            409,
            "invalid_state",
            f"archive for '{group_id}' has unsupported status "
            f"'{existing.get('status') or 'none'}'",
        )

    # A fresh request must be a real finalize choice.  An interrupted request
    # already has durable refs and resumes below without taking a second stash.
    if existing is None and require_finalize_choice:
        if borrowed_lock:
            current = (state or {}).get("status") or "none"
        else:
            finalized = _GIT_ARCHIVE_ORIGINAL_GET_FINALIZE(group_id)
            current = (finalized.get("state") or {}).get("status")
        allowed = (
            ("none", "awaiting_choice", "waiting")
            if borrowed_lock else ("awaiting_choice", "waiting")
        )
        if current not in allowed:
            _git_archive_error(
                409, "invalid_state",
                f"group '{group_id}' cannot be archived from git state '{current or 'none'}'",
            )

    payload = {"reason": reason, "actor_user_id": actor_user_id}
    if flow_folders:
        payload["flow_folders"] = True
    if borrowed_lock:
        step = archive_publish.inline_step(project_id, approval_context.job_ctx.lock_ctx)
        result, done_writes = _archive_preserve_locked(
            group_id, payload, step, borrowed=True,
        )
        if done_writes is not None:
            done_writes()
        return {"ok": True, "result": result}
    return {"ok": True, "result": archive_publish.request(
        archive_publish.PRESERVE, project_id, group_id, payload,
    )}



def _restore_group_git_archive(group_id: str, actor_user_id: Optional[str],
                               archive_id: Optional[str] = None) -> dict:
    """0669 unit 8b: an ``archive_restore`` job (G + M, no project mutex).

    With ``archive_id`` of a gate checkpoint, its non-consuming restore instead (the
    checkpoint and its refs stay; ``gate_decisions.checkpoints``)."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.delivery.gate.publish import archive as archive_publish

    if archive_id:
        from flowgate.delivery.gate.decisions.publish import checkpoints as gate_checkpoints
        return {"ok": True, "result": gate_checkpoints.restore(group_id, archive_id, actor_user_id)}

    record = _git_archive_record(group_id)
    if record is None or record.get("status") not in _GIT_ARCHIVE_STATUSES:
        _git_archive_error(404, "archive_not_found", f"archive for '{group_id}' not found")
    group = db_groups.get_by_id(group_id)
    if group is None:
        _git_archive_error(404, "not_found", f"group '{group_id}' not found")
    project_id = record.get("project_id") or group.get("project_id")
    cfg = git_service.db_git.get_config(project_id)
    if cfg is None or not cfg.get("enabled"):
        _git_archive_error(409, "invalid_state", "git integration is not enabled")
    return {"ok": True, "result": archive_publish.request(
        archive_publish.RESTORE, project_id, group_id, {"actor_user_id": actor_user_id},
    )}


def _archive_restore_locked(group_id: str, payload: dict, step: Any) -> tuple:
    """The archive_restore body under the Group's G: the work branch back at the archived
    head (refs_written, M), the worktree and the preserved changes (workspace_done), then
    the archive refs dropped (M). Returns (result, done_writes)."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.delivery.gate.publish import archive as archive_publish

    record = _git_archive_record(group_id)
    if record is None or record.get("status") not in _GIT_ARCHIVE_STATUSES:
        _git_archive_error(404, "archive_not_found", f"archive for '{group_id}' not found")
    group = db_groups.get_by_id(group_id)
    if group is None:
        _git_archive_error(404, "not_found", f"group '{group_id}' not found")
    project_id = record.get("project_id") or group.get("project_id")
    cfg = git_service.db_git.get_config(project_id) or {}
    state = git_service.db_git.get_state(group_id)
    project_name = git_service._project_name(project_id)
    if not project_name:
        _git_archive_error(404, "not_found", f"project '{project_id}' not found")
    base_branch = record.get("base_branch") or cfg.get("base_branch") or "main"
    base_root = git_service.src_root(project_name, base_branch)
    if not (base_root / ".git").exists():
        _git_archive_error(409, "invalid_state", "base checkout is not provisioned")

    branch = str(record.get("branch") or "").strip()
    head_ref = str(record.get("head_ref") or "").strip()
    stash_ref = str(record.get("stash_ref") or "").strip()
    branch_ref = f"refs/heads/{branch}"
    worktree_root = git_service.src_root(project_name, branch)
    line_refs = _git_archive_record_lines(record)
    # lines whose worktree held uncommitted work at archive time: their worktree comes back too
    line_works = [
        (item, git_service.src_root(project_name, item["branch"]))
        for item in line_refs if item.get("stash_ref")
    ]

    def drop_branch() -> None:
        with step.m():
            git_service._run_git(["update-ref", "-d", branch_ref], cwd=base_root)
            for item in line_refs:
                git_service._run_git(
                    ["update-ref", "-d", f"refs/heads/{item['branch']}", item["sha"]], cwd=base_root
                )

    def undo_workspace(roots: list) -> None:
        # Roll back only the worktrees created from immutable archive refs, then the branches.
        for root in roots:
            git_service._run_git(["reset", "--hard", "HEAD"], cwd=root)
            git_service._run_git(["clean", "-fd"], cwd=root)
            with step.m():
                git_service._run_git(
                    ["worktree", "remove", "--force", str(root)],
                    cwd=base_root,
                    timeout=git_service.GIT_WORKTREE_RM_TIMEOUT_SEC,
                )
        drop_branch()

    if not step.reached("workspace_done"):
        if not step.reached("refs_written"):
            if not branch or not head_ref or not git_service._ref_exists(base_root, head_ref):
                _git_archive_error(409, "archive_corrupt", "the archived branch ref is missing")
            if git_service._ref_exists(base_root, branch_ref):
                _git_archive_error(409, "restore_conflict", f"local branch '{branch}' already exists")
            for item in line_refs:
                if not git_service._ref_exists(base_root, item["ref"]):
                    _git_archive_error(409, "archive_corrupt", "an archived line branch ref is missing")
                current = _git_archive_existing_ref(base_root, f"refs/heads/{item['branch']}")
                if current is not None and current != item["sha"]:
                    _git_archive_error(
                        409, "restore_conflict", f"local branch '{item['branch']}' already exists",
                    )
            for item, line_root in line_works:
                if not git_service._ref_exists(base_root, item["stash_ref"]):
                    _git_archive_error(
                        409, "archive_corrupt", "an archived line worktree change ref is missing",
                    )
                if line_root.exists():
                    _git_archive_error(
                        409, "restore_conflict", f"worktree path already exists: {line_root}",
                    )
            if worktree_root.exists():
                _git_archive_error(
                    409, "restore_conflict", f"worktree path already exists: {worktree_root}",
                )
            head_sha = _git_archive_existing_ref(base_root, head_ref)
            step.phase("start", plan={
                "branch": branch, "head_sha": head_sha, "base_root": str(base_root),
                "worktree": str(worktree_root),
            })
            with step.m():
                # The line branches first (create-only; one already at its archived tip is
                # kept), so a retry after a failure here still finds the work branch absent.
                for item in line_refs:
                    line_ref = f"refs/heads/{item['branch']}"
                    if _git_archive_existing_ref(base_root, line_ref) == item["sha"]:
                        continue
                    _git_archive_run(
                        ["update-ref", line_ref, item["sha"], "0" * 40], cwd=base_root,
                        code="restore_failed",
                        message=f"could not recreate the archived line branch '{item['branch']}'",
                    )
                _git_archive_run(
                    ["update-ref", branch_ref, head_sha, "0" * 40], cwd=base_root,
                    code="restore_failed", message="could not recreate the archived branch",
                )
            step.phase("refs_written")
        else:
            # Resumed after the branch was recreated: it must still be ours.
            planned = step.plan().get("head_sha")
            if not planned or _git_archive_existing_ref(base_root, branch_ref) != planned:
                raise archive_publish.recovery("restore_branch_unexpected")
            if worktree_root.exists() or any(line_root.exists() for _item, line_root in line_works):
                raise archive_publish.recovery("restore_workspace_unsettled")

        with step.m():
            added = git_service._run_git(
                ["worktree", "add", str(worktree_root), branch], cwd=base_root
            )
        if added.returncode != 0:
            drop_branch()
            _git_archive_error(
                500, "restore_failed",
                f"could not recreate the worktree: {git_service._last_line(added.stderr)}",
            )

        if stash_ref:
            applied = git_service._run_git(
                ["stash", "apply", "--index", stash_ref], cwd=worktree_root
            )
            if applied.returncode != 0:
                undo_workspace([worktree_root])
                _git_archive_error(
                    409, "restore_conflict",
                    "the archived working changes could not be applied; the archive is intact",
                    details={"git": git_service._last_line(applied.stderr)},
                )

        # The line worktrees that held uncommitted work, on their recreated branches, and
        # that work applied (a line without such work gets its worktree when a card uses it).
        created = [worktree_root]
        for item, line_root in line_works:
            with step.m():
                added = git_service._run_git(
                    ["worktree", "add", str(line_root), item["branch"]], cwd=base_root
                )
            if added.returncode != 0:
                undo_workspace(created)
                _git_archive_error(
                    500, "restore_failed",
                    f"could not recreate the worktree of line branch '{item['branch']}': "
                    f"{git_service._last_line(added.stderr)}",
                )
            created.append(line_root)
            applied = git_service._run_git(
                ["stash", "apply", "--index", item["stash_ref"]], cwd=line_root
            )
            if applied.returncode != 0:
                undo_workspace(created)
                _git_archive_error(
                    409, "restore_conflict",
                    f"the archived changes of line branch '{item['branch']}' could not be "
                    "applied; the archive is intact",
                    details={"git": git_service._last_line(applied.stderr)},
                )
        step.phase("workspace_done")

    with step.m():
        if head_ref:
            git_service._run_git(["update-ref", "-d", head_ref], cwd=base_root)
        if stash_ref:
            git_service._run_git(["update-ref", "-d", stash_ref], cwd=base_root)
        for item in line_refs:
            git_service._run_git(["update-ref", "-d", item["ref"]], cwd=base_root)
            if item.get("stash_ref"):
                git_service._run_git(["update-ref", "-d", item["stash_ref"]], cwd=base_root)

    restored_status = (
        record.get("git_status")
        or (state or {}).get("status")
        or "awaiting_choice"
    )

    def done_writes() -> None:
        git_service.db_git.register_worktree(group_id, project_id, branch)
        git_service.db_git.set_status(group_id, restored_status)
        # Backward compatibility for archives created before group soft deletion
        # was removed: restoring an old record also repairs its tree membership.
        db_groups.update(group_id, {"deleted_at": None})
        db_settings.delete(_git_archive_key(group_id))

    return {
        "group_id": group_id,
        "status": "restored",
        "branch": record.get("branch"),
        "head_sha": record.get("head_sha"),
        "changed_file_count": record.get("changed_file_count", 0),
    }, done_writes


def _purge_group_git_archive(group_id: str, actor_user_id: Optional[str]) -> dict:
    """0669 unit 8b: an ``archive_purge`` job (M only, no project mutex)."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.delivery.gate.publish import archive as archive_publish

    record = _git_archive_record(group_id)
    if record is None or record.get("status") != "archived":
        _git_archive_error(404, "archive_not_found", f"archive for '{group_id}' not found")
    group = db_groups.get_by_id(group_id)
    if group is None:
        _git_archive_error(
            409, "invalid_state", "the archived group no longer exists",
        )
    project_id = record.get("project_id") or group.get("project_id")
    state = git_service.db_git.get_state(group_id)
    if state is not None and state.get("worktree_registered"):
        _git_archive_error(409, "invalid_state", "an active group worktree cannot be purged")
    return {"ok": True, "result": archive_publish.request(
        archive_publish.PURGE, project_id, group_id, {"actor_user_id": actor_user_id},
    )}


def _archive_purge_locked(group_id: str, payload: dict, step: Any) -> tuple:
    """The archive_purge body: the archive refs deleted under M (refs_written), no
    workspace, the record dropped in the terminal transaction."""
    from flowgate.delivery.gate.merge import review as git_service

    record = _git_archive_record(group_id)
    if record is None or record.get("status") != "archived":
        _git_archive_error(404, "archive_not_found", f"archive for '{group_id}' not found")
    group = db_groups.get_by_id(group_id)
    if group is None:
        _git_archive_error(
            409, "invalid_state", "the archived group no longer exists",
        )
    project_id = record.get("project_id") or group.get("project_id")
    state = git_service.db_git.get_state(group_id)
    if state is not None and state.get("worktree_registered"):
        _git_archive_error(409, "invalid_state", "an active group worktree cannot be purged")
    project_name = git_service._project_name(project_id)
    cfg = git_service.db_git.get_config(project_id)
    base_branch = record.get("base_branch") or (cfg or {}).get("base_branch") or "main"
    base_root = git_service.src_root(project_name, base_branch) if project_name else None
    if base_root is None or not (base_root / ".git").exists():
        _git_archive_error(409, "invalid_state", "base checkout is not provisioned")
    refs = [str(r) for r in (record.get("stash_ref"), record.get("head_ref")) if r]
    for item in _git_archive_record_lines(record):
        refs += [item["ref"]] + ([item["stash_ref"]] if item.get("stash_ref") else [])
    if not step.reached("refs_written"):
        step.phase("start", plan={"refs": refs, "base_root": str(base_root)})
        with step.m():
            for ref_name in refs:
                deleted = git_service._run_git(
                    ["update-ref", "-d", ref_name], cwd=base_root
                )
                if deleted.returncode != 0:
                    _git_archive_error(
                        500, "purge_failed", f"could not remove archive ref '{ref_name}'",
                    )
        step.phase("refs_written")
    if not step.reached("workspace_done"):
        step.phase("workspace_done")

    def done_writes() -> None:
        db_settings.delete(_git_archive_key(group_id))

    return {
        "group_id": group_id,
        "status": "purged",
        "purged_by": payload.get("actor_user_id"),
    }, done_writes


from flowgate.delivery.gate.merge import review as _git_archive_service

# Re-import/reload safe: once installed, recover the true originals saved on the
# service module instead of treating our wrappers as their own delegates.
_GIT_ARCHIVE_ORIGINAL_FINALIZE = getattr(
    _git_archive_service,
    "_flowgate_git_archive_original_finalize",
    _git_archive_service.finalize,
)
_GIT_ARCHIVE_ORIGINAL_GET_FINALIZE = getattr(
    _git_archive_service,
    "_flowgate_git_archive_original_get_finalize",
    _git_archive_service.get_finalize_state,
)
_GIT_ARCHIVE_ORIGINAL_PRECHECK = getattr(
    _git_archive_service,
    "_flowgate_git_archive_original_precheck",
    _git_archive_service.precheck_approve_git_action,
)
_GIT_ARCHIVE_ORIGINAL_COMPLETE = getattr(
    _git_archive_service,
    "_flowgate_git_archive_original_complete",
    _git_archive_service.complete_approve_git_action,
)
