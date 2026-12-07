"""Flows (groups), created through the group creation service."""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)


def create_flow(project: dict, *, title: str | None = None, module: str = "none",
                priority: str | None = None) -> dict:
    """Create a Flow in ``project`` and return its group row (``group_id`` is the Flow id)."""
    from flowgate.workspace.document.workflow import process
    from flowgate.workspace.project.repository import groups

    result = process.create_group(
        project_id=project["project_id"],
        title=title or f"Flow {next(_numbers)}",
        module=module,
        priority=priority,
    )
    if result.get("status") != "success":
        raise AssertionError(f"create_group failed: {result}")
    return groups.get_by_id(result["group_id"])
