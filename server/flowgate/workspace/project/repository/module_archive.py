"""A Group's archive mark (``project_modules.archived_at / archived_by``)."""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_pm = tables.project_modules.c
_g = tables.groups.c

NOT_FOUND = "module_not_found"
ALREADY_ARCHIVED = "already_archived"
NOT_ARCHIVED = "not_archived"


def get(project_id: str, module: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.project_modules).where(_pm.project_id == project_id, _pm.name == module)
    )


def exists(project_id: str, module: str) -> bool:
    """A Group with its own row, or one known only through ``groups.module``."""
    if get(project_id, module) is not None:
        return True
    return get_store()._fetch_one(
        sa.select(_g.project_id).where(_g.project_id == project_id, _g.module == module).limit(1)
    ) is not None


def is_archived(project_id: str, module: str) -> bool:
    row = get(project_id, module)
    return row is not None and row.get("archived_at") is not None


def archived_names(project_id: str) -> set[str]:
    rows = get_store()._fetch_all(
        sa.select(_pm.name).where(_pm.project_id == project_id, _pm.archived_at.is_not(None))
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
        store._execute(sa.insert(tables.project_modules).values(
            module_id=f"{project_id}:{module}", project_id=project_id, name=module, title=module,
            created_at=now, updated_at=now, archived_at=now, archived_by=actor,
        ))
        return None
    if archived:
        if store._execute_affected(
            sa.update(tables.project_modules)
            .where(_pm.project_id == project_id, _pm.name == module, _pm.archived_at.is_(None))
            .values(archived_at=now, archived_by=actor)
        ) == 0:
            return ALREADY_ARCHIVED
        return None
    if store._execute_affected(
        sa.update(tables.project_modules)
        .where(_pm.project_id == project_id, _pm.name == module, _pm.archived_at.is_not(None))
        .values(archived_at=None, archived_by=None)
    ) == 0:
        return NOT_ARCHIVED
    return None
