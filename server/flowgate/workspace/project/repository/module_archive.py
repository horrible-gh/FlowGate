"""A Group's archive mark (``project_modules.archived_at / archived_by``)."""
from __future__ import annotations

from typing import Optional

from flowgate.infra.db.connection import get_store, now_iso

NOT_FOUND = "module_not_found"
ALREADY_ARCHIVED = "already_archived"
NOT_ARCHIVED = "not_archived"


def get(project_id: str, module: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM project_modules WHERE project_id = ? AND name = ?", [project_id, module],
    )


def exists(project_id: str, module: str) -> bool:
    """A Group with its own row, or one known only through ``groups.module``."""
    if get(project_id, module) is not None:
        return True
    return get_store()._fetch_one(
        "SELECT 1 AS hit FROM groups WHERE project_id = ? AND module = ? LIMIT 1", [project_id, module],
    ) is not None


def is_archived(project_id: str, module: str) -> bool:
    row = get(project_id, module)
    return row is not None and row.get("archived_at") is not None


def archived_names(project_id: str) -> set[str]:
    rows = get_store()._fetch_all(
        "SELECT name FROM project_modules WHERE project_id = ? AND archived_at IS NOT NULL", [project_id],
    )
    return {row["name"] for row in rows}


def set_archive(project_id: str, module: str, archived: bool, actor: Optional[str]) -> Optional[str]:
    """One conditional write. Returns why nothing was written (``module_not_found``, ``already_archived``,
    ``not_archived``), else None. A Group known only through ``groups.module`` gets its row on its first archive."""
    store = get_store()
    now = now_iso()
    if get(project_id, module) is None:
        if not exists(project_id, module):
            return NOT_FOUND
        if not archived:
            return NOT_ARCHIVED
        store._execute(
            "INSERT INTO project_modules (module_id, project_id, name, title, created_at, updated_at, "
            "archived_at, archived_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [f"{project_id}:{module}", project_id, module, module, now, now, now, actor],
        )
        return None
    if archived:
        if store._execute_affected(
            "UPDATE project_modules SET archived_at = ?, archived_by = ? "
            "WHERE project_id = ? AND name = ? AND archived_at IS NULL",
            [now, actor, project_id, module],
        ) == 0:
            return ALREADY_ARCHIVED
        return None
    if store._execute_affected(
        "UPDATE project_modules SET archived_at = NULL, archived_by = NULL "
        "WHERE project_id = ? AND name = ? AND archived_at IS NOT NULL",
        [project_id, module],
    ) == 0:
        return NOT_ARCHIVED
    return None
