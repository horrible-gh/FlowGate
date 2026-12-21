"""Parts of the workflow router that its route modules share.

The routers, the permission lookup on the target's stored project, the disposed-group and AI-run guards, and the
request schemas. The route modules register on ``router`` / ``rpc_router`` here, and ``routes`` imports all of it
back; this module imports none of them.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.workspace.document.workflow import process as process_service

router = APIRouter(prefix="/api/v1", tags=["workflow"])
rpc_router = APIRouter(prefix="/api/v1", tags=["workflow"])


def _parse_rejection_history(raw: Any) -> list:
    """Convert the DB rejection_history JSON string to a Python list; return an empty list on parse failure."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


# ── Workflow permission lookup ────────────────────────────────────────────────
# The workflow pipeline speaks dotted permission names. `_get_user_permissions` is
# the ceiling a user may ever hold; `_project_permissions` narrows it to what the
# real RBAC grant (rbac.access.can) allows on the target's stored project.

_ADMIN_WORKFLOW_PERMISSIONS = frozenset({
    "project.group.manage",
    "document.create",
    "document.read",
    "document.update",
    "document.approve",
    "document.reject",
    "document.delete",
    "document.delete.own.draft",
    "own.draft",
})

# Project group management follows the target project RBAC grant.
# Document approve/reject retain their existing workflow ceiling.
_MEMBER_WORKFLOW_CEILING = frozenset({
    "project.group.manage",
    "document.create",
    "document.read",
    "document.update",
    "own.draft",
    "document.delete.own.draft",
})

# Which RBAC permission on the project unlocks which workflow names.
_RBAC_TO_WORKFLOW = {
    "project.group.manage": ("project.group.manage",),
    "project.document.create": ("document.create",),
    "project.document.read": ("document.read",),
    "project.document.update": ("document.update", "own.draft", "document.delete.own.draft"),
}


def _get_user_permissions(user: dict) -> set[str]:
    """The most a user may hold on any project (administrators: everything)."""
    if user.get("is_admin"):
        return set(_ADMIN_WORKFLOW_PERMISSIONS)
    return set(_MEMBER_WORKFLOW_CEILING)


def _project_permissions(user: dict, project_id: Optional[str]) -> set[str]:
    """The caller's workflow permissions on ``project_id``.

    Administrators keep the full set. Anyone else only gets the names their
    project role grants on that exact project, so a non-member (or an unknown
    target) gets nothing.
    """
    from flowgate.account.identity.rbac import access

    ceiling = _get_user_permissions(user)
    if access.is_admin(user):
        return ceiling
    if not project_id:
        return set()
    granted: set[str] = set()
    for rbac_permission, names in _RBAC_TO_WORKFLOW.items():
        if access.can(user, project_id, rbac_permission):
            granted.update(names)
    return ceiling & granted


def _member_permissions(user: dict, project_id: Optional[str]) -> set[str]:
    """``_project_permissions`` that refuses a caller with no grant on the project.

    Transition rules may let an action through with an empty requirement, so the
    transition endpoints refuse a non-member before the pipeline runs.
    """
    granted = _project_permissions(user, project_id)
    if not granted:
        raise HTTPException(status_code=403, detail="Forbidden")
    return granted


def _group_project(group_id: Optional[str]) -> Optional[str]:
    """The stored project of a group (None when the group does not exist)."""
    row = db_groups.get_by_id(group_id) if group_id else None
    return (row or {}).get("project_id") or None


def _doc_project(doc_id: Optional[str]) -> Optional[str]:
    """The stored project of a document (None when the document does not exist)."""
    row = db_docs.get_by_id(doc_id) if doc_id else None
    return (row or {}).get("project_id") or None


# ── Disposed-group action guard ──────────────────────────
# The review feedback asked for an authoritative server-side block on actions
# against documents in a disposed (DC) group — hiding the action bar client-side
# is UX only and can be bypassed by a stale tab that never received the SSE
# refresh. Every forward workflow action endpoint calls this so the disposed
# group's documents are inert regardless of client state ("reject even if an action is taken").

def _guard_group_not_disposed(doc: Optional[dict], doc_id: str) -> None:
    """Raise 409 group_disposed when the document's group has been disposed.

    No-op for live groups and for unknown documents (the caller's own 404 path
    handles a missing document). The check is centralized in process_service so
    the dashboard exclusion, the document-detail flag, and this guard share one
    definition of "disposed".
    """
    group_id = (doc or {}).get("group_id")
    if group_id and process_service.is_group_disposed(group_id):
        raise HTTPException(
            status_code=409,
            detail=f"group_disposed: {doc_id} belongs to a disposed group",
        )


def _guard_group_not_ai_running(doc: Optional[dict], doc_id: str) -> None:
    """Compatibility entry point backed by the authoritative DB mutation policy."""
    from flowgate.workspace.document.core.mutation_policy import (
        assert_group_mutation_allowed,
        human_principal,
    )

    assert_group_mutation_allowed(
        (doc or {}).get("group_id"), human_principal(), f"workflow mutation: {doc_id}"
    )

# ── Request/response schemas ──────────────────────────────────────────────────

class GroupCreateRequest(BaseModel):
    project_id: str
    module: str = "none"
    title: str
    group_id: Optional[str] = None   # Auto-reserved when omitted
    parent_id: Optional[str] = None
    priority: Optional[str] = None
    # Durable first-worktree source. Immutable after group creation; omitted
    # legacy callers resolve through project_git_config.base_branch.
    work_base_ref: Optional[str] = None
    # True = the server also places the Flow's requirement (R) start card (its R document and the Graph
    # draft's start card) before answering; a failure fails the whole create. Only the desktop "New Flow" sends
    # it; mobile / API / chat creates leave it false and get no card.
    with_requirement: bool = False


class GroupUpdateRequest(BaseModel):
    graph_execution_limit: Optional[int] = Field(default=None, strict=True, gt=0)
    title: Optional[str] = None
    priority: Optional[str] = None
    module: Optional[str] = None


class GroupTransitionRequest(BaseModel):
    comment: Optional[str] = None


class DocumentTransitionRequest(BaseModel):
    comment: Optional[str] = None
    expected_revision: Optional[int] = None
    request_key: Optional[str] = None
    expected_command_admission_fingerprint: Optional[str] = None


class RejectionReasonRequest(BaseModel):
    reason: str


class DocumentBodyRequest(BaseModel):
    doc_id: str
    comment: Optional[str] = None
    expected_revision: Optional[int] = None
    request_key: Optional[str] = None
    expected_command_admission_fingerprint: Optional[str] = None
    # final-approval git ride-along (merge/push/wait).
    # Only honored on approve of a git-active group's AC document.
    git_action: Optional[str] = None
    # the local branch the git_action's merge lands
    # on. Omitted → the project base (legacy behavior). Validated server-side.
    git_target_branch: Optional[str] = None


class RejectionReasonBodyRequest(BaseModel):
    doc_id: str
    reason: str


class OrphanRecoveryRequest(BaseModel):
    item_seq: Optional[int] = None


class RegisterResultBodyRequest(BaseModel):
    doc_id: str
