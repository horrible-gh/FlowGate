"""File upload endpoint (multipart + directory structure restoration).

Endpoint:
  POST /api/v1/projects/{project_id}/files/upload

Note:
  Download endpoints are implemented in tree/routes.py.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import os
import re

import anyio.to_thread
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from starlette.requests import Request

from flowgate.account.identity.rbac.permission import has_permission
from flowgate.ai.source.auth_outbound import chat_edge_refusal, is_chat_token, verify_bearer
from flowgate.shared import ai_run_ports

router = APIRouter(prefix="/api/v1", tags=["FileTransfer"])

_MAX_FILE_BYTES = 100 * 1024 * 1024   # 100 MB
_MAX_TOTAL_BYTES = 500 * 1024 * 1024  # 500 MB


# ── Internal Utilities ───────────────────────────────────────────────────────

def _get_src_root(project_id: str, group_id: str | None = None):
    """Returns normalized absolute src_root path for the given project_id.

    0115: delegates to the shared resolver (storage.paths) so an optional
    group_id routes to the group's git worktree when one is registered; the
    group-less call keeps the pre-0115 project-branch behavior unchanged.

    When a group_id IS supplied the resolution is fail-closed.
    The shared resolver falls back to the base checkout whenever a worktree cannot
    be resolved — harmless for the internal callers it was built for, but now that
    the file explorer uploads into a selected group, that fallback would drop the
    user's files into the base checkout under a group-branch tab and dirty it for
    every other group's finalize. Same contract as the src-content editor: resolve
    the group's worktree exactly, or refuse (409).
    """
    from flowgate.infra.storage.paths import resolve_project_src_root

    if group_id:
        from flowgate.workspace.project.repository import groups as _groups
        from flowgate.delivery.gate.merge import review as git_service

        group = _groups.get_by_id(group_id)
        if group is None or group.get("project_id") != project_id:
            raise HTTPException(
                status_code=404,
                detail={"error": {"code": "GROUP_NOT_FOUND", "message": "Group not found in this project"}},
            )
        root, reason = git_service.effective_src_root_ex(project_id, group_id)
        if root is None:
            raise HTTPException(
                status_code=409,
                detail={"error": {
                    "code": "WORKTREE_UNAVAILABLE",
                    "message": f"Group worktree is unavailable ({reason}); base checkout was not used",
                }},
            )
        return root.resolve()

    root = resolve_project_src_root(project_id)
    if root is None:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "PROJECT_NOT_FOUND", "message": "Project not found"}},
        )
    return root


def _is_valid_relative_path(path: str) -> bool:
    """Validates a relative path.

    - Empty string (project root) is allowed.
    - Rejects ``..`` segments, absolute paths, and drive prefixes.
    """
    if not path:
        return True
    normalized = path.replace("\\", "/")
    if normalized.startswith("/"):
        return False
    if re.match(r"^[A-Za-z]:", normalized):
        return False
    for seg in normalized.split("/"):
        if seg == "..":
            return False
    return True


def _is_safe_filename_path(relative_filename: str) -> bool:
    """Checks path segment safety within a filename.

    Rejects empty segments, ``.``, ``..``, and drive prefixes.
    """
    for part in relative_filename.split("/"):
        if part in ("", ".", ".."):
            return False
        if re.match(r"^[A-Za-z]:", part):
            return False
    return True


def _under_root(full_path: str, root: str) -> bool:
    """Returns True if full_path is under root (prefix check including os.sep)."""
    root_prefix = root if root.endswith(os.sep) else root + os.sep
    return full_path.startswith(root_prefix) or full_path == root


def _save_file(full_path_str: str, data: bytes) -> None:
    """Create intermediate directories and write one uploaded file (overwrite).

    Split out of upload_files so the blocking mkdir +
    write can be pushed through anyio.to_thread. Run on the event loop it froze
    every other request for the duration of the write — up to 100 MB per file and
    500 MB per request.
    """
    with document_write_ports.write_paths([full_path_str]):
        os.makedirs(os.path.dirname(full_path_str), exist_ok=True)
        with open(full_path_str, "wb") as fh:
            fh.write(data)


def _save_all(auth: dict, files) -> None:
    """Save the uploaded ``(path, data)`` in order. A chat AI changed the source once one of them is saved, unless every
    file already held the same bytes; the files saved before a failure count."""
    changed = False
    try:
        for path, data in files:
            same = is_chat_token(auth) and _holds(path, data)
            _save_file(path, data)
            changed = changed or not same
    finally:
        if changed:
            ai_run_ports.chat_edge_source_changed(auth)


def _holds(path: str, data: bytes) -> bool:
    try:
        if os.path.getsize(path) != len(data):
            return False
        with open(path, "rb") as file:
            return file.read() == data
    except OSError:
        return False


def _err(status: int, code: str, message: str) -> JSONResponse:
    """Structured error response."""
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _check_project_auth(request: Request, project_id: str):
    """Verifies Bearer token and checks project_id permissions.

    - Worker token: project.document.read is verified inside verify_bearer() against the token's project.
    - User JWT: after verify_bearer() verification, additionally checks project.storage.write for the requested project_id.

    On success: returns token_rec dict.
    On failure: returns JSONResponse (caller must return immediately).
    """
    token_rec = verify_bearer(request)
    if isinstance(token_rec, JSONResponse):
        return token_rec
    from flowgate.flow.graph.ports import graph_source_hooks
    try:
        graph_source_hooks.reject_group_source(token_rec, "file_transfer")
    except graph_source_hooks.GraphSourceError as exc:
        return _err(409, exc.code, exc.message)

    if token_rec.get("_is_user_jwt"):
        user_id: str = token_rec["issued_to"]
        if not has_permission(user_id, project_id, "project.storage.write"):
            return _err(403, "FORBIDDEN", "Insufficient permissions for this action")

    return token_rec


# ── Endpoint ─────────────────────────────────────────────────────

@router.post("/projects/{project_id}/files/upload", response_class=JSONResponse)
async def upload_files(request: Request, project_id: str):
    """Upload files, applying one atomic TR2 ownership preflight for group worktrees."""
    auth_result = _check_project_auth(request, project_id)
    if isinstance(auth_result, JSONResponse):
        return auth_result

    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > _MAX_TOTAL_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"error": {"code": "PAYLOAD_TOO_LARGE", "message": "Request size exceeds 500 MB"}},
                )
        except ValueError:
            pass

    form = await request.form()
    target_path = str(form.get("target_path") or "").strip()
    file_fields = form.getlist("files[]")
    if not file_fields:
        return JSONResponse(
            status_code=400,
            content={"error": {"code": "INVALID_PARAM", "message": "files[] field is empty"}},
        )
    if not _is_valid_relative_path(target_path):
        return JSONResponse(
            status_code=400,
            content={"error": {"code": "INVALID_PARAM", "message": "target_path is invalid"}},
        )

    group_id = str(form.get("group_id") or "").strip() or None
    uploaded = []
    skipped = []
    total_bytes = 0
    pending: list[tuple[str, bytes, int]] = []

    for upload in file_fields:
        if not hasattr(upload, "filename"):
            continue
        raw_filename = upload.filename or ""
        relative_filename = raw_filename.replace("\\", "/").lstrip("/")
        if not relative_filename or not _is_safe_filename_path(relative_filename):
            skipped.append({"path": raw_filename, "reason": "PATH_TRAVERSAL"})
            continue

        combined_rel = (
            target_path.replace("\\", "/").rstrip("/") + "/" + relative_filename
            if target_path else relative_filename
        )
        data = await upload.read()
        file_size = len(data)
        if file_size > _MAX_FILE_BYTES:
            return JSONResponse(
                status_code=413,
                content={"error": {"code": "PAYLOAD_TOO_LARGE", "message": "Single file exceeds 100 MB"}},
            )
        total_bytes += file_size
        if total_bytes > _MAX_TOTAL_BYTES:
            return JSONResponse(
                status_code=413,
                content={"error": {"code": "PAYLOAD_TOO_LARGE", "message": "Total request size exceeds 500 MB"}},
            )
        pending.append((combined_rel, data, file_size))

    refused = await anyio.to_thread.run_sync(chat_edge_refusal, auth_result, True)
    if refused is not None:
        return refused
    if group_id:
        from flowgate.delivery.report.tr2 import file_policy as tr2_policy

        def save_group_batch():
            with tr2_policy.general_source_mutation(
                project_id,
                group_id,
                exact_paths=[rel for rel, _data, _size in pending],
                allow_missing_leaf=True,
            ) as mutation:
                saves = list(zip(mutation.exact_targets, pending))
                with document_write_ports.write_paths([target for _canonical, target in mutation.exact_targets]):
                    _save_all(auth_result, [(str(target), data) for (_canonical, target), (_rel, data, _size) in saves])
            return [{"path": canonical, "size": file_size}
                    for (canonical, _target), (_rel, _data, file_size) in saves]

        try:
            uploaded.extend(await anyio.to_thread.run_sync(save_group_batch))
        except tr2_policy.Tr2FilePolicyError as exc:
            status = 409 if exc.code in {
                tr2_policy.TR2_MANAGED_FILE,
                tr2_policy.SOURCE_MUTATION_BUSY,
                tr2_policy.SOURCE_WORKTREE_UNAVAILABLE,
            } else 400
            return JSONResponse(
                status_code=status,
                content={"error": {
                    "code": exc.code,
                    "message": (
                        "TR2-managed source paths can only be changed through TR2"
                        if exc.code == tr2_policy.TR2_MANAGED_FILE
                        else "Source mutation path is not allowed"
                    ),
                    "details": exc.details,
                }},
            )
        return {"uploaded": uploaded, "skipped": skipped}

    src_root_path = await anyio.to_thread.run_sync(_get_src_root, project_id, None)
    root_str = str(src_root_path)
    targets = []
    for combined_rel, data, file_size in pending:
        full_path_str = os.path.realpath(os.path.join(root_str, combined_rel))
        if not _under_root(full_path_str, root_str):
            skipped.append({"path": combined_rel, "reason": "PATH_TRAVERSAL"})
            continue
        targets.append((full_path_str, data, file_size))

    def save_batch():
        with document_write_ports.write_paths([target for target, _data, _size in targets]):
            _save_all(auth_result, [(target, data) for target, data, _size in targets])
        return [{"path": os.path.relpath(target, root_str).replace("\\", "/"), "size": file_size}
                for target, _data, file_size in targets]

    uploaded.extend(await anyio.to_thread.run_sync(save_batch))

    return {"uploaded": uploaded, "skipped": skipped}
