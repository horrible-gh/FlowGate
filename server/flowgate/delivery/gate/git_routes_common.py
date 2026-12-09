"""Git integration API: shared router, error helpers and group permission check.

Split out of git_routes; the route paths and registration order are unchanged.
"""
from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from flowgate.account.identity.rbac.decorators import _has_permission
from flowgate.ai.source.auth_outbound import verify_bearer  # noqa: F401 -- shared by the split route files
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.merge.review import GitServiceError
from flowgate.infra.git.credentials import git_error_envelope
from flowgate.workspace.project.templates import provision as template_provision  # noqa: F401 -- shared by the split route files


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


def _user_id(user: dict) -> str:
    return user.get("user_id") or user.get("id") or user.get("email") or "unknown"
