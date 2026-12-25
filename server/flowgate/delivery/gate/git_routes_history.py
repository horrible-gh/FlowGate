"""Git integration API: the project's commit history."""
from __future__ import annotations

from typing import Optional

from fastapi import Depends, Query

from flowgate.account.identity.rbac.decorators import require_permission
from flowgate.delivery.gate.git_routes_common import _guard, router
from flowgate.delivery.gate.merge.branches import history
from flowgate.delivery.gate.merge.review import GitServiceError


@router.get("/projects/{project_id}/git/history")
def get_git_history(
    project_id: str,
    base: Optional[str] = None,
    limit: int = Query(history.DEFAULT_LIMIT, ge=1, le=history.MAX_LIMIT),
    cursor: Optional[str] = None,
    user=Depends(require_permission("project.git.read", "project_id")),
):
    try:
        return history.read_history(project_id, limit, cursor, base)
    except GitServiceError as exc:
        return _guard(exc)
