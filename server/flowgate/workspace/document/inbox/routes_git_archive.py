"""Reversible Git group archive of the inbound endpoint: the archive record, preserving a group under named
refs, restoring and purging it, and the finalize originals saved before the archive seam is installed.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import json
import logging
import pathlib
import re
from typing import Any, Optional

from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flowgate.workspace.project.repository import groups as db_groups
from flowgate.account.settings.repository import system_settings as db_settings
from flowgate.infra.db.connection import now_iso
from flowgate.account.identity.rbac.decorators import _has_permission
from flowgate.delivery.gate.merge import review as git_service


# ── Reversible Git group archive (MirageGlass sqyjx6bt v4) ──────
#
# This router is registered before the legacy Git router.  The compatibility
# seam below adds the approved seventh finalize result without duplicating the
# mature merge/push implementation: named refs preserve the branch and every
# uncommitted file, the group is hidden only after cleanup, and restore/purge
# remain explicit archive-only operations.

_GIT_ARCHIVE_KEY_PREFIX = "git.archive."
_GIT_ARCHIVE_STATUSES = {"archiving", "archived"}


class GitArchiveBody(BaseModel):
    reason: Optional[str] = None


class GitArchiveRestoreBody(BaseModel):
    # a gate checkpoint of the group (``kind`` gate_checkpoint in the archive list);
    # without it the v0.1 group archive restore runs as before.
    archive_id: Optional[str] = None


def _git_archive_key(group_id: str) -> str:
    return f"{_GIT_ARCHIVE_KEY_PREFIX}{group_id}"


def _git_archive_ref_segment(group_id: str) -> str:
    # Refs live in the project-wide base checkout, so the terminal number alone
    # is not unique (default.0001 and fileforge.0001 would overwrite each other).
    # Drop only the project prefix and retain module + group number.
    parts = (group_id or "").split(".")
    group_segment = "_".join(parts[1:] if len(parts) > 1 else parts)
    segment = re.sub(r"[^A-Za-z0-9._-]+", "_", group_segment).strip(".")
    while ".." in segment:
        segment = segment.replace("..", "._.")
    return segment.replace("@{", "_")


def _git_archive_record(group_id: str) -> Optional[dict]:
    raw = db_settings.get_value(_git_archive_key(group_id))
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("group_id") != group_id:
        return None
    return record


def _save_git_archive_record(record: dict, actor_user_id: Optional[str]) -> None:
    db_settings.set_value(
        _git_archive_key(record["group_id"]),
        json.dumps(record, ensure_ascii=False, separators=(",", ":")),
        value_type="json",
        description="FlowGate reversible Git group archive",
        updated_by=actor_user_id,
    )


def _project_git_archives(project_id: str) -> list[dict]:
    items: list[dict] = []
    for row in db_settings.list_settings():
        if not str(row.get("setting_key") or "").startswith(_GIT_ARCHIVE_KEY_PREFIX):
            continue
        try:
            record = json.loads(row.get("setting_value") or "")
        except (TypeError, ValueError):
            continue
        if (
            not isinstance(record, dict)
            or record.get("project_id") != project_id
            or record.get("status") not in _GIT_ARCHIVE_STATUSES
        ):
            continue
        group = db_groups.get_by_id(record.get("group_id") or "")
        enriched = dict(record)
        enriched["title"] = (group or {}).get("title") or record.get("group_id")
        enriched.setdefault("kind", "group_archive")
        enriched.setdefault("consumable", True)
        items.append(enriched)
    # the gate checkpoints - one per confirm round, never consumed - are
    # listed beside the group archives and told apart by ``kind`` (``gate_checkpoint``).
    try:
        from flowgate.delivery.gate.decisions.publish import checkpoints as gate_checkpoints
        items.extend(gate_checkpoints.list_for_project(project_id))
    except Exception:  # noqa: BLE001 — the v0.1 list never fails for the gate rows
        _GATE_ARCHIVE_LOG.warning("gate checkpoints could not be listed for %s", project_id, exc_info=True)
    items.sort(key=lambda item: item.get("archived_at") or "", reverse=True)
    return items


# The logger keeps the name it had in routes.py.
_GATE_ARCHIVE_LOG = logging.getLogger("flowgate.workspace.document.inbox.routes.gate_checkpoints")


def _git_archive_error(
    status: int, code: str, message: str, details: Optional[dict] = None
):
    from flowgate.delivery.gate.merge.review import GitServiceError

    raise GitServiceError(status, code, message, details=details)


def _require_git_archive_group_permission(
    user: dict, group_id: str, permission: str
) -> Optional[JSONResponse]:
    project_id = (group_id or "").split(".", 1)[0]
    if _has_permission(user, permission, project_id):
        return None
    return JSONResponse(
        status_code=403,
        content={"ok": False, "error": {"code": "forbidden", "message": "Forbidden"}},
    )


def _git_archive_run(
    args: list[str], *, cwd: pathlib.Path, code: str, message: str
):
    from flowgate.delivery.gate.merge import review as git_service

    proc = git_service._run_git(args, cwd=cwd)
    if proc.returncode != 0:
        _git_archive_error(
            500, code, f"{message}: {git_service._last_line(proc.stderr)}"
        )
    return proc


def _git_archive_existing_ref(base_root: pathlib.Path, ref_name: str) -> Optional[str]:
    """Return an existing partial-archive ref without treating it as foreign data."""
    from flowgate.delivery.gate.merge import review as git_service

    proc = git_service._run_git(
        ["show-ref", "--verify", "--quiet", ref_name], cwd=base_root
    )
    if proc.returncode == 1:
        return None
    if proc.returncode != 0:
        _git_archive_error(
            500,
            "archive_ref_failed",
            f"could not validate archive ref '{ref_name}': "
            f"{git_service._last_line(proc.stderr)}",
        )
    resolved = _git_archive_run(
        ["rev-parse", "--verify", ref_name],
        cwd=base_root,
        code="archive_ref_failed",
        message=f"could not resolve partial archive ref '{ref_name}'",
    )
    return (resolved.stdout or "").strip() or None


def _emit_git_archive_refresh(project_id: str, group_id: str, operation: str) -> None:
    """Best-effort convergence for group tree, Git slot list, and open tabs."""
    try:
        from flowgate.infra.events.event_types import EventType
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )

        broadcast_event_threadsafe(FlowEvent(
            event_type=EventType.GROUP_VIEW_REFRESH,
            payload={
                "group_id": group_id,
                "reason": f"group_git_archive_{operation}",
            },
            audience="*",
            project=project_id,
            group_id=group_id,
            doc_id=None,
        ))
    except Exception:
        pass
    try:
        from flowgate.delivery.gate.merge import review as git_service

        git_service._emit_pending_changed(project_id, group_id, "none")
    except Exception:
        pass


def _archive_group_git(
    group_id: str,
    reason: Optional[str] = None,
    actor_user_id: Optional[str] = None,
    approval_context: Optional[Any] = None,
) -> dict:
    """Pin branch/worktree state to named refs, then release and hide the slot.

    0669 unit 8b: a manual archive is an ``archive_preserve`` job (G + M, no project
    mutex); the approval-coupled one runs inline in the approval job with M from its
    context (``services/git/archive_publish.py``)."""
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
    if existing is None:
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


def _archive_preserve_locked(
    group_id: str, payload: dict, step: Any, *, borrowed: bool = False,
) -> tuple:
    """The archive_preserve body, under the Group's G (job) or inside the approval job
    (``borrowed``). Returns (result, done_writes) -- done_writes runs in the job's
    terminal transaction."""
    from flowgate.delivery.gate.merge import review as git_service

    reason = payload.get("reason")
    actor_user_id = payload.get("actor_user_id")
    group = db_groups.get_by_id(group_id)
    if group is None:
        _git_archive_error(404, "not_found", f"group '{group_id}' not found")
    project_id = group.get("project_id") or group_id.split(".", 1)[0]
    cfg = git_service.db_git.get_config(project_id) or {}
    record = _git_archive_record(group_id)
    state = git_service.db_git.get_state(group_id)
    if record and record.get("status") == "archived":
        if state is not None and state.get("worktree_registered") and not borrowed:
            _git_archive_error(
                409,
                "archive_already_exists",
                f"group '{group_id}' already has a completed archive; "
                "restore or permanently delete it before archiving new work",
            )
        return {**record, "idempotent": True}, None
    if record and record.get("status") != "archiving":
        _git_archive_error(
            409,
            "invalid_state",
            f"archive for '{group_id}' has unsupported status "
            f"'{record.get('status') or 'none'}'",
        )
    if record is None:
        if state is None or not state.get("worktree_registered"):
            _git_archive_error(
                409, "invalid_state",
                f"Git integration is not active for group '{group_id}'",
            )
        base_root, branch, head_sha = git_service.resolve_group_ref(project_id, group_id)
        worktree_root, root_reason = git_service.effective_src_root_ex(project_id, group_id)
        if worktree_root is None:
            _git_archive_error(
                409, "invalid_state",
                f"group worktree is unavailable ({root_reason})",
            )

        ref_segment = _git_archive_ref_segment(group_id)
        head_ref = f"refs/flowgate/archive/{ref_segment}/head"
        stash_ref = f"refs/flowgate/archive/{ref_segment}/stash"
        step.phase("start", plan={
            "branch": branch, "head_sha": head_sha, "head_ref": head_ref,
            "stash_ref": stash_ref, "base_root": str(base_root),
        })
        # refs/stash is one stack for every worktree of the shared gitdir: the whole
        # stash push / pin / drop sequence runs under M (0669 unit 8b).
        with step.m():
            # A module-qualified ref with no archive record can only be this
            # group's interrupted transaction.  Re-pin head to the current
            # branch and carry a completed partial stash forward instead of
            # permanently blocking the group or deleting preserved bytes.
            partial_stash_sha = _git_archive_existing_ref(base_root, stash_ref)
            _git_archive_run(
                ["update-ref", head_ref, head_sha], cwd=base_root,
                code="archive_ref_failed", message="could not preserve the group branch",
            )

            status_proc = _git_archive_run(
                ["status", "--porcelain=v1", "-z"], cwd=worktree_root,
                code="archive_status_failed", message="could not inspect the group worktree",
            )
            changed_entries = [
                item for item in (status_proc.stdout or "").split("\0") if item
            ]
            stash_sha: Optional[str] = partial_stash_sha
            if partial_stash_sha and changed_entries:
                _git_archive_error(
                    409,
                    "archive_retry_conflict",
                    "a partial archive stash and newer worktree changes both exist; "
                    "commit or otherwise clear the newer changes before retrying",
                )
            if changed_entries:
                _git_archive_run(
                    [
                        "stash", "push", "--include-untracked",
                        "--message", f"flowgate archive {group_id}",
                    ],
                    cwd=worktree_root,
                    code="archive_snapshot_failed",
                    message="could not preserve uncommitted changes",
                )
                stash_proc = _git_archive_run(
                    ["rev-parse", "--verify", "refs/stash"], cwd=base_root,
                    code="archive_snapshot_failed",
                    message="could not resolve the preserved changes",
                )
                stash_sha = (stash_proc.stdout or "").strip()
                _git_archive_run(
                    ["update-ref", stash_ref, stash_sha], cwd=base_root,
                    code="archive_ref_failed", message="could not pin the preserved changes",
                )
                _git_archive_run(
                    ["stash", "drop", "stash@{0}"], cwd=base_root,
                    code="archive_snapshot_failed",
                    message="could not release the temporary stash entry",
                )

        # ``base_branch`` stays the project base: restore/purge use it to locate
        # the shared base checkout.  The metadata base is the group's recorded
        # scope floor -- measuring against the project base
        # counted a non-base work branch's whole history as this group's commits.
        base_branch = (cfg.get("base_branch") or "main").strip() or "main"
        work_base_ref = None
        work_base_error = None
        base_sha = None
        commit_count = None
        try:
            floor = git_service.resolve_scope_floor(
                project_id, group_id, base_root, state=state, config=cfg,
                head=f"refs/heads/{branch}",
            )
            base_sha = floor["floor_sha"]
            work_base_ref = floor["work_base_ref"]
        except git_service.GitServiceError as exc:
            work_base_ref = git_service.resolve_group_work_base_ref(project_id, group_id)
            work_base_error = exc.code
        if base_sha:
            commits_proc = git_service._run_git(
                ["rev-list", "--count", f"{base_sha}..refs/heads/{branch}"], cwd=base_root
            )
            try:
                commit_count = int((commits_proc.stdout or "0").strip())
            except ValueError:
                commit_count = None

        record = {
            "status": "archiving",
            "project_id": project_id,
            "group_id": group_id,
            "branch": branch,
            "git_status": state.get("status") or "awaiting_choice",
            "base_branch": base_branch,
            "work_base_ref": work_base_ref,
            "work_base_error": work_base_error,
            "reason": re.sub(r"\s+", " ", reason or "").strip()[:500] or None,
            "actor_user_id": actor_user_id,
            "archived_at": now_iso(),
            "base_sha": base_sha,
            "head_sha": head_sha,
            "stash_sha": stash_sha,
            "head_ref": head_ref,
            "stash_ref": stash_ref if stash_sha else None,
            "commit_count": commit_count,
            "changed_file_count": len(changed_entries),
        }
        _save_git_archive_record(record, actor_user_id)
        step.phase("refs_written", refs={head_ref: head_sha, stash_ref: stash_sha})

    # Existing cleanup handles live, missing, and half-removed worktrees.  It
    # is safe to force-discard because the named refs now own every byte.
    # Approval-coupled archive keeps its slot until the AC/root commit.
    if not borrowed:
        state = git_service.db_git.get_state(group_id)
        if state is not None and state.get("worktree_registered"):
            # worktree remove + branch delete: shared gitdir metadata, under M.
            with step.m():
                released = git_service._cleanup_group_slot(
                    project_id, group_id, force_discard=True
                )
            if not released:
                _git_archive_error(
                    500, "archive_cleanup_failed",
                    "the archive refs are safe, but the worktree could not be released; retry",
                )
        step.phase("workspace_done")

    # Do not soft-delete the group row. The document tree fetches project
    # documents independently of active groups, so deleting only the group
    # turned every retained document into a visible "Uncategorized" orphan.
    # Final-approved groups already use the explorer's normal hidden toggle;
    # the archive record and inactive Git slot are the archive source of truth.
    record = {**record, "status": "archived"}

    def done_writes() -> None:
        # Manual archive preserves the existing immediate teardown and neutral status.
        if not borrowed and git_service.db_git.get_state(group_id) is not None:
            git_service.db_git.set_status(group_id, "none")
        _save_git_archive_record(record, actor_user_id)

    return record, done_writes


def _restore_group_git_archive(group_id: str, actor_user_id: Optional[str],
                               archive_id: Optional[str] = None) -> dict:
    """0669 unit 8b: an ``archive_restore`` job (G + M, no project mutex).

    flowgate.v02.0085 T#3 rework: with ``archive_id`` of a gate checkpoint, its non-consuming restore instead (the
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

    def drop_branch() -> None:
        with step.m():
            git_service._run_git(["update-ref", "-d", branch_ref], cwd=base_root)

    if not step.reached("workspace_done"):
        if not step.reached("refs_written"):
            if not branch or not head_ref or not git_service._ref_exists(base_root, head_ref):
                _git_archive_error(409, "archive_corrupt", "the archived branch ref is missing")
            if git_service._ref_exists(base_root, branch_ref):
                _git_archive_error(409, "restore_conflict", f"local branch '{branch}' already exists")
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
            if worktree_root.exists():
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
                # Roll back only the worktree created from immutable archive refs.
                git_service._run_git(["reset", "--hard", "HEAD"], cwd=worktree_root)
                git_service._run_git(["clean", "-fd"], cwd=worktree_root)
                with step.m():
                    git_service._run_git(
                        ["worktree", "remove", "--force", str(worktree_root)],
                        cwd=base_root,
                        timeout=git_service.GIT_WORKTREE_RM_TIMEOUT_SEC,
                    )
                drop_branch()
                _git_archive_error(
                    409, "restore_conflict",
                    "the archived working changes could not be applied; the archive is intact",
                    details={"git": git_service._last_line(applied.stderr)},
                )
        step.phase("workspace_done")

    with step.m():
        if head_ref:
            git_service._run_git(["update-ref", "-d", head_ref], cwd=base_root)
        if stash_ref:
            git_service._run_git(["update-ref", "-d", stash_ref], cwd=base_root)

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
