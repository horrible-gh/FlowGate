"""Git integration API: project config, branches, base and sync routes.

Split out of git_routes; the route paths and registration order are unchanged.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from flowgate.account.identity.rbac.decorators import _has_permission, require_permission
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.merge.review import GitServiceError
from flowgate.delivery.gate.merge.finalize import target as git_merge_target
from flowgate.delivery.gate.merge.branches import merge as git_branch_merge

from flowgate.delivery.gate.git_routes_common import _error_response, _guard, _user_id, router


# ── Project config ─────────────────────────────────────────────

@router.get("/projects/{project_id}/git/config")
def get_git_config(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    try:
        return git_service.get_config_view(project_id)
    except GitServiceError as exc:
        return _guard(exc)


class GitConfigPut(BaseModel):
    repo_url: str
    provider: str | None = None
    username: str | None = None
    # None (or omitted) = keep the stored secret, "" = clear it.
    secret: str | None = None
    base_branch: str | None = None
    default_finalize_action: str | None = None
    enabled: bool = False
    # LibreTranslate base URL for commit-subject translation.
    # Omitted = keep stored; "" = clear (disable). exclude_unset preserves "omitted".
    translate_url: str | None = None
    # Author of server-made commits. Same omitted=keep / ""=clear
    # protocol; cleared → commits fall back to the default FlowGate identity.
    # Validated as a pair by the service (both set, or both cleared).
    author_name: str | None = None
    author_email: str | None = None
    # TR work-scope check enforcement stage: observe | warn | enforce.
    # Omitted = keep stored (exclude_unset), so an older client cannot reset it.
    tr_scope_stage: str | None = None


@router.put("/projects/{project_id}/git/config")
def put_git_config(
    project_id: str,
    body: GitConfigPut,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        return git_service.save_config(project_id, body.model_dump(exclude_unset=True))
    except GitServiceError as exc:
        return _guard(exc)


@router.delete("/projects/{project_id}/git/config")
def delete_git_config(
    project_id: str,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        return git_service.delete_config(project_id)
    except GitServiceError as exc:
        return _guard(exc)


class GitTestBody(BaseModel):
    repo_url: str | None = None
    username: str | None = None
    secret: str | None = None
    base_branch: str | None = None
    provider: str | None = None


@router.post("/projects/{project_id}/git/test-connection")
def test_git_connection(
    project_id: str,
    body: GitTestBody | None = None,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        override = body.model_dump(exclude_unset=True) if body is not None else {}
        result = git_service.test_connection(project_id, override)
        return {"ok": True, "result": result}
    except GitServiceError as exc:
        return _guard(exc)


# ── Base provisioning status / manual trigger ──────────────────

@router.get("/projects/{project_id}/git/provision")
def get_git_provision(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    try:
        return {"ok": True, "provision": git_service.provision_view(project_id)}
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/provision")
def post_git_provision(
    project_id: str,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    # Synchronous by design: clone/fetch runs under GIT_NET_TIMEOUT_SEC;
    # a provisioning failure is a 200 with result.status="failed", not an error.
    try:
        return git_service.provision_manual(project_id)
    except GitServiceError as exc:
        return _guard(exc)


# ── Project branches ────────────────────────────────────────────

class BranchCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    source_branch: str


class MergeEndpointIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["branch", "worktree"] = "branch"
    branch: str
    group_id: Optional[str] = None


class BranchMergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_branch: Optional[str] = None
    target_branch: Optional[str] = None
    source_kind: Literal["branch", "worktree"] = "branch"
    source_group_id: Optional[str] = None
    target_kind: Literal["branch", "worktree"] = "branch"
    target_group_id: Optional[str] = None
    source: Optional[MergeEndpointIdentity] = None
    target: Optional[MergeEndpointIdentity] = None
    # publish the merge result to origin (default True keeps every
    # existing caller's behavior — an omitted field still pushes).
    push: bool = True
    # (tier 1): the provider the conflict resolver starts with when
    # this merge stops on a conflict. Omitted = the server's own selection policy.
    provider_id: Optional[str] = None


@router.get("/projects/{project_id}/git/branches")
def get_git_branches(
    project_id: str,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    try:
        return git_service.list_branches(project_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/work-base-options")
def get_git_work_base_options(
    project_id: str,
    user=Depends(require_permission("project.document.create", "project_id")),
):
    """flowgate.default.0613 T0013: Base Branch choices for the requirement (R/B)
    dialog.  Gated by the project's document-create permission -- the right a
    requirement author actually holds -- rather than the Branch Manager's
    ``project.settings.read``, and limited to the names a new group may store."""
    try:
        result = git_service.list_group_work_base_options(project_id)
        result["can_import"] = _has_permission(user, "project.settings.edit", project_id)
        return result
    except GitServiceError as exc:
        return _guard(exc)


class BranchImportBody(BaseModel):
    name: str


@router.post("/projects/{project_id}/git/branches/import")
def post_import_remote_branch(project_id: str, body: BranchImportBody,
                              user=Depends(require_permission("project.settings.edit", "project_id"))):
    from flowgate.delivery.gate.merge.branches.catalog import import_remote_branch
    try:
        return import_remote_branch(project_id, body.name)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/branches")
def post_git_branch(
    project_id: str,
    body: BranchCreateBody,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        return git_service.create_branch(project_id, body.name, body.source_branch)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/branches/merge")
def post_git_branch_merge(
    project_id: str,
    body: BranchMergeBody,
    request: Request,
    user=Depends(require_permission("project.git.merge", "project_id")),
):
    s_kind = body.source.kind if body.source else body.source_kind
    s_branch = (body.source.branch if body.source else body.source_branch) or ""
    s_group_id = body.source.group_id if body.source else body.source_group_id

    t_kind = body.target.kind if body.target else body.target_kind
    t_branch = (body.target.branch if body.target else body.target_branch) or ""
    t_group_id = body.target.group_id if body.target else body.target_group_id

    if not s_branch or not t_branch:
        return _error_response(422, "branch_merge_missing_branch", "source and target branches are required")

    try:
        import inspect

        merge_fn = git_service.merge_branches
        sig = inspect.signature(merge_fn)
        params = sig.parameters
        accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        call_kwargs = {"push": body.push}
        if accepts_kwargs or "source_kind" in params:
            call_kwargs["source_kind"] = s_kind
        if accepts_kwargs or "source_group_id" in params:
            call_kwargs["source_group_id"] = s_group_id
        if accepts_kwargs or "target_kind" in params:
            call_kwargs["target_kind"] = t_kind
        if accepts_kwargs or "target_group_id" in params:
            call_kwargs["target_group_id"] = t_group_id
        if accepts_kwargs or "requested_by" in params:
            call_kwargs["requested_by"] = _user_id(user)
        if accepts_kwargs or "provider_id" in params:
            call_kwargs["provider_id"] = body.provider_id

        result = merge_fn(
            project_id, s_branch, t_branch, **call_kwargs,
        )
    except GitServiceError as exc:
        return _guard(exc)
    if not (isinstance(result, dict) and result.get("status") == "conflict"
            and result.get("merge_id") is not None):
        return result
    # the conflict is durable and the Git lock is released.
    # the server no longer auto-starts the resolver here. EOL-only conflicts are still
    # frozen to review automatically. For real conflicts the attempt stays open in "conflict"
    # state; the user opens GitConflictResolverDialog and clicks [AI invoke] → /ai-resolve.
    merge_id = int(result["merge_id"])
    try:
        view = git_branch_merge.settle_new_conflict(project_id, merge_id)
        result = {**result, "attempt": view, "ai": view.get("ai"),
                  "remaining_conflicts": view.get("unresolved") or [],
                  "status": "resolved_pending_review"
                  if view.get("state") == "resolved_pending_review" else "conflict"}
    except Exception:
        git_service._log.warning(
            "branch merge %s: post-conflict orchestration failed", merge_id, exc_info=True,
        )
    return JSONResponse(status_code=202, content=result)


@router.delete("/projects/{project_id}/git/branches/{name:path}")
def delete_git_branch(
    project_id: str,
    name: str,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        return git_service.delete_branch(project_id, name)
    except GitServiceError as exc:
        return _guard(exc)


class DefaultMergeTargetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # None/omitted clears the suggestion back to the project base branch.
    branch: Optional[str] = None


@router.put("/projects/{project_id}/git/branches/default-target")
def put_git_default_merge_target(
    project_id: str,
    body: DefaultMergeTargetBody,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    """T0016 §3.2 — set/clear the project's persistent integration branch
    directly, as its own action (separate from running an actual branch merge)."""
    try:
        return git_merge_target.set_project_default_target(project_id, body.branch)
    except GitServiceError as exc:
        return _guard(exc)


# ── Ordinary local branch: checkout-free tree/blob ──────────────
# A plain query-parameter shape (rather than /branches/{branch:path}/tree) sidesteps
# any ambiguity a slash-containing branch name would create against a trailing
# literal path segment (permits either; this is the simpler one).

@router.get("/projects/{project_id}/git/branches/tree")
def get_local_branch_tree(
    project_id: str,
    branch: str,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Recursive file tree of an ordinary local branch's HEAD commit (read-only,
    no checkout — T0004 §3.1)."""
    try:
        return git_service.read_local_branch_tree(project_id, branch)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/branches/blob")
