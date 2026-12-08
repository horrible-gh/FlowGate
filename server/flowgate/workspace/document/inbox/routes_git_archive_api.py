"""Git group archive routes of the inbound endpoint and the finalize seam that adds the archive result to the
shared Git approval service.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import Depends

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.rbac.decorators import require_permission
from flowgate.delivery.gate.merge import review as git_service

from flowgate.workspace.document.inbox.routes_common import router
from flowgate.workspace.document.inbox.routes_git_archive import (
    _archive_group_git, _emit_git_archive_refresh, _GIT_ARCHIVE_ORIGINAL_COMPLETE, _GIT_ARCHIVE_ORIGINAL_FINALIZE,
    _GIT_ARCHIVE_ORIGINAL_GET_FINALIZE, _GIT_ARCHIVE_ORIGINAL_PRECHECK, _git_archive_ref_segment,
    _git_archive_service, _project_git_archives, _purge_group_git_archive, _require_git_archive_group_permission,
    _restore_group_git_archive, GitArchiveBody, GitArchiveRestoreBody,
)


@router.get("/projects/{project_id}/git/archives")
def list_git_archives(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    items = _project_git_archives(project_id)
    return {"ok": True, "items": items, "count": len(items)}


@router.post("/groups/{group_id}/git/archive")
def archive_group_git(
    group_id: str,
    body: Optional[GitArchiveBody] = None,
    user=Depends(get_current_user),
):
    denied = _require_git_archive_group_permission(user, group_id, "project.settings.edit")
    if denied is not None:
        return denied
    return _archive_group_git(
        group_id,
        reason=body.reason if body else None,
        actor_user_id=user.get("user_id"),
    )


@router.post("/groups/{group_id}/git/archive/restore")
def restore_group_git_archive(
    group_id: str,
    body: Optional[GitArchiveRestoreBody] = None,
    user=Depends(get_current_user),
):
    denied = _require_git_archive_group_permission(user, group_id, "project.settings.edit")
    if denied is not None:
        return denied
    return _restore_group_git_archive(
        group_id, user.get("user_id"), archive_id=body.archive_id if body else None,
    )


@router.delete("/groups/{group_id}/git/archive")
def purge_group_git_archive(group_id: str, user=Depends(get_current_user)):
    denied = _require_git_archive_group_permission(user, group_id, "project.settings.edit")
    if denied is not None:
        return denied
    return _purge_group_git_archive(group_id, user.get("user_id"))


def _git_finalize_state_with_archive(
    group_id: str, *, preview_ac: bool = False
) -> dict:
    """Publish archive beside, never inside, the approved two-axis control.

    MirageGlass sqyjx6bt v4 keeps ``stash`` outside scope×push because it is not
    a Git transmission result. The client receives a separate action plus the
    small preservation preview needed by the amber keep zone.
    """
    result = _GIT_ARCHIVE_ORIGINAL_GET_FINALIZE(group_id, preview_ac=preview_ac)
    state = result.get("state") if isinstance(result, dict) else None
    axes = state.get("action_axes") if isinstance(state, dict) else None
    if isinstance(axes, dict):
        project_id = (group_id or "").split(".", 1)[0]
        state["archive_action"] = "stash"
        state["archive_count"] = len(_project_git_archives(project_id))
        preview = {
            "commit_count": max(int(state.get("ahead_count") or 0), 0),
            "changed_file_count": 0,
            "head_ref": (
                f"refs/flowgate/archive/"
                f"{_git_archive_ref_segment(group_id)}/head"
            ),
        }
        try:
            from flowgate.delivery.gate.merge import review as git_service

            worktree_root, _ = git_service.effective_src_root_ex(
                project_id, group_id
            )
            if worktree_root is not None:
                proc = git_service._run_git(
                    ["status", "--porcelain=v1", "-z"], cwd=worktree_root
                )
                if proc.returncode == 0:
                    preview["changed_file_count"] = len([
                        entry
                        for entry in (proc.stdout or "").split("\0")
                        if entry
                    ])
        except Exception:
            # Preview is advisory. The archive transaction performs its own
            # authoritative status/ref validation under its own job locks.
            pass
        state["archive_preview"] = preview
    return result


def _git_finalize_with_archive(
    group_id: str,
    action: Optional[str],
    commit_message: Optional[str] = None,
    *,
    approval_context: Optional[Any] = None,
    target_branch: Optional[str] = None,
    job_holder: Optional[str] = None,
) -> dict:
    if action == "stash":
        # Direct API callers may use commit_message as the optional archive reason.
        outcome = _archive_group_git(
            group_id,
            reason=commit_message,
            actor_user_id=(
                approval_context.actor_user_id if approval_context is not None else None
            ),
            approval_context=approval_context,
        )
        if approval_context is not None:
            archive = outcome.get("result") or {}
            intent = _git_archive_service.approval_intent.build_intent(
                approval_intent_id=approval_context.approval_intent_id,
                group_id=group_id,
                ac_doc_id=approval_context.doc_id,
                requested_by=approval_context.actor_user_id,
                git_action="stash",
            )
            _git_archive_service.approval_intent.record_clean_retry(
                group_id=group_id,
                intent=intent,
                terminal_status="stashed",
                merge_commit=None,
            )
            return {"ok": True, "result": {
                "action": "stash",
                "status": "stashed",
                "merge_commit": None,
                "pushed": False,
                "merge_id": None,
                "conflict_files": [],
                "archive": archive,
                "terminal_retry": bool(archive.get("idempotent")),
            }}
        return outcome
    kwargs: dict = {"approval_context": approval_context}
    if target_branch is not None:
        # the finalize target carrier must survive this seam.
        kwargs["target_branch"] = target_branch
    if job_holder is not None:
        # unit 9a: a manual finalize runs as a base_publish job whose id the attempt
        # records as its holder; this wrapper replaces git_service.finalize at startup, so
        # it has to pass the job through (the job calls finalize with ``job_holder``).
        kwargs["job_holder"] = job_holder
    return _GIT_ARCHIVE_ORIGINAL_FINALIZE(group_id, action, commit_message, **kwargs)


def _complete_approve_git_action_with_archive(
    group_id: str,
    git_action: str,
    outcome: dict,
    *,
    approved: bool,
) -> None:
    if git_action != "stash":
        _GIT_ARCHIVE_ORIGINAL_COMPLETE(
            group_id, git_action, outcome, approved=approved
        )
        return
    from flowgate.delivery.gate.merge import review as git_service

    try:
        project_id = git_service._project_of_group(group_id)
        if approved:
            state = git_service.db_git.get_state(group_id)
            if state is not None and state.get("worktree_registered"):
                git_service._cleanup_group_slot(
                    project_id, group_id, force_discard=True
                )
            if git_service.db_git.get_state(group_id) is not None:
                git_service.db_git.set_status(group_id, "none")
            _emit_git_archive_refresh(project_id, group_id, "archived")
        else:
            git_service._emit("git_finalize_done", project_id, group_id, {
                "project": project_id,
                "group_id": group_id,
                "action": "stash",
                "status": "stashed",
                "approval": {
                    "approved": False,
                    "document_status": "pending_review",
                    "root_status": "wf_in_progress",
                    "stage": "approval_commit",
                    "deferred": False,
                },
            })
    except Exception:
        pass


def _precheck_approve_git_action_with_archive(doc: Optional[dict], git_action: str) -> str:
    if git_action != "stash":
        return _GIT_ARCHIVE_ORIGINAL_PRECHECK(doc, git_action)
    from flowgate.delivery.gate.merge import review as git_service

    invalid = git_service.GitServiceError(
        422, "invalid_request",
        "git_action is only accepted on AC documents of a git-active group",
    )
    doc = doc or {}
    if doc.get("type_code") != "AC":
        raise invalid
    group_id = doc.get("group_id") or ""
    project_id = (group_id or "").split(".", 1)[0]
    cfg = git_service.db_git.get_config(project_id)
    state = git_service.db_git.get_state(group_id)
    if (
        cfg is None or not cfg.get("enabled")
        or state is None or not state.get("worktree_registered")
    ):
        raise invalid
    return group_id


def _install_git_archive_finalize_extension() -> None:
    """Install once at the shared service seam used by Git and AC approval routes."""
    from flowgate.delivery.gate.merge import review as git_service

    if getattr(git_service, "_flowgate_git_archive_installed", False):
        # Development reloads create fresh wrapper function objects while the
        # service module survives. Rebind those wrappers, but keep the saved true
        # originals, so neither stale code nor wrapper-to-wrapper recursion remains.
        git_service.finalize = _git_finalize_with_archive
        git_service.get_finalize_state = _git_finalize_state_with_archive
        git_service.precheck_approve_git_action = _precheck_approve_git_action_with_archive
        git_service.complete_approve_git_action = _complete_approve_git_action_with_archive
        return
    git_service._flowgate_git_archive_installed = True
    git_service._flowgate_git_archive_original_finalize = git_service.finalize
    git_service._flowgate_git_archive_original_get_finalize = git_service.get_finalize_state
    git_service._flowgate_git_archive_original_precheck = git_service.precheck_approve_git_action
    git_service._flowgate_git_archive_original_complete = git_service.complete_approve_git_action
    git_service.finalize = _git_finalize_with_archive
    git_service.get_finalize_state = _git_finalize_state_with_archive
    git_service.precheck_approve_git_action = _precheck_approve_git_action_with_archive
    git_service.complete_approve_git_action = _complete_approve_git_action_with_archive


_install_git_archive_finalize_extension()
