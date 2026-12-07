"""Git integration API.

GET/PUT/DELETE /api/v1/projects/{project_id}/git/config
POST           /api/v1/projects/{project_id}/git/test-connection
GET/POST /api/v1/projects/{project_id}/git/provision
GET            /api/v1/projects/{project_id}/git/status       (0162 P §2)
GET /api/v1/projects/{project_id}/git/branches
GET /api/v1/projects/{project_id}/git/work-base-options (project.document.create)
POST /api/v1/projects/{project_id}/git/branches
DELETE /api/v1/projects/{project_id}/git/branches/{name:path}
GET /api/v1/projects/{project_id}/git/branches/tree (checkout-free ordinary local branch)
GET /api/v1/projects/{project_id}/git/branches/blob (checkout-free ordinary local branch)
POST           /api/v1/projects/{project_id}/git/fetch        (0162 P §3-1)
POST           /api/v1/projects/{project_id}/git/push         (0162 P §3-2)
POST /api/v1/projects/{project_id}/git/cleanup
POST /api/v1/projects/{project_id}/git/base-commit
POST /api/v1/projects/{project_id}/git/base-revert
POST /api/v1/projects/{project_id}/git/base-remove
GET /api/v1/projects/{project_id}/git/diff
GET /api/v1/projects/{project_id}/git/groups/{group_id}/diff
GET/POST       /api/v1/groups/{group_id}/git/finalize
GET /api/v1/groups/{group_id}/git/finalize-target (target preview)
GET /api/v1/groups/{group_id}/git/work-base (recorded floor + audit)
POST /api/v1/groups/{group_id}/git/work-base/confirm (administrator only)
GET/POST /api/v1/projects/{project_id}/git/work-base-backfill (administrator only; GET = dry-run)
POST           /api/v1/groups/{group_id}/git/unmerge
GET            /api/v1/groups/{group_id}/git/merge/{merge_id}/conflicts
POST           /api/v1/groups/{group_id}/git/merge/{merge_id}/tr-commit
POST           /api/v1/groups/{group_id}/git/merge/{merge_id}/resolve
POST           /api/v1/groups/{group_id}/git/merge/{merge_id}/resolve-token
POST           /api/v1/groups/{group_id}/git/merge/{merge_id}/hold
POST           /api/v1/groups/{group_id}/git/merge/{merge_id}/abort
GET/POST /api/v1/groups/{group_id}/git/merge/{merge_id}/force-cleanup (v02test.0052 the earlier implementation — administrator only; GET = preview)
GET /api/v1/projects/{project_id}/git/merge-abort-failures (v02test.0052 the earlier implementation — administrator only)
GET /api/v1/groups/{group_id}/git/merge/{merge_id}/review
GET /api/v1/groups/{group_id}/git/merge/{merge_id}/review-diff
POST /api/v1/groups/{group_id}/git/merge/{merge_id}/approve (human only)
POST /api/v1/groups/{group_id}/git/merge/{merge_id}/reject (human only)
POST /api/v1/groups/{group_id}/git/merge/{merge_id}/review-message (human only)
POST /api/v1/groups/{group_id}/git/merge/{merge_id}/write-plan-token (item 1 — resolve_conflict worker token only)
GET /api/v1/projects/{project_id}/git/merge (open branch-merge attempts)
GET /api/v1/projects/{project_id}/git/merge/{merge_id} (attempt state)
GET /api/v1/projects/{project_id}/git/merge/{merge_id}/conflicts
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/resolve
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/resolve-token (worker token only)
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/ai-resolve (re-invoke resolver)
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/abort
GET /api/v1/projects/{project_id}/git/merge/{merge_id}/review
GET /api/v1/projects/{project_id}/git/merge/{merge_id}/review-diff
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/approve (human only)
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/reject (human only)
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/review-message (human only)
POST /api/v1/projects/{project_id}/git/merge/{merge_id}/write-plan-token (worker token only)

RBAC (common): repository settings and base-branch management = project.settings.read / project.settings.edit;
branches, changes and diffs = project.git.read; work-branch commits and work-base changes =
project.git.write; merging into a base branch, conflict handling and merge review = project.git.merge.
Group-scoped routes resolve the project from the group_id prefix and check the
same keys manually (require_permission needs a path param named project_id).
Errors follow the source-mode envelope {"ok": false, "error": {code, message}}.
"""
from __future__ import annotations

import re
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.rbac.decorators import _has_permission, require_permission
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.review import review_package as review_package_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.ai.source.auth_outbound import verify_bearer
from flowgate.delivery.gate.merge.review import GitServiceError
from flowgate.infra.git.credentials import git_error_envelope
from flowgate.delivery.gate.merge.finalize import target as git_merge_target
from flowgate.delivery.gate.merge.branches import merge as git_branch_merge

router = APIRouter(prefix="/api/v1", tags=["Git"])

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _error_response(status_code: int, code: str, message: str, details: Optional[dict] = None) -> JSONResponse:
    error: dict = {"code": code, "message": message}
    # Structured payload (e.g. base_dirty's file list) surfaced verbatim so the FE
    # can render an actionable, user-visible error.
    if details:
        error["details"] = details
    return JSONResponse(
        status_code=status_code,
        content={"ok": False, "error": error},
    )


def _guard(exc: GitServiceError) -> JSONResponse:
    if exc.diagnostic:
        git_service._log.warning("Git operation failed (%s): %s", exc.code, exc.diagnostic)
    return JSONResponse(status_code=exc.status, content=git_error_envelope(exc))