def get_local_branch_blob(
    project_id: str,
    branch: str,
    path: str,
    ref: str | None = None,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Single-file content from an ordinary local branch (read-only, checkout-free
    — T0004 §3.2). ``ref`` (optional) pins the read to the tree's commit sha, same
    contract as the group-branch blob endpoint."""
    try:
        return git_service.read_local_branch_blob(project_id, branch, path, ref)
    except GitServiceError as exc:
        return _guard(exc)


# ── Project git status + manual recovery (0162 P §2·§3) ─────────────────────

@router.get("/projects/{project_id}/git/status")
def get_git_status(
    project_id: str,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Aggregate status + finalize-pending list + count (control panel + badge)."""
    try:
        return git_service.project_git_status(project_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/fetch")
def post_git_fetch(
    project_id: str,
    user=Depends(require_permission("project.git.write", "project_id")),
):
    """Recovery fetch of the base checkout (P §3-1)."""
    try:
        return git_service.manual_fetch(project_id)
    except GitServiceError as exc:
        return _guard(exc)


class GitPushBody(BaseModel):
    # base branch (default) or a group slot branch — exact match only (L §2.4).
    branch: str | None = None


@router.post("/projects/{project_id}/git/push")
def post_git_push(
    project_id: str,
    body: GitPushBody | None = None,
    user=Depends(require_permission("project.git.merge", "project_id")),
):
    """Recovery re-push of an accumulated base/slot branch (P §3-2)."""
    try:
        return git_service.manual_push(project_id, body.branch if body else None)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/cleanup")
def post_git_cleanup(
    project_id: str,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    """Backlog sweep of finalized (merged/pushed) slot leftovers (0182 NR0003 §5)."""
    try:
        return git_service.cleanup_terminal_slots(project_id)
    except GitServiceError as exc:
        return _guard(exc)


class BaseCommitBody(BaseModel):
    # Commit subject; blank/omitted → the server derives "fix: <files>" itself
    # (the same rule the FE uses to seed its input).
    message: str | None = None
    # explicit base-checkout-relative paths to stage.
    # Omitted → the legacy all-dirty-tracked commit. Given → exactly these paths,
    # which MAY be untracked new files; that is the only way to get a new file
    # into the commit the group worktrees are cut from.
    paths: list[str] | None = None


@router.post("/projects/{project_id}/git/base-commit")
def post_git_base_commit(
    project_id: str,
    body: BaseCommitBody | None = None,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    """Explicit commit of the base checkout (0177 L0002 §2.3, 0296 T0004)."""
    try:
        return git_service.base_commit(
            project_id,
            body.message if body else None,
            body.paths if body else None,
        )
    except GitServiceError as exc:
        return _guard(exc)


class BaseRevertBody(BaseModel):
    # Base-checkout-relative paths to restore to HEAD (1+ required).
    files: list[str] = []


@router.post("/projects/{project_id}/git/base-revert")
def post_git_base_revert(
    project_id: str,
    body: BaseRevertBody,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    """Per-file restore of the base checkout to HEAD (0177 L0002 §2.4)."""
    try:
        return git_service.base_revert(project_id, body.files)
    except GitServiceError as exc:
        return _guard(exc)


class BaseRemoveBody(BaseModel):
    # Base-checkout-relative UNTRACKED paths to delete (1+ required). Unlike
    # base-revert this is destructive: the file has no committed copy to fall
    # back to, so the caller loses it for good.
    files: list[str] = []


@router.post("/projects/{project_id}/git/base-remove")
def post_git_base_remove(
    project_id: str,
    body: BaseRemoveBody,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    """Delete untracked files from the base checkout (0350 T0004) — the "remove"
    half of the base_untracked_conflict 409's "commit or remove them" guidance
    that base-commit alone could not fulfil."""
    try:
        return git_service.base_remove(project_id, body.files)
    except GitServiceError as exc:
        return _guard(exc)
