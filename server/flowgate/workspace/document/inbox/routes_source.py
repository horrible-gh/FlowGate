"""Editable source routes of the inbound endpoint: read and save a project or group source file, restore a
deleted group file and read a group blob.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
import pathlib
import re
from typing import Optional

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

from flowgate.workspace.project.repository import groups as db_groups
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.account.identity.rbac.decorators import require_permission
from flowgate.delivery.gate.merge import review as git_service

from flowgate.workspace.document.inbox.routes_common import document_write_ports, router


# ── Editable source content ─────────────────────────────────────────────────
#
# This router is registered before the legacy tree/git routers. Keeping the
# compatibility URL here lets source-file editing gain a group-aware contract
# without changing base-checkout callers: no group_id means the established base
# checkout, while a supplied group_id is resolved strictly to that group's live
# worktree and can never fall back to the base checkout.

class EditableSourceUpdate(BaseModel):
    content: str


class DeletedGroupFileRestore(BaseModel):
    path: str


def _editable_source_root(project_id: str, group_id: Optional[str]) -> tuple[pathlib.Path, Optional[str]]:
    from flowgate.delivery.gate.merge import review as git_service

    if group_id:
        group = db_groups.get_by_id(group_id)
        if group is None or group.get("project_id") != project_id:
            raise HTTPException(status_code=404, detail="Group not found in this project")
        root, reason = git_service.effective_src_root_ex(project_id, group_id)
        if root is None:
            raise HTTPException(
                status_code=409,
                detail=f"Group worktree is unavailable ({reason}); base checkout was not used",
            )
        return root.resolve(), group_id

    project = db_projects.get_by_id(project_id)
    project_name = (project.get("project_name") or "").strip() if project else ""
    settings = db_projects.get_settings(project_id)
    branch = (settings.get("branch") or "main").strip() if settings else "main"
    if not project_name:
        raise HTTPException(status_code=404, detail="Not found")
    # Resolve through the storage module at call time so deployments/tests that
    # redirect the configured source root keep the same compatibility seam as
    # the legacy src-content handler.
    from flowgate.infra.storage import paths as storage_paths
    base_branch = git_service.base_branch_for(project_id) or branch
    return storage_paths.src_root(project_name, base_branch).resolve(), None


def _editable_source_path(
    project_id: str, path: str, group_id: Optional[str]
) -> tuple[pathlib.Path, pathlib.Path, Optional[str]]:
    root, resolved_group_id = _editable_source_root(project_id, group_id)
    normalized = path.replace("\\", "/")
    parts = normalized.split("/")
    if (
        not normalized
        or normalized.startswith("/")
        or (len(normalized) >= 2 and normalized[1] == ":")
        or ".." in parts
    ):
        raise HTTPException(status_code=403, detail="Forbidden")

    candidate = root.joinpath(*parts)
    current = root
    try:
        candidate.relative_to(root)
        for part in candidate.relative_to(root).parts:
            current = current / part
            if current.is_symlink():
                raise HTTPException(status_code=400, detail="Symbolic links are not allowed")
        resolved = candidate.resolve()
        resolved.relative_to(root)
    except HTTPException:
        raise
    except (ValueError, OSError):
        raise HTTPException(status_code=403, detail="Forbidden")
    return resolved, root, resolved_group_id


def _source_etag(raw: bytes) -> str:
    return f'"{hashlib.sha256(raw).hexdigest()}"'


def _source_group_meta(project_id: str, group_id: str) -> dict:
    from flowgate.delivery.gate.merge import review as git_service

    try:
        _base_root, branch, commit = git_service.resolve_group_ref(project_id, group_id)
    except Exception:
        branch, commit = None, None
    return {"group_id": group_id, "branch": branch, "commit": commit}


def _emit_source_edit_refresh(project_id: str, group_id: Optional[str], path: str) -> None:
    """Best-effort refresh for other tabs/browsers after a direct source edit."""
    try:
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )
        from flowgate.infra.events.event_types import EventType

        broadcast_event_threadsafe(FlowEvent(
            event_type=EventType.FILE_EXPLORER_REFRESH,
            payload={"operation": "updated", "source": "direct_edit", "path": path},
            audience="*",
            project=project_id,
            group_id=group_id,
            doc_id=None,
        ))
    except Exception:
        pass


@router.api_route(
    "/projects/{project_id}/files/src-content",
    methods=["GET", "HEAD"],
    response_class=PlainTextResponse,
)
def get_editable_source_content(
    request: Request,
    project_id: str,
    path: str = Query(..., description="relative path from source root"),
    group_id: Optional[str] = Query(None, description="target group worktree"),
    user=Depends(require_permission("project.git.read", "project_id")),
):
    """Read current source content from the base checkout or an exact group worktree."""
    full_path, _root, resolved_group_id = _editable_source_path(project_id, path, group_id)
    if not full_path.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    raw = full_path.read_bytes()
    headers = {
        "Content-Length": str(len(raw)),
        "ETag": _source_etag(raw),
    }
    if resolved_group_id:
        headers["X-FlowGate-Group-Id"] = resolved_group_id
    if request.method == "HEAD":
        return PlainTextResponse("", headers=headers)
    return PlainTextResponse(raw.decode("utf-8", errors="replace"), headers=headers)


@router.patch("/projects/{project_id}/files/src-content", response_class=JSONResponse)
def update_editable_source_content(
    request: Request,
    project_id: str,
    body: EditableSourceUpdate,
    path: str = Query(..., description="relative path from source root"),
    group_id: Optional[str] = Query(None, description="target group worktree"),
    user=Depends(require_permission("project.git.write", "project_id")),
):
    """Update an existing source file, fail-closed when a group worktree is requested."""
    full_path, _root, resolved_group_id = _editable_source_path(project_id, path, group_id)
    if not full_path.is_file():
        raise HTTPException(status_code=404, detail="Not found")

    before = full_path.read_bytes()
    if_match = (request.headers.get("if-match") or "").strip()
    if if_match and if_match != _source_etag(before):
        raise HTTPException(
            status_code=409,
            detail="File changed since it was opened; reload before saving",
        )

    encoded = body.content.encode("utf-8")
    document_write_ports.write_gate("paths", [full_path], lambda: full_path.write_bytes(encoded))
    _emit_source_edit_refresh(project_id, resolved_group_id, path)

    response: dict = {
        "path": path,
        "content_length": len(body.content),
        "etag": _source_etag(encoded),
    }
    if resolved_group_id:
        response["group_git"] = _source_group_meta(project_id, resolved_group_id)
    else:
        from flowgate.delivery.gate.merge import review as git_service
        base_git = git_service.base_checkout_dirty_status(project_id)
        # Preserve the established src-content response shape. Untracked files
        # are refreshed through the project status endpoint, not this existing-file edit.
        base_git.pop("untracked", None)
        response["base_git"] = base_git
    return response


def _group_path_is_deleted(project_id: str, group_id: str, path: str) -> bool:
    """Best-effort deletion check for stale/forged group blob requests."""
    from flowgate.delivery.gate.merge import review as git_service

    normalized = path.replace("\\", "/")
    try:
        payload = git_service.read_group_changes(project_id, group_id)
    except Exception:
        return False
    return any(
        change.get("path", "").replace("\\", "/") == normalized
        and change.get("status") == "D"
        for change in payload.get("data", {}).get("changes", [])
    )


@router.post("/projects/{project_id}/git/groups/{group_id}/restore")
def restore_deleted_group_file(
    project_id: str,
    group_id: str,
    body: DeletedGroupFileRestore,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    """Restore one deleted tracked file from the group's current HEAD."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.delivery.report.tr2 import file_policy as tr2_policy

    normalized = body.path.replace("\\", "/")
    try:
        with tr2_policy.general_source_mutation(
            project_id,
            group_id,
            exact_paths=[normalized],
            allow_missing_leaf=True,
        ) as mutation:
            full_path = mutation.exact_targets[0][1]
            root = mutation.root
            if not _group_path_is_deleted(project_id, group_id, normalized):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "FILE_NOT_DELETED",
                        "message": "File is not deleted in this group",
                    },
                )

            proc = git_service._run_git(
                ["checkout", "HEAD", "--", normalized],
                cwd=root,
            )
            if proc.returncode != 0 or not full_path.is_file():
                raise HTTPException(
                    status_code=500,
                    detail={
                        "code": "RESTORE_FAILED",
                        "message": "Failed to restore the deleted file",
                    },
                )
    except tr2_policy.Tr2FilePolicyError as exc:
        status = 409 if exc.code in {
            tr2_policy.TR2_MANAGED_FILE,
            tr2_policy.SOURCE_MUTATION_BUSY,
            tr2_policy.SOURCE_WORKTREE_UNAVAILABLE,
        } else 400
        raise HTTPException(status_code=status, detail=exc.details)

    _emit_source_edit_refresh(project_id, group_id, normalized)
    return {
        "ok": True,
        "data": {
            "group_id": group_id,
            "path": normalized,
            "restored": True,
        },
    }