def _check_group_permission(user: dict, group_id: str, permission: str) -> Optional[JSONResponse]:
    project_id = (group_id or "").split(".", 1)[0]
    if not _has_permission(user, permission, project_id):
        return _error_response(403, "forbidden", "Forbidden")
    return None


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
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Tracked paths changed from the base branch through the group worktree.

    ``base`` (flowgate.v02.0024 TR0004 rev2) compares against that local branch instead
    of the group's own work base — the Designer passes the project Base here.
    """
    try:
        return git_service.read_group_changes(project_id, group_id, base_ref=base)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/diff")
def get_base_file_diff(
    project_id: str,
    path: str,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Old/new content of one base-checkout file (0326 R0001 / NR0005 §4).

    HEAD blob vs the working tree — the same pair the base file explorer's dirty
    markers are computed from. The client renders the line diff (NR0005 option b).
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
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Old/new content of one group-branch file (0326 R0001 / NR0005 §4).

    merge-base blob vs the group worktree (checkout-free fallback: the branch
    commit's blob). ``ref`` pins the commit like the blob endpoint does; ``base``
    is the same explicit comparison branch ``/changes`` accepts.
    """
    try:
        return git_service.read_group_file_diff(project_id, group_id, path, ref, base_ref=base)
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
        return git_service.update_from_base(group_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/worktree/update-from-base")
def post_worktree_update_from_base(group_id: str, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied:
        return denied
    try:
        return git_service.update_from_base(group_id, require_clean=True)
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
    """flowgate.default.0665 T0004: what merging into ``target`` (default: the group's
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
    """Administrator confirmation of an unverified work-base floor (0665 T0004)."""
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


# ── Conflict session ──────────────────────────────────────────────

@router.get("/groups/{group_id}/git/merge/{merge_id}/conflicts")
def get_merge_conflicts(group_id: str, merge_id: int, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        return git_service.list_conflicts(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


class ResolveSupersede(BaseModel):
    # : the resolver's explicit "the kept side already carries the
    # other side's changes" declaration. Checked (and recorded) by resolve_conflicts;
    # `side`/`reason` stay plain strings so a bad value comes back as that service's
    # 422 conflict_supersede_invalid instead of a generic validation error.
    model_config = ConfigDict(extra="forbid")

    side: str
    reason: str


class ResolveChunk(BaseModel):
    # one chunk's resolution -- the lines that replace marker block `chunk`
    # (1-based, file order, as the conflict mention numbers them). resolve_conflicts
    # assembles the file from these and validates it like a whole-file `content`.
    model_config = ConfigDict(extra="forbid")

    chunk: int
    content: str


class ResolveCompanion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    content: str


class ResolveFile(BaseModel):
    path: str
    # Exactly one of `content` (the whole resolved file) and `chunks` (every chunk of
    # the file, resolved) -- resolve_conflicts enforces the pairing with a 422.
    content: Optional[str] = None
    chunks: Optional[list[ResolveChunk]] = None
    # Must stay a declared field: ResolveFile is not extra="forbid", so an undeclared
    # `supersede` would be dropped silently before reaching resolve_conflicts.
    supersede: Optional[ResolveSupersede] = None
    companion_files: Optional[list[ResolveCompanion]] = None
    # F161-2: resolve by `git rm` (only a conflict one side deleted); alone, never with content.
    delete: Optional[bool] = None


class ResolveBody(BaseModel):
    # extra="forbid" rejects  any stray
    # auto_apply/write/approve field outright instead of silently ignoring it —
    # this endpoint has exactly two legitimate fields, files and complete, plus
    # (on the human route's subclass below) the [자동] checkbox itself.
    model_config = ConfigDict(extra="forbid")

    files: list[ResolveFile] = []
    complete: bool = False


class ResolveBodyHuman(ResolveBody):
    # The [자동] checkbox, sent ONLY on a human's own direct [해결 제출] (no AI
    # call). record_auto_authority — the one function allowed to write
    # session.auto_authority — is called from THIS route, never from
    # git_service.resolve_conflicts itself, so there is no path by which the
    # value can travel through the worker-token route below (whose body model,
    # plain ResolveBody, has no such field and forbids it as an extra key).
    auto: Optional[bool] = None


@router.post("/groups/{group_id}/git/merge/{merge_id}/resolve")
def post_merge_resolve(
    group_id: str,
    merge_id: int,
    body: ResolveBodyHuman,
    user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    try:
        if body.auto is not None:
            git_service.record_auto_authority(group_id, merge_id, bool(body.auto))
        return git_service.resolve_conflicts(
            group_id, merge_id,
            [f.model_dump() for f in body.files],
            bool(body.complete),
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/resolve-token")
def post_merge_resolve_token(
    group_id: str,
    merge_id: int,
    body: ResolveBody,
    request: Request,
):
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if auth.get("_is_user_jwt"):
        return _error_response(403, "conflict_token_required", "A resolve_conflict worker token is required")
    if (
        auth.get("action_scope") != "resolve_conflict"
        or auth.get("group_id") != group_id
        or int(auth.get("merge_id") or -1) != int(merge_id)
    ):
        return _error_response(403, "conflict_token_scope_mismatch", "Token is not bound to this merge session")
    try:
        result = git_service.resolve_conflicts(
            group_id, merge_id,
            [f.model_dump() for f in body.files],
            bool(body.complete),
            resolver_run_id=auth.get("ai_run_id"),
        )
        # a TR conflict session ends the worker's job at `resolved_pending_review`,
        # not at `merged`: the commit is a person's press. Both are "this token is done".
        # a general merge session now ends the worker's job the same way, at
        # resolved_pending_review (this submission's job was resolving, not approving).
        if result.get("ok") and result.get("result", {}).get("status") in (
            "merged", "resolved_pending_review",
        ):
            token_service.consume(auth["token_id"], auth["project"])
        return result
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/hold")
def post_merge_hold(group_id: str, merge_id: int, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    try:
        return git_service.hold_merge(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/abort")
def post_merge_abort(group_id: str, merge_id: int, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    try:
        parked = git_service.tr_conflict_session(group_id)
        if parked and int(parked.get("merge_id") or -1) == int(merge_id):
            # same button and the same restore underneath, routed through the
            # service that owns the ledger so the abandoned attempt gets its log line.
            return tr_commit_service.abort_conflict_resolution(group_id, merge_id)
        return git_service.abort_merge(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


# ── the earlier change the earlier implementation: abort failure visibility + administrator force cleanup ──

@router.get("/groups/{group_id}/git/merge/{merge_id}/force-cleanup")
def get_merge_force_cleanup(group_id: str, merge_id: int, user=Depends(get_current_user)):
    """Preview (read-only) of what the force cleanup would reset — the confirmation
    dialog's content: workspace path, target branch, HEAD it returns to, the paths whose
    uncommitted merge state is discarded and the last abort failure (git's reason)."""
    if not user.get("is_admin"):
        return _error_response(403, "forbidden", "administrator only")
    try:
        return git_service.force_cleanup_preview(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/force-cleanup")
def post_merge_force_cleanup(group_id: str, merge_id: int, user=Depends(get_current_user)):
    """Administrator-only way out of a merge whose abort fails: the session's own managed
    target workspace is reset to the target branch HEAD and the session is closed
    ``aborted`` like an ordinary abort. The group branch and its commits are untouched."""
    if not user.get("is_admin"):
        return _error_response(403, "forbidden", "administrator only")
    try:
        return git_service.force_cleanup_merge(group_id, merge_id, actor=user.get("user_id"))
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/merge-abort-failures")
def get_merge_abort_failures(project_id: str, user=Depends(get_current_user)):
    """Open merge sessions of the project marked "정리 실패" (a failed abort or sweep
    cleanup) with git's one-line reason — administrator only."""
    if not user.get("is_admin"):
        return _error_response(403, "forbidden", "administrator only")
    try:
        return git_service.list_abort_failures(project_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/tr-commit")
def post_tr_conflict_commit(group_id: str, merge_id: int, user=Depends(get_current_user)):
    """Commit a TR conflict session whose files are all resolved (TR0019).

    Deliberately NOT part of `/resolve`. `/resolve` is reachable with the worker token an
    AI holds, and this press must not be: a revert's two sides are "delete what this TR
    did" and "the work that landed on top of it", so a marker-free file is not by itself
    evidence that the revert is right. A merge conflict already has this seam — the AI
    clears the markers, a person presses [병합] — and it matters more here, because after
    this commit the workflow strip will say the step is cancelled and nothing downstream
    re-examines that claim.
    """
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    try:
        return tr_commit_service.commit_conflict_resolution(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


# ── General-merge review gate ────
# GET review / POST approve / POST reject / POST review-message are the four new
# windows the design [DEFERRED] left to this WP's logic design; all
# four require a human (project.git.merge) — a resolve_conflict worker token
# can reach /resolve and /resolve-token above, never these.

def _review_group_parts(group_id: str) -> tuple[str, Optional[str]]:
    parts = group_id.split(".")
    project_id = parts[0] if parts else group_id
    module = parts[1] if len(parts) > 1 else None
    return project_id, module


def _resolve_conflict_mention_builder(
    *, group_id: str, project_id: str, merge_id: int,
    request: Request, locale: str, messages: list[str],
    write_requested_by_human: bool = False, allow_test_edits: bool = False,
    review_conversation: bool = False,
):
    def _builder(raw_token: str, scratch_dir: str) -> Optional[str]:
        from flowgate.account.identity.tokens import routes as _token_routes
        from flowgate.ai.prompt import invoke_mention as invoke_mention_service

        base = _token_routes._build_mention_for_token(
            doc_ref="", group_id=group_id, project_id=project_id,
            scratch_dir=scratch_dir, raw_token=raw_token, request=request,
            ref_doc_ids=None, action_scope="resolve_conflict", locale=locale,
            continuous=False, merge_id=merge_id, continuous_review_mode=False,
            write_requested_by_human=write_requested_by_human,
            allow_test_edits=allow_test_edits,
            review_conversation=review_conversation,
        )
        if not base:
            return None
        kinds = _conflict_kinds_section(merge_id, locale)
        if kinds:
            base = base + invoke_mention_service.SECTION_SEPARATOR + kinds
        return invoke_mention_service.prepend_messages_section(base, messages, locale)
    return _builder


_CONFLICT_KINDS_TEXT = {
    "ko": ("충돌 종류", {"both": "양쪽 변경", "deleted_ours": "우리 쪽(HEAD) 삭제 · 상대 쪽 수정",
                      "deleted_theirs": "상대 쪽 삭제 · 우리 쪽(HEAD) 수정"},
           "한쪽 삭제 충돌은 남길지 지울지 정한다. 지우면 내용 대신 "
           "{\"path\": \"<경로>\", \"delete\": true}로 삭제로 해결을 보낸다."),
    "en": ("Conflict kinds", {"both": "changed on both sides", "deleted_ours": "deleted on ours (HEAD), modified on theirs",
                              "deleted_theirs": "deleted on theirs, modified on ours (HEAD)"},
           "For a one-side delete, decide whether to keep or delete the file. To delete it, send "
           "{\"path\": \"<path>\", \"delete\": true} instead of content."),
    "ja": ("衝突の種類", {"both": "両側で変更", "deleted_ours": "こちら側(HEAD)で削除・相手側で修正",
                       "deleted_theirs": "相手側で削除・こちら側(HEAD)で修正"},
           "片側削除の衝突は残すか消すかを決める。消す場合は内容の代わりに "
           "{\"path\": \"<パス>\", \"delete\": true} で削除による解決を送る。"),
}


def _conflict_kinds_section(merge_id: int, locale: Optional[str]) -> str:
    """F161-2: the open session files' conflict kinds for the resolver; "" when none is known."""
    from flowgate.delivery.gate.merge import conflict as conflict_service
    try:
        session = git_service.db_git.get_session(merge_id)
        kinds = git_service.db_git.session_context(session).get(conflict_service.CONFLICT_KINDS_KEY) or {}
        remaining = git_service.db_git.remaining_conflicts(merge_id)
    except Exception:  # noqa: BLE001 — guidance only
        return ""
    rows = [(path, kinds[path]) for path in remaining if path in kinds]
    if not rows:
        return ""
    header, labels, delete_line = _CONFLICT_KINDS_TEXT.get(locale or "", _CONFLICT_KINDS_TEXT["en"])
    lines = [f"- `{path}`: {kind} ({labels.get(kind, kind)})" for path, kind in rows]
    if any(kind in conflict_service.DELETE_RESOLVABLE_KINDS for _path, kind in rows):
        lines.append(delete_line)
    return f"## {header}\n---\n" + "\n".join(lines)


def _start_resolve_conflict_run(
    *, group_id: str, merge_id: int, request: Request, user_id: str,
    provider_id: Optional[str], provider_pinned: bool, messages: list[str],
    write_requested_by_human: bool = False, allow_test_edits: bool = False,
    review_conversation: bool = False, locale: Optional[str] = None,
) -> Optional[str]:
    """Kicks off a fresh resolve_conflict run bound to this merge session — the
    same mechanism [AI 호출] already uses, reused here for the [반려] retry run
    (D0006 §3.7), the review screen's propose-only conversation turn (§3.7/§3.9),
    and (flowgate.default.0481 T0008 item 1) its explicit [수정 적용] write turn.
    ``write_requested_by_human``/``allow_test_edits`` ride the run exactly like
    ``merge_id`` does — see ``admission.start_run``'s matching parameters — and
    are the run-start half of the anchored write-plan engine's bound contract
    (L0007 §2.5-§2.9, Q&A on 0009-TR)."""
    from flowgate.account.identity.tokens import routes as _token_routes
    from flowgate.ai.invoke import service as ai_invoke_service

    project_id, module = _review_group_parts(group_id)
    # work item 3-1/3-2 / the design: ONE normalization for this run. The
    # caller that already fixed the turn's start locale hands it down (so the pending row
    # and the run agree by construction); the [Reject] path still has none of its own and
    # falls back to this request's header -- now through the same normalizer, so an
    # unsupported value folds to ko instead of riding along as-is.
    locale = template_provision.normalize_locale(
        locale if locale is not None else request.headers.get("x-locale")
    )
    api_base_url = _token_routes._build_api_base(request)
    result = ai_invoke_service.start_run(
        project_id=project_id, module=module, group_id=group_id,
        doc_ref="", action_scope="resolve_conflict", mode="single",
        continuation_target_seq=None, continuation_review_mode=False,
        # work item 3-3 / the design: the worker reaches back for help and
        # tool prose with THIS token; `continuation_locale` is the existing carrier for
        # "the language this run started in", so a merge-review run gets it too.
        continuation_instruction_mode=None, continuation_locale=locale,
        issued_to=user_id, api_base_url=api_base_url,
        mention_builder=_resolve_conflict_mention_builder(
            group_id=group_id, project_id=project_id, merge_id=merge_id,
            request=request, locale=locale, messages=messages,
            write_requested_by_human=write_requested_by_human,
            allow_test_edits=allow_test_edits,
            review_conversation=review_conversation,
        ),
        provider_id=provider_id, provider_pinned=bool(provider_pinned),
        merge_id=merge_id,
        write_requested_by_human=bool(write_requested_by_human),
        allow_test_edits=bool(allow_test_edits),
    )
    return result.get("run_id")


@router.get("/groups/{group_id}/git/merge/{merge_id}/review")
def get_merge_review(group_id: str, merge_id: int, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        return git_service.get_merge_review(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/groups/{group_id}/git/merge/{merge_id}/review-diff")
def get_merge_review_diff(
    group_id: str, merge_id: int, path: str, user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        return git_service.read_merge_review_file_diff(group_id, merge_id, path)
    except GitServiceError as exc:
        return _guard(exc)


class RecoveryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str
    recovery_version: str
    approval_attempt_id: Optional[str]


@router.get("/groups/{group_id}/git/merge/{merge_id}/recovery")
def get_merge_recovery(group_id: str, merge_id: int, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        return git_service.get_merge_recovery(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


def _recovery_action(group_id, merge_id, body, action, user):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    if not _UUID_RE.match(body.request_id or ""):
        return _error_response(400, "invalid_request_id", "request_id must be a UUID")
    if body.approval_attempt_id is not None and not _UUID_RE.match(body.approval_attempt_id):
        return _error_response(400, "invalid_attempt_id", "approval_attempt_id must be a UUID or null")
    try:
        return git_service.mutate_merge_recovery(
            group_id, merge_id, action, request_id=body.request_id,
            recovery_version=body.recovery_version, approval_attempt_id=body.approval_attempt_id,
            actor=user.get("user_id"),
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/recovery/retry")
def post_merge_recovery_retry(group_id: str, merge_id: int, body: RecoveryBody, user=Depends(get_current_user)):
    return _recovery_action(group_id, merge_id, body, "retry", user)


@router.post("/groups/{group_id}/git/merge/{merge_id}/recovery/abort")
def post_merge_recovery_abort(group_id: str, merge_id: int, body: RecoveryBody, user=Depends(get_current_user)):
    return _recovery_action(group_id, merge_id, body, "abort", user)


class ApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt_id: str
    review_fingerprint: str


@router.post("/groups/{group_id}/git/merge/{merge_id}/approve")
def post_merge_review_approve(
    group_id: str, merge_id: int, body: ApproveBody, user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    if not _UUID_RE.match(body.attempt_id or ""):
        return _error_response(400, "invalid_attempt_id", "attempt_id must be a UUID")
    try:
        parked = git_service.tr_conflict_session(group_id)
        if parked and int(parked.get("merge_id") or -1) == int(merge_id):
            # a TR conflict is approved on the common review screen. The
            # fingerprint it showed travels into the TR commit, which still runs under its
            # own lock (TR commit and merge review apply never share one lock span) and
            # still writes the ledger through the service that owns it. `tr-commit` stays
            # as the compatibility alias of this branch.
            return tr_commit_service.commit_conflict_resolution(
                group_id, merge_id, review_fingerprint=body.review_fingerprint,
            )
        response = git_service.approve_merge_review(
            group_id, merge_id,
            attempt_id=body.attempt_id, review_fingerprint=body.review_fingerprint,
            authority="human",
        )
        from flowgate.delivery.gate.merge.finalize import recovery
        row = git_service.db_git.get_session(merge_id)
        if recovery.supported(row):
            result = response.get("result") or {}
            truth = recovery.replay_result(row)
            response["result"] = {**truth, **result}
            if isinstance(result.get("error"), str):
                response["result"]["error"] = {"code": result["error"]}
        return response
    except GitServiceError as exc:
        return _guard(exc)


class RejectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str
    provider_id: str
    provider_pinned: bool = False


@router.post("/groups/{group_id}/git/merge/{merge_id}/reject")
def post_merge_review_reject(
    group_id: str, merge_id: int, body: RejectBody, request: Request,
    user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    reason = (body.reason or "").strip()
    if not reason or len(reason) > 4000:
        return _error_response(400, "invalid_reason", "reason must be 1..4000 characters")
    if body.provider_pinned is not True:
        return _error_response(422, "provider_not_pinned", "provider_pinned must be true")
    user_id = user.get("user_id") or user.get("id") or user.get("email") or "unknown"
    try:
        return git_service.reject_merge_review(
            group_id, merge_id, reason=reason,
            provider_id=body.provider_id, provider_pinned=True,
            start_run=lambda first_message: _start_resolve_conflict_run(
                group_id=group_id, merge_id=merge_id, request=request, user_id=user_id,
                provider_id=body.provider_id, provider_pinned=True,
                messages=[first_message] if first_message else [],
            ),
        )
    except GitServiceError as exc:
        return _guard(exc)


class ReviewMessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str
    provider_id: str
    provider_pinned: bool = False
    apply_requested: bool = False
    # only meaningful with apply_requested=true —
    # [테스트 편집 포함 재지시]. A propose-only or plain apply turn defaults this
    # to false, which is also what a missing/omitted value must mean (the server
    # fixes this, never the model's own plan — see _apply_write_plan_locked).
    allow_test_edits: bool = False


@router.post("/groups/{group_id}/git/merge/{merge_id}/review-message")
def post_merge_review_message(
    group_id: str, merge_id: int, body: ReviewMessageBody, request: Request,
    user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    if body.provider_pinned is not True:
        return _error_response(422, "provider_not_pinned", "provider_pinned must be true")
    user_id = user.get("user_id") or user.get("id") or user.get("email") or "unknown"
    apply_requested = bool(body.apply_requested)
    allow_test_edits = bool(body.allow_test_edits) and apply_requested
    # work item 3-1: normalized ONCE here and handed to both halves, so the
    # locale pinned on the pending row and the locale the run is launched in cannot drift
    # apart. Deliberately read from the header only -- no body field, no second source.
    locale = template_provision.normalize_locale(request.headers.get("x-locale"))
    try:
        return git_service.send_review_message(
            group_id, merge_id, message=body.message,
            provider_id=body.provider_id, provider_pinned=True,
            apply_requested=apply_requested, allow_test_edits=allow_test_edits,
            locale=locale,
            start_run=lambda: _start_resolve_conflict_run(
                group_id=group_id, merge_id=merge_id, request=request, user_id=user_id,
                provider_id=body.provider_id, provider_pinned=True,
                messages=[body.message], locale=locale,
                write_requested_by_human=apply_requested,
                allow_test_edits=allow_test_edits,
                # (rejection 3): a question typed at the approval screen
                # is a conversation turn, not a resolver run. The reject route above is the
                # opposite -- it restores the conflict and wants a new resolution -- so it
                # deliberately does not pass this.
                review_conversation=True,
            ),
        )
    except GitServiceError as exc:
        return _guard(exc)


class WritePlanAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body_base64: str
    expected_count: int


class WritePlanOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: str
    kind: str
    path: str
    purpose: str
    # `edit`-only fields
    expected_before_blob: Optional[str] = None
    anchor: Optional[WritePlanAnchor] = None
    replacement_bytes_base64: Optional[str] = None
    # `create_file`-only fields
    absent: Optional[bool] = None
    content_bytes_base64: Optional[str] = None
    mode: Optional[str] = None


class WritePlanBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str
    base_fingerprint: str
    operations: list[WritePlanOperation] = []
    held_test_operations: list[WritePlanOperation] = []


@router.post("/groups/{group_id}/git/merge/{merge_id}/write-plan-token")
def post_merge_write_plan_token(
    group_id: str, merge_id: int, body: WritePlanBody, request: Request,
):
    """flowgate.default.0481 T0008 item 1 / L0007 §2.5-§2.9, Q&A on 0009-TR: the
    ONLY channel by which a review-message write turn's AI run can change the
    source tree — the run's own toolset is read-only (SCOPE_BOUND_TOOLS demotes
    action_scope=resolve_conflict to "read"). Same worker-token shape as
    /resolve-token: bound to exactly this group_id/merge_id, never a human JWT.

    0009-TR rev3 (AI review finding 1): action_scope/group_id/merge_id alone
    bind a token to the MERGE, not to the specific pending write TURN — any
    still-valid resolve_conflict token issued for this merge (a stale/earlier
    run's token included) would otherwise be able to inject or overwrite the
    current human-authorized turn's plan. The token's own `ai_run_id` claim is
    forwarded so the service can require it match `pending_conversation_run_id`
    exactly.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if auth.get("_is_user_jwt"):
        return _error_response(403, "conflict_token_required", "A resolve_conflict worker token is required")
    if (
        auth.get("action_scope") != "resolve_conflict"
        or auth.get("group_id") != group_id
        or int(auth.get("merge_id") or -1) != int(merge_id)
    ):
        return _error_response(403, "conflict_token_required", "A resolve_conflict worker token is required")
    try:
        return git_service.submit_review_write_plan(
            group_id, merge_id, plan=body.model_dump(exclude_none=True),
            ai_run_id=auth.get("ai_run_id"),
        )
    except GitServiceError as exc:
        return _guard(exc)


# ── Ordinary Branch Merge conflict / review ─
# An ordinary branch merge has no group, so its persistent attempt is addressed by
# project. Every route below is a thin project-scoped window onto the SAME service the
# group routes above use (`resolve_conflicts`, `list_conflicts`, `get_merge_review`,
# `approve_merge_review`, ...), called with `group_id=None, project_id=...`. RBAC is the
# Branch Manager's: read = project.git.read, mutate = project.git.merge; the two
# worker-token routes accept only a resolve_conflict token bound to this project + merge
# and to no group.

def _branch_merge_project_run_key(project_id: str) -> str:
    # The run/lease row key every project-scoped AI run already uses (resolve_base_dirty):
    # a key for the run record only — never a git_merge_session group.
    return f"{project_id}.none.0000"


def _start_branch_merge_resolve_run(
    *, project_id: str, merge_id: int, request: Request, user_id: str,
    provider_id: Optional[str], provider_pinned: bool, messages: list[str],
    write_requested_by_human: bool = False, allow_test_edits: bool = False,
    review_conversation: bool = False, locale: Optional[str] = None,
) -> Optional[str]:
    """The branch-merge twin of ``_start_resolve_conflict_run``: the same
    ``resolve_conflict`` run, the same mention builder and token, project-scoped."""
    from flowgate.account.identity.tokens import routes as _token_routes
    from flowgate.ai.invoke import service as ai_invoke_service

    locale = template_provision.normalize_locale(
        locale if locale is not None else request.headers.get("x-locale")
    )
    result = ai_invoke_service.start_run(
        project_id=project_id, module=None, group_id=_branch_merge_project_run_key(project_id),
        doc_ref="", action_scope="resolve_conflict", mode="single",
        continuation_target_seq=None, continuation_review_mode=False,
        continuation_instruction_mode=None, continuation_locale=locale,
        issued_to=user_id, api_base_url=_token_routes._build_api_base(request),
        mention_builder=_resolve_conflict_mention_builder(
            group_id=None, project_id=project_id, merge_id=merge_id,
            request=request, locale=locale, messages=messages,
            write_requested_by_human=write_requested_by_human,
            allow_test_edits=allow_test_edits,
            review_conversation=review_conversation,
        ),
        provider_id=provider_id, provider_pinned=bool(provider_pinned),
        merge_id=merge_id,
        write_requested_by_human=bool(write_requested_by_human),
        allow_test_edits=bool(allow_test_edits),
    )
    return result.get("run_id")


def _branch_merge_starter(project_id: str, merge_id: int, request: Request, user_id: str,
                          *, pinned: bool = False):
    def _start(provider_id: Optional[str], messages: list[str]) -> Optional[str]:
        return _start_branch_merge_resolve_run(
            project_id=project_id, merge_id=merge_id, request=request, user_id=user_id,
            provider_id=provider_id, provider_pinned=bool(pinned and provider_id),
            messages=messages,
        )
    return _start


def _user_id(user: dict) -> str:
    return user.get("user_id") or user.get("id") or user.get("email") or "unknown"


def _worker_token_for_branch_merge(request: Request, project_id: str, merge_id: int):
    """``auth`` of a resolve_conflict worker token bound to this project's branch merge,
    or the 403 response. A human JWT, a group-bound token or another merge's token is
    refused (D0004 §9)."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if auth.get("_is_user_jwt"):
        return _error_response(403, "conflict_token_required", "A resolve_conflict worker token is required")
    if (
        auth.get("action_scope") != "resolve_conflict"
        or auth.get("group_id")
        or auth.get("project") != project_id
        or int(auth.get("merge_id") or -1) != int(merge_id)
    ):
        return _error_response(403, "conflict_token_scope_mismatch", "Token is not bound to this merge session")
    return auth


@router.get("/projects/{project_id}/git/merge")
def get_branch_merge_attempts(
    project_id: str, all: bool = False,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    try:
        return git_branch_merge.list_attempts(project_id, open_only=not all)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/merge/{merge_id}")
def get_branch_merge_attempt(
    project_id: str, merge_id: int,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    try:
        return git_branch_merge.get_attempt(project_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/merge/{merge_id}/conflicts")
def get_branch_merge_conflicts(
    project_id: str, merge_id: int,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    try:
        return git_service.list_conflicts(None, merge_id, project_id=project_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/merge/{merge_id}/resolve")
def post_branch_merge_resolve(
    project_id: str, merge_id: int, body: ResolveBody,
    user=Depends(require_permission("project.git.merge", "project_id")),
):
    # ResolveBody, not ResolveBodyHuman: a branch merge has no auto-authority checkbox to record.
    try:
        return git_service.resolve_conflicts(
            None, merge_id, [f.model_dump() for f in body.files], bool(body.complete),
            project_id=project_id,
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/merge/{merge_id}/resolve-token")
def post_branch_merge_resolve_token(
    project_id: str, merge_id: int, body: ResolveBody, request: Request,
):
    auth = _worker_token_for_branch_merge(request, project_id, merge_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        result = git_service.resolve_conflicts(
            None, merge_id, [f.model_dump() for f in body.files], bool(body.complete),
            resolver_run_id=auth.get("ai_run_id"), project_id=project_id,
        )
        if result.get("ok") and result.get("result", {}).get("status") in (
            "merged", "resolved_pending_review",
        ):
            token_service.consume(auth["token_id"], auth["project"])
        return result
    except GitServiceError as exc:
        return _guard(exc)


class BranchMergeAiBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: Optional[str] = None
    provider_pinned: bool = False
    message: Optional[str] = None


@router.post("/projects/{project_id}/git/merge/{merge_id}/ai-resolve")
def post_branch_merge_ai_resolve(
    project_id: str, merge_id: int, request: Request, body: BranchMergeAiBody | None = None,
    user=Depends(require_permission("project.git.merge", "project_id")),
):
    """Invoke (first run) or re-invoke the AI resolver (T#3: the server never auto-starts).
    The GitConflictResolverDialog calls this when the user selects a Provider and clicks
    [AI invoke]. Duplicate clicks and concurrent requests are guarded by an atomic per-attempt lock
    and live-run check in start_resolver."""
    body = body or BranchMergeAiBody()
    message = (body.message or "").strip()
    if len(message) > 4000:
        return _error_response(400, "invalid_message", "message must be at most 4000 characters")
    try:
        return git_branch_merge.start_resolver(
            project_id, merge_id,
            start_run=_branch_merge_starter(
                project_id, merge_id, request, _user_id(user), pinned=body.provider_pinned,
            ),
            provider_id=body.provider_id, messages=[message] if message else [],
            trigger="manual",
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/merge/{merge_id}/abort")
def post_branch_merge_abort(
    project_id: str, merge_id: int,
    user=Depends(require_permission("project.git.merge", "project_id")),
):
    try:
        return git_service.abort_merge(None, merge_id, project_id=project_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/merge/{merge_id}/review")
def get_branch_merge_review(
    project_id: str, merge_id: int,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    try:
        return git_service.get_merge_review(None, merge_id, project_id=project_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/merge/{merge_id}/review-diff")
def get_branch_merge_review_diff(
    project_id: str, merge_id: int, path: str,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    try:
        return git_service.read_merge_review_file_diff(None, merge_id, path, project_id=project_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/merge/{merge_id}/approve")
def post_branch_merge_approve(
    project_id: str, merge_id: int, body: ApproveBody,
    user=Depends(require_permission("project.git.merge", "project_id")),
):
    if not _UUID_RE.match(body.attempt_id or ""):
        return _error_response(400, "invalid_attempt_id", "attempt_id must be a UUID")
    try:
        return git_service.approve_merge_review(
            None, merge_id, attempt_id=body.attempt_id,
            review_fingerprint=body.review_fingerprint, authority="human",
            project_id=project_id,
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/merge/{merge_id}/reject")
def post_branch_merge_reject(
    project_id: str, merge_id: int, body: RejectBody, request: Request,
    user=Depends(require_permission("project.git.merge", "project_id")),
):
    reason = (body.reason or "").strip()
    if not reason or len(reason) > 4000:
        return _error_response(400, "invalid_reason", "reason must be 1..4000 characters")
    if body.provider_pinned is not True:
        return _error_response(422, "provider_not_pinned", "provider_pinned must be true")
    user_id = _user_id(user)
    try:
        return git_service.reject_merge_review(
            None, merge_id, reason=reason, provider_id=body.provider_id, provider_pinned=True,
            project_id=project_id,
            start_run=lambda first_message: _start_branch_merge_resolve_run(
                project_id=project_id, merge_id=merge_id, request=request, user_id=user_id,
                provider_id=body.provider_id, provider_pinned=True,
                messages=[first_message] if first_message else [],
            ),
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/merge/{merge_id}/review-message")
def post_branch_merge_review_message(
    project_id: str, merge_id: int, body: ReviewMessageBody, request: Request,
    user=Depends(require_permission("project.git.merge", "project_id")),
):
    if body.provider_pinned is not True:
        return _error_response(422, "provider_not_pinned", "provider_pinned must be true")
    user_id = _user_id(user)
    apply_requested = bool(body.apply_requested)
    allow_test_edits = bool(body.allow_test_edits) and apply_requested
    locale = template_provision.normalize_locale(request.headers.get("x-locale"))
    try:
        return git_service.send_review_message(
            None, merge_id, message=body.message,
            provider_id=body.provider_id, provider_pinned=True,
            apply_requested=apply_requested, allow_test_edits=allow_test_edits,
            locale=locale, project_id=project_id,
            start_run=lambda: _start_branch_merge_resolve_run(
                project_id=project_id, merge_id=merge_id, request=request, user_id=user_id,
                provider_id=body.provider_id, provider_pinned=True,
                messages=[body.message], locale=locale,
                write_requested_by_human=apply_requested,
                allow_test_edits=allow_test_edits,
                review_conversation=True,
            ),
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/projects/{project_id}/git/merge/{merge_id}/write-plan-token")
def post_branch_merge_write_plan_token(
    project_id: str, merge_id: int, body: WritePlanBody, request: Request,
):
    auth = _worker_token_for_branch_merge(request, project_id, merge_id)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        return git_service.submit_review_write_plan(
            None, merge_id, plan=body.model_dump(exclude_none=True),
            ai_run_id=auth.get("ai_run_id"), project_id=project_id,
        )
    except GitServiceError as exc:
        return _guard(exc)


# ── Group worktree manual index operations ──────────────

class WorktreeRequestRoute(APIRoute):
    """Bound E2--E6 bodies before JSON decoding, including chunked requests."""
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def bounded(request: Request):
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > 1024 * 1024:
                    return JSONResponse(status_code=413, content={
                        "ok": False, "error": {"code": "request_too_large",
                                              "message": "Worktree request exceeds 1 MiB"}})
                body.extend(chunk)
            # Starlette's body cache is also used by FastAPI's JSON parser.
            request._body = bytes(body)
            return await handler(request)
        return bounded


_worktree_mutations = APIRouter(route_class=WorktreeRequestRoute)


class WorktreePathsBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    paths: list[str] | None = None
    all: bool = False
    worktree_token: str | None = None


@router.get("/groups/{group_id}/git/worktree/status")
def get_group_worktree_status(group_id: str, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied is not None:
        return denied
    from flowgate.infra.git.worktree import manual as worktree_manual
    try:
        return {"ok": True, "result": worktree_manual.worktree_status(group_id)}
    except GitServiceError as exc:
        return _guard(exc)


@_worktree_mutations.post("/groups/{group_id}/git/worktree/stage")
def post_group_worktree_stage(group_id: str, body: WorktreePathsBody, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied is not None:
        return denied
    from flowgate.infra.git.worktree import manual as worktree_manual
    try:
        return {"ok": True, "result": worktree_manual.stage(group_id, **body.model_dump())}
    except GitServiceError as exc:
        return _guard(exc)


@_worktree_mutations.post("/groups/{group_id}/git/worktree/unstage")
def post_group_worktree_unstage(group_id: str, body: WorktreePathsBody, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied is not None:
        return denied
    from flowgate.infra.git.worktree import manual as worktree_manual
    try:
        return {"ok": True, "result": worktree_manual.unstage(group_id, **body.model_dump())}
    except GitServiceError as exc:
        return _guard(exc)


class WorktreeCommitBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    message: str
    worktree_token: str | None = None
    index_token: str | None = None


class WorktreeFilesBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    paths: list[str]
    worktree_token: str | None = None


@_worktree_mutations.post("/groups/{group_id}/git/worktree/commit")
def post_group_worktree_commit(group_id: str, body: WorktreeCommitBody, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied is not None:
        return denied
    from flowgate.infra.git.worktree import manual as worktree_manual
    try:
        return {"ok": True, "result": worktree_manual.commit(group_id, **body.model_dump())}
    except GitServiceError as exc:
        return _guard(exc)


@_worktree_mutations.post("/groups/{group_id}/git/worktree/revert")
def post_group_worktree_revert(group_id: str, body: WorktreeFilesBody, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied is not None:
        return denied
    from flowgate.infra.git.worktree import manual as worktree_manual
    try:
        return {"ok": True, "result": worktree_manual.revert(group_id, **body.model_dump())}
    except GitServiceError as exc:
        return _guard(exc)


@_worktree_mutations.post("/groups/{group_id}/git/worktree/remove")
def post_group_worktree_remove(group_id: str, body: WorktreeFilesBody, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied is not None:
        return denied
    from flowgate.infra.git.worktree import manual as worktree_manual
    try:
        return {"ok": True, "result": worktree_manual.remove(group_id, **body.model_dump())}
    except GitServiceError as exc:
        return _guard(exc)


class CommitSuggestBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    provider_id: str | None = None


@_worktree_mutations.post("/groups/{group_id}/git/worktree/commit-message/suggest")
def post_group_commit_suggest(group_id: str, body: CommitSuggestBody | None = None,
                             user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied is not None:
        return denied
    from flowgate.delivery.gate.merge import commit_suggest
    try:
        return {"ok": True, "result": commit_suggest.suggest(
            group_id, provider_id=body.provider_id if body else None)}
    except GitServiceError as exc:
        return _manual_guard(exc)


class GitExecutionBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    scope: Literal["commit", "merge", "push"]
    target: str | None = None
    message: str = ""
    provider_id: str | None = None
    paths: list[str] | None = None
    all: bool = False
    request_id: str
    resume_from: str | None = None
    commit_remaining: bool = False


@router.get("/groups/{group_id}/git/execution")
def get_git_execution(group_id: str, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied is not None:
        return denied
    from flowgate.infra.git import execution
    try:
        return {"ok": True, "result": {"execution": execution.latest(group_id)}}
    except GitServiceError as exc:
        return _manual_guard(exc)


@_worktree_mutations.post("/groups/{group_id}/git/execution")
def post_git_execution(group_id: str, body: GitExecutionBody, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.write")
    if denied is not None:
        return denied
    if not _UUID_RE.match(body.request_id):
        return _error_response(422, "invalid_request_id", "request_id must be a UUID")
    from flowgate.infra.git import execution
    try:
        return {"ok": True, "result": {"execution": execution.start(
            group_id, **body.model_dump(), user_id=_user_id(user))}}
    except GitServiceError as exc:
        return _manual_guard(exc)


router.include_router(_worktree_mutations)


# ── Manual merge, merge results, follow-up push, fetch-only ──

def _manual_guard(exc: GitServiceError) -> JSONResponse:
    """D#1 §3-1(3): no hidden path in any manual Git error detail."""
    from flowgate.delivery.gate.merge.branches import manual_path_policy
    if exc.details:
        exc.details = manual_path_policy.public_details(exc.details)
    return _guard(exc)


class ManualMergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    target_branch: str | None = None
    push: bool = False


class MergeResultPushBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    merge_id: int | None = None
    merge_commit: str | None = None


class MergeRollbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_local_tip: str | None = None
    target_branch: str | None = None


class FetchRefsBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    group_id: str | None = None


@router.get("/groups/{group_id}/git/manual-merge")
def get_group_manual_merge(group_id: str, target: Optional[str] = None, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied is not None:
        return denied
    from flowgate.delivery.gate.merge.branches import manual as manual_merge
    try:
        return {"ok": True, "result": manual_merge.merge_view(group_id, target)}
    except GitServiceError as exc:
        return _manual_guard(exc)


@router.post("/groups/{group_id}/git/manual-merge")
def post_group_manual_merge(group_id: str, body: ManualMergeBody, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied is not None:
        return denied
    from flowgate.delivery.gate.merge.branches import manual as manual_merge
    try:
        return {"ok": True, "result": manual_merge.request_merge(group_id, body.target_branch, body.push)}
    except GitServiceError as exc:
        return _manual_guard(exc)


@router.get("/groups/{group_id}/git/merge-result")
def get_group_merge_result(group_id: str, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied is not None:
        return denied
    from flowgate.delivery.gate.merge.branches import manual as manual_merge
    try:
        return {"ok": True, "result": manual_merge.merge_results_view(group_id)}
    except GitServiceError as exc:
        return _manual_guard(exc)


@router.post("/groups/{group_id}/git/merge-result/push")
def post_group_merge_result_push(group_id: str, body: MergeResultPushBody, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied is not None:
        return denied
    from flowgate.delivery.gate.merge.branches import manual as manual_merge
    try:
        return {"ok": True, "result": manual_merge.request_result_push(
            group_id, body.merge_id, body.merge_commit)}
    except GitServiceError as exc:
        return _manual_guard(exc)


@router.get("/groups/{group_id}/git/merge-result/rollback")
def get_group_merge_rollback(group_id: str, target: Optional[str] = None, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied is not None:
        return denied
    from flowgate.delivery.gate.merge.branches import rollback
    try:
        return {"ok": True, "result": rollback.preview(group_id, target)}
    except GitServiceError as exc:
        return _manual_guard(exc)


@router.post("/groups/{group_id}/git/merge-result/rollback")
def post_group_merge_rollback(group_id: str, body: MergeRollbackBody, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied is not None:
        return denied
    from flowgate.delivery.gate.merge.branches import rollback
    try:
        return {"ok": True, "result": rollback.execute(group_id, body.expected_local_tip, body.target_branch)}
    except GitServiceError as exc:
        return _manual_guard(exc)


@router.post("/projects/{project_id}/git/fetch-refs")
def post_git_fetch_refs(
    project_id: str,
    body: FetchRefsBody | None = None,
    user=Depends(require_permission("project.git.write", "project_id")),
):
    """Fetch-only refresh: remote-tracking refs move, nothing local does (D#1 §3-7)."""
    from flowgate.infra.git import remote_refresh
    try:
        return {"ok": True, "result": remote_refresh.fetch_refs(project_id, body.group_id if body else None)}
    except GitServiceError as exc:
        return _manual_guard(exc)
