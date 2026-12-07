"""Projects, created the way the project create route does."""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)


def create_project(owner: dict, *, project_id: str | None = None, name: str | None = None,
                   description: str = "", color: str | None = None,
                   workspace_id: str | None = None) -> dict:
    """Create an active project in ``owner``'s workspace (the default workspace when not given)."""
    from flowgate.account.identity.workspaces import service as workspaces
    from flowgate.workspace.project.repository import projects

    number = next(_numbers)
    project_id = project_id or f"proj{number}"
    workspace = workspaces.resolve_create_workspace(owner, workspace_id)
    row = projects.create({
        "project_id": project_id,
        "project_name": name or f"Project {number}",
        "description": description,
        "color": color,
        "is_active": 1,
    })
    workspaces.on_project_created(owner, project_id, workspace)
    return projects.get_by_id(project_id) or row
