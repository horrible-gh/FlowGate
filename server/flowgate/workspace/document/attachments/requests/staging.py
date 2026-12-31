"""Staging area of AI attachment upload requests: the shared constants, the request error, small helpers and the
server-owned staging folders.

Split out of ``service.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from flowgate.infra.storage import records
from flowgate.workspace.document.attachments.constants import (
    ATTACH_COPY_CHUNK_BYTES,
)
from flowgate.workspace.document.attachments.naming import (
    sanitize_path_component,
)

logger = logging.getLogger("flow_gate.attachment_requests")

ID_PREFIX = "aur_"
BLOB_NAME = "blob"
BACKUP_NAME = "previous"
EVENT = "attachment_request_updated"
NOTE_MAX_CHARS = 500
RESERVED_PREFIX = "__wp_pre_instruction__"
CARD_SCOPES = ("new", "edit", "review")
REQUEST_KINDS = ("read", "read_write")
ORPHAN_GRACE_SEC = 3600
SWEEP_INTERVAL_SEC = 600
DECISIONS = ("approve", "reject")
CONFLICT_MODES = ("keep_both", "overwrite")
# Raster images a browser renders as an image and never as a document; recognised by their
# magic bytes, not by the extension the AI chose.
_IMAGE_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)
_JST = timezone(timedelta(hours=9))
_O_BINARY = getattr(os, "O_BINARY", 0)


class RequestError(Exception):
    """One refused request operation: HTTP status + stable code + message (+ details)."""

    def __init__(self, status: int, code: str, message: Optional[str] = None, **details: Any):
        super().__init__(message or code)
        self.status = int(status)
        self.code = code
        self.message = message or code
        self.details = {k: v for k, v in details.items() if v is not None}

    def body(self) -> dict:
        error = {"code": self.code, "message": self.message}
        if self.details:
            error["details"] = self.details
        return {"ok": False, "error": error}


# ── small helpers ────────────────────────────────────────────────────────────

def _later(days: int) -> str:
    return (datetime.now(_JST) + timedelta(days=int(days))).isoformat(timespec="seconds")


def _new_id() -> str:
    return f"{ID_PREFIX}{uuid.uuid4().hex[:24]}"


def _valid_id(request_id: Any) -> bool:
    return (isinstance(request_id, str) and request_id.startswith(ID_PREFIX)
            and len(request_id) == len(ID_PREFIX) + 24
            and all(ch in "0123456789abcdef" for ch in request_id[len(ID_PREFIX):]))


def _emit(row: Optional[dict]) -> None:
    """Invalidation signal for screens (never an authoritative payload)."""
    if not row:
        return
    try:
        from flowgate.delivery.gate.merge import review as git_service

        git_service._emit(EVENT, row["project_id"], row["group_id"], {
            "project_id": row["project_id"], "group_id": row["group_id"],
            "doc_id": row.get("source_doc_id") if row.get("origin") == "chat" else None,
            "flow_id": row.get("target_flow_id"), "node_key": row.get("target_node_key"),
            "target_doc_id": row.get("target_doc_id"), "request_id": row["request_id"],
            "status": row["status"], "origin": row.get("origin"), "ai_run_id": row.get("ai_run_id"),
            "graph_run_id": row.get("graph_run_id"),
        })
    except Exception:
        logger.debug("attachment request event failed", exc_info=True)


def has_permission(user: Optional[dict], permission: str, project_id: Optional[str]) -> bool:
    """The shared judgment on the stored project (membership first, then the permission)."""
    if not user:
        return False
    from flowgate.account.identity.rbac import access

    return access.can(user, project_id, permission)


def require_permission(user: Optional[dict], permission: str, project_id: Optional[str]) -> None:
    if not has_permission(user, permission, project_id):
        raise RequestError(403, "attachment_request_forbidden",
                           f"{permission} is required on this project", permission=permission)


def _user_id(user: Optional[dict]) -> Optional[str]:
    return (user or {}).get("user_id") or (user or {}).get("id")


# ── staging area (server-owned, outside every token scratch) ────────────────

def staging_roots(project_id: str) -> tuple[Path, Path]:
    """The project's folder under ``records/`` and the older one."""
    from flowgate.infra.storage import paths as storage_paths

    return records.locations(storage_paths.get_storage_root(project_id), records.ATTACHMENT_REQUESTS,
                             sanitize_path_component(project_id))


def staging_root(project_id: str) -> Path:
    return staging_roots(project_id)[0]


def _inside_jail(path: Path, project_id: str) -> Path:
    from flowgate.workspace.document.attachments.locator import within_storage_jail

    if not within_storage_jail(path, project_id):
        raise RequestError(403, "attachment_request_storage_outside_root",
                           "the staging location resolves outside the storage root")
    return path


def staging_copies(project_id: str, request_id: str) -> tuple[Path, Path]:
    """The request's folder under ``records/`` and the older one."""
    if not _valid_id(request_id):
        raise RequestError(422, "attachment_request_invalid", "invalid request id")
    current, older = staging_roots(project_id)
    return current / request_id, older / request_id


def staging_dir(project_id: str, request_id: str) -> Path:
    """Where the request's new files are written."""
    return _inside_jail(staging_copies(project_id, request_id)[0], project_id)


def staged_path(project_id: str, request_id: str, name: str) -> Path:
    """Where a file of the request is read."""
    current, older = staging_copies(project_id, request_id)
    return _inside_jail(records.pick(current / name, older / name), project_id)


def _no_links(path: Path, stop: Path) -> bool:
    """No component between ``stop`` (exclusive) and ``path`` is a link."""
    current = path
    while True:
        if current.is_symlink():
            return False
        if current == stop or current.parent == current:
            return True
        current = current.parent


def staged_file(row: dict) -> Path:
    """The staged blob of a row, recomputed from its id (the stored path is only cross-checked)."""
    path = staged_path(row["project_id"], row["request_id"], BLOB_NAME)
    if not _no_links(path, path.parents[2]):
        raise RequestError(403, "attachment_request_storage_outside_root", "the staged file path is a link")
    return path


def _remove_staging(project_id: str, request_id: str, *, keep_backup: bool = False) -> None:
    try:
        copies = staging_copies(project_id, request_id)
    except RequestError:
        return
    for directory in reversed(copies):
        _remove_folder(directory, project_id, keep_backup)


def _remove_folder(directory: Path, project_id: str, keep_backup: bool) -> None:
    try:
        _inside_jail(directory, project_id)
    except RequestError:
        return
    if not directory.exists() or directory.is_symlink():
        return
    for child in list(directory.iterdir()):
        if keep_backup and child.name == BACKUP_NAME:
            continue
        try:
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink()
        except OSError:
            logger.warning("staged file removal failed: %s", child, exc_info=True)
    try:
        directory.rmdir()
    except OSError:
        pass


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(ATTACH_COPY_CHUNK_BYTES)
            if not chunk:
                break
            size += len(chunk)
            digest.update(chunk)
    return digest.hexdigest(), size
