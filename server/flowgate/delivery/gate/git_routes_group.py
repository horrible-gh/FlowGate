"""Git integration API: group branch explorer, finalize, work-base and unmerge routes.

Split out of git_routes; the route paths and registration order are unchanged.
"""
from __future__ import annotations

from fastapi import Depends
from fastapi.responses import Response
from pydantic import BaseModel

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.rbac.decorators import require_permission
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.review import review_package as review_package_service
from flowgate.delivery.gate.merge.review import GitServiceError
from flowgate.delivery.gate.merge.finalize import target as git_merge_target

from flowgate.delivery.gate.git_routes_common import _check_group_permission, _error_response, _guard, router


# ── Group branch file explorer: checkout-free tree/blob ─────────

@router.get("/projects/{project_id}/git/groups/{group_id}/tree")
def get_group_branch_tree(
    project_id: str,
    group_id: str,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Recursive group tree plus one group-scoped TR2 managed-path snapshot."""
    try:
        result = git_service.read_group_tree(project_id, group_id)
        if result.get("ok") and isinstance(result.get("data"), dict):
            # One authoritative group query per tree response; never one DB lookup per node.
            # Ownership is scoped by (group_id, normalized source-relative path), so base
            # and ordinary local-branch tree APIs deliberately carry no managed set.
            from flowgate.delivery.report.tr2 import file_policy as tr2_file_policy
            result["data"]["tr2_managed_paths"] = sorted(
                tr2_file_policy.managed_paths(group_id),
                key=lambda value: value.encode("utf-8"),
            )
        return result
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/groups/{group_id}/review-package")
def get_group_review_package(
    project_id: str,
    group_id: str,
    target_doc_id: str | None = None,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Download the current group worktree delta as a reviewer-safe ZIP."""
    try:
        package = review_package_service.build_review_package(
            project_id, group_id, target_doc_id
        )
        return Response(
            content=package.content,
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename=\"{package.filename}\"",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/groups/{group_id}/changes")
def get_group_branch_changes(
    project_id: str,
    group_id: str,
    base: str | None = None,
    against: str | None = None,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Tracked paths changed from the base branch through the group worktree.

    ``base`` compares against that local branch instead of the group's recorded floor.
    ``against=work_base`` compares against the group's own work base where the two parted;
    once everything is merged there, it lists the files the group brought in (``merged``).
    """
    try:
        return git_service.read_group_changes(project_id, group_id, base_ref=base, against=against)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/diff")
def get_base_file_diff(
    project_id: str,
    path: str,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Old/new content of one base-checkout file.

    HEAD blob vs the working tree — the same pair the base file explorer's dirty
    markers are computed from. The client renders the line diff.
    """
    try:
        return git_service.read_base_file_diff(project_id, path)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/groups/{group_id}/diff")
def get_group_file_diff(
    project_id: str,
    group_id: str,
    path: str,
    ref: str | None = None,
    base: str | None = None,
    against: str | None = None,
    merged: bool = False,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Old/new content of one group-branch file.

    merge-base blob vs the group worktree (checkout-free fallback: the branch
    commit's blob). ``ref`` pins the commit like the blob endpoint does; ``base`` and
    ``against`` are the comparison ``/changes`` accepts, and ``merged`` with ``against``
    reads the file the way the merged list compares it.
    """
    try:
        return git_service.read_group_file_diff(
            project_id, group_id, path, ref, base_ref=base, against=against, merged=merged)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/groups/{group_id}/blob")
def get_group_branch_blob(
    project_id: str,
    group_id: str,
    path: str,
    ref: str | None = None,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Single-file content from a group branch (read-only, checkout-free).

    ``ref`` (optional) pins the read to a full 40-hex commit sha so the client can
    align blob reads with the tree's ``commit`` and avoid a tree/blob point-in-time
    race (P0005 §3 / L0006 §2.3).
    """
    try:
        return git_service.read_group_blob(project_id, group_id, path, ref)
    except GitServiceError as exc:
        return _guard(exc)


# ── Group finalize ────────────────────────────────────────────────

@router.get("/groups/{group_id}/git/finalize")
def get_group_finalize_state(
    group_id: str, context: str | None = None, user=Depends(get_current_user)
):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        # context="approval" → the AC final-approval confirm dialog, which asks
        # for a display-only preliminary awaiting_choice so the git choice block
        # renders while the root is still wf_in_progress. Any
        # other caller (GitFinalizePanel, header) gets the persisted state.
        return git_service.get_finalize_state(
            group_id, preview_ac=(context == "approval")
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/update-from-base")
def post_group_update_from_base(group_id: str, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied:
        return denied
    try:
        return git_service.update_from_base(group_id, actor=user.get("user_id"))
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/worktree/update-from-base")
def post_worktree_update_from_base(group_id: str, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied:
        return denied
    try:
        return git_service.update_from_base(group_id, require_clean=True, actor=user.get("user_id"))
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/worktree/reconstruct")
def post_worktree_reconstruct(group_id: str, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied:
        return denied
    try:
        from flowgate.delivery.gate.merge.finalize import service as finalize
        return finalize.update_from_base(group_id, require_clean=True, reconstruct=True)
    except GitServiceError as exc:
        return _guard(exc)


class GroupUntrackedBody(BaseModel):
    files: list[str] = []
    message: str | None = None


def _group_untracked_recover(group_id: str, body: GroupUntrackedBody, action: str, user: dict):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied:
        return denied
    try:
        return git_service.group_update_untracked_recover(group_id, body.files, action, body.message)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/untracked-commit")
def post_group_untracked_commit(group_id: str, body: GroupUntrackedBody, user=Depends(get_current_user)):
    return _group_untracked_recover(group_id, body, "commit", user)


@router.post("/groups/{group_id}/git/untracked-revert")
def post_group_untracked_revert(group_id: str, body: GroupUntrackedBody, user=Depends(get_current_user)):
    return _group_untracked_recover(group_id, body, "revert", user)


@router.post("/groups/{group_id}/git/untracked-remove")
def post_group_untracked_remove(group_id: str, body: GroupUntrackedBody, user=Depends(get_current_user)):
    return _group_untracked_recover(group_id, body, "remove", user)


class FinalizeBody(BaseModel):
    action: str | None = None  # default = the project's configured default
    # Confirmed commit subject for the absorb commit. Blank/omitted
    # → the server resolves it (unmanned path); >200 chars (normalized) → 422.
    commit_message: str | None = None
    # the local branch a merge lands on. Omitted -> the
    # project base (or, while an attempt is open, that attempt's pinned target).
    git_target_branch: str | None = None


@router.post("/groups/{group_id}/git/finalize")
def post_group_finalize(
    group_id: str,
    body: FinalizeBody | None = None,
    user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    try:
        if body is not None and body.git_target_branch is not None:
            return git_service.finalize(
                group_id, body.action, body.commit_message,
                target_branch=body.git_target_branch,
            )
        return git_service.finalize(
            group_id,
            body.action if body else None,
            body.commit_message if body else None,
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/groups/{group_id}/git/finalize-target")
def get_group_finalize_target(
    group_id: str, target: str | None = None, user=Depends(get_current_user)
):
    """What merging into ``target`` (default: the group's
    work base) means -- unmerge support and the work-base commits that would flow
    into a different target.  Read-only; the approval UI asks before a risky target."""
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        return {"ok": True, "preview": git_merge_target.preview_target(group_id, target)}
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/groups/{group_id}/git/work-base")
def get_group_work_base(group_id: str, user=Depends(get_current_user)):
    """The group's recorded work-base floor, its classification and audit trail."""
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        project_id = (group_id or "").split(".", 1)[0]
        state = git_service.db_git.get_state(group_id)
        return {
            "ok": True,
            "group_id": group_id,
            "work_base_ref": git_service.resolve_group_work_base_ref(project_id, group_id),
            **git_service.describe_group_work_base(state),
            "evidence": git_service.db_git.work_base_evidence(state),
            "log": git_service.db_git.list_work_base_log(group_id),
        }
    except GitServiceError as exc:
        return _guard(exc)


class WorkBaseConfirmBody(BaseModel):
    work_base_sha: str
    # A candidate merge's second parent, or omitted/"none" for floor = fork.
    work_base_sync_sha: str | None = None
    basis: str | None = None


@router.post("/groups/{group_id}/git/work-base/confirm")
def post_group_work_base_confirm(
    group_id: str, body: WorkBaseConfirmBody, user=Depends(get_current_user)
):
    """Administrator confirmation of an unverified work-base floor."""
    if not user.get("is_admin"):
        return _error_response(403, "forbidden", "administrator only")
    try:
        project_id = (group_id or "").split(".", 1)[0]
        return git_service.confirm_group_work_base(
            project_id, group_id,
            work_base_sha=body.work_base_sha,
            work_base_sync_sha=body.work_base_sync_sha,
            actor=user.get("user_id"),
            basis=(body.basis or "").strip()[:500] or None,
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/work-base-backfill")
def get_work_base_backfill(project_id: str, user=Depends(get_current_user)):
    """Dry-run: how every existing group of the project would be classified."""
    if not user.get("is_admin"):
        return _error_response(403, "forbidden", "administrator only")
    try:
        return git_service.backfill_group_work_base(project_id, apply=False)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/work-base-backfill")
def post_work_base_backfill(project_id: str, user=Depends(get_current_user)):
    """Apply the classification (verified groups get their floor; the rest stay
    explicitly ``unverified`` until an administrator confirms them)."""
    if not user.get("is_admin"):
        return _error_response(403, "forbidden", "administrator only")
    try:
        return git_service.backfill_group_work_base(
            project_id, apply=True, actor=user.get("user_id"),
        )
    except GitServiceError as exc:
        return _guard(exc)


class UnmergeBody(BaseModel):
    merge_commit: str


@router.post("/groups/{group_id}/git/unmerge")
def post_group_unmerge(
    group_id: str,
    body: UnmergeBody,
    user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    try:
        return git_service.unmerge(group_id, body.merge_commit)
    except GitServiceError as exc:
        return _guard(exc)