@router.get("/projects/{project_id}/git/groups/{group_id}/blob")
def get_editable_group_blob(
    project_id: str,
    group_id: str,
    path: str,
    ref: Optional[str] = None,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    """Return the latest group-worktree bytes so unstaged tracked edits stay visible."""
    if ref and not re.fullmatch(r"[0-9a-fA-F]{40}", ref):
        raise HTTPException(status_code=400, detail="ref must be a full 40-hex commit sha")
    full_path, _root, _resolved_group_id = _editable_source_path(
        project_id, path, group_id
    )
    if not full_path.is_file():
        # a deleted path still exists in the
        # branch HEAD tree, so a stale editor tab can ask for it even though the
        # group worktree no longer has bytes. Distinguish that intentional deletion
        # from an unknown path and never fall back to the committed blob.
        if _group_path_is_deleted(project_id, group_id, path):
            raise HTTPException(
                status_code=410,
                detail={"code": "FILE_DELETED", "message": "File was deleted in this group"},
            )
        raise HTTPException(status_code=404, detail="Not found")

    from flowgate.delivery.gate.merge import review as git_service

    size = full_path.stat().st_size
    with full_path.open("rb") as handle:
        head = handle.read(git_service.BLOB_MAX_RETURN_BYTES)
    meta = _source_group_meta(project_id, group_id)
    if b"\x00" in head[:git_service.BLOB_BINARY_SNIFF_BYTES]:
        return {"ok": True, "data": {
            **meta,
            "path": path,
            "size": size,
            "binary": True,
            "truncated": False,
            "encoding": None,
            "content": None,
            "worktree": True,
        }}
    return {"ok": True, "data": {
        **meta,
        "path": path,
        "size": size,
        "binary": False,
        "truncated": size > git_service.BLOB_MAX_RETURN_BYTES,
        "encoding": "utf-8",
        "content": head.decode("utf-8", errors="replace"),
        "worktree": True,
    }}
