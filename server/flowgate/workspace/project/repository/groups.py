"""Group/subgroup CRUD."""
from __future__ import annotations
from datetime import datetime
from typing import Optional, Any, Collection

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_g = tables.groups.c
_sg = tables.sub_groups.c
_d = tables.documents.c
_p = tables.projects.c


def _equals(column, value: Any):
    """``column = value`` of a nullable column (SQLite: a TEXT PRIMARY KEY too). A missing value matches no row
    (``== None`` would be IS NULL)."""
    return sa.null() if value is None else column == value


def get_by_id(group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.groups).where(_equals(_g.group_id, group_id))
    )


def flow_labels(group_ids: list[str], readable: Optional[Collection[str]] = None) -> dict[str, dict]:
    """``{group_id: {"project_id", "project_name", "flow_title"}}`` of the given Flows, in one read.

    ``readable`` limits the answer to these projects (``rbac.access.member_projects``; None: every
    project). A Flow that is missing or of another project has no entry.
    """
    ids = list(dict.fromkeys(group_id for group_id in group_ids if group_id))
    if not ids:
        return {}
    conditions = [_g.group_id.in_(ids)]
    if readable is not None:
        conditions.append(_g.project_id.in_(sorted(readable)) if readable else sa.null())
    rows = get_store()._fetch_all(
        sa.select(_g.group_id, _g.project_id, _g.title, _p.project_name).select_from(tables.groups)
        .outerjoin(tables.projects, _p.project_id == _g.project_id).where(*conditions)
    )
    return {row["group_id"]: {"project_id": row["project_id"], "project_name": row["project_name"],
                              "flow_title": row["title"] or row["group_id"]} for row in rows}


def list_groups(
    project_id: str,
    module: str | None = None,
    status: str | None = None,
) -> list[dict]:
    store = get_store()
    conditions = [_g.project_id == project_id, _g.deleted_at.is_(None)]
    if module is not None:
        conditions.append(_g.module == module)
    if status is not None:
        conditions.append(_g.status == status)
    return store._fetch_all(
        sa.select(tables.groups).where(*conditions).order_by(_g.group_id)
    )


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(sa.insert(tables.groups).values(
        group_id=data["group_id"], project_id=data["project_id"], module=data.get("module", "none"),
        parent_id=data.get("parent_id"), title=data["title"], priority=data.get("priority"),
        status=data.get("status", "OPEN"), created_at=data.get("created_at", now),
        updated_at=data.get("updated_at", now), closed_at=data.get("closed_at"),
        work_base_ref=data.get("work_base_ref"),
    ))
    return get_by_id(data["group_id"])  # type: ignore[return-value]


def update(group_id: str, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {k: v for k, v in updates.items() if k not in ("group_id", "created_at")}
    updates["updated_at"] = now_iso()
    store._execute(
        sa.update(tables.groups).where(_equals(_g.group_id, group_id)).values(updates)
    )
    return get_by_id(group_id)


def is_archived(group_id: str) -> bool:
    """Display archive is independent of disposal and legacy soft deletion."""
    group = get_by_id(group_id)
    return group is not None and group.get("archived_at") is not None


def set_archive(group_id: str, archived: bool, actor: str) -> bool:
    """Conditional display-only write. The caller serializes eligibility in the Flow guard."""
    if archived:
        return get_store()._execute_affected(
            sa.update(tables.groups).where(_equals(_g.group_id, group_id), _g.archived_at.is_(None))
            .values(archived_at=now_iso(), archived_by=actor, archive_restored_at=None)
        ) > 0
    return get_store()._execute_affected(
        sa.update(tables.groups).where(_equals(_g.group_id, group_id), _g.archived_at.is_not(None))
        .values(archived_at=None, archived_by=None, archive_restored_at=now_iso())
    ) > 0


def delete(group_id: str) -> None:
    get_store()._execute(sa.delete(tables.groups).where(_equals(_g.group_id, group_id)))


# ── Subgroups ────────────────────────────────────────────────────────────────

def get_sub_group(sub_group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.sub_groups).where(_equals(_sg.sub_group_id, sub_group_id))
    )


def list_sub_groups(group_id: str) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.sub_groups).where(_sg.group_id == group_id).order_by(_sg.sub_group_id)
    )


def create_sub_group(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(sa.insert(tables.sub_groups).values(
        sub_group_id=data["sub_group_id"], group_id=data["group_id"], title=data["title"],
        status=data.get("status", "OPEN"), created_at=data.get("created_at", now),
        updated_at=data.get("updated_at", now),
    ))
    return get_sub_group(data["sub_group_id"])  # type: ignore[return-value]


def update_sub_group(sub_group_id: str, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {k: v for k, v in updates.items() if k not in ("sub_group_id", "created_at")}
    updates["updated_at"] = now_iso()
    store._execute(
        sa.update(tables.sub_groups).where(_equals(_sg.sub_group_id, sub_group_id)).values(updates)
    )
    return get_sub_group(sub_group_id)


def delete_sub_group(sub_group_id: str) -> None:
    get_store()._execute(sa.delete(tables.sub_groups).where(_equals(_sg.sub_group_id, sub_group_id)))


# ─────────────────────────────────────────────────────────────────────────────
# Legacy compatibility API (migrated from store.py, phase 'groups').
# Ports the store.FlowGateStore group methods with identical SQL and return shapes.
# ─────────────────────────────────────────────────────────────────────────────

_VALID_GROUP_STATUSES: set = {"OPEN", "CLOSED", "DISCARDED"}


def get_group(group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.groups).where(_equals(_g.group_id, group_id))
    )


def get_all_groups(status: str = None) -> list[dict]:
    store = get_store()
    if status:
        return store._fetch_all(
            sa.select(tables.groups).where(_g.status == status).order_by(_g.created_at.desc())
        )
    return store._fetch_all(sa.select(tables.groups).order_by(_g.created_at.desc()))


def _trailing_number(group_id: str) -> int:
    """Return the trailing decimal run of a group_id as an int (0 if none)."""
    i = len(group_id)
    while i > 0 and group_id[i - 1].isdigit():
        i -= 1
    tail = group_id[i:]
    return int(tail) if tail else 0


def get_groups_by_projects(project_ids: list) -> list[dict]:
    """Return groups by project for get_group_tree, sorted by the trailing group_id number descending."""
    if not project_ids:
        return []
    rows = get_store()._fetch_all(
        sa.select(tables.groups).where(_g.project_id.in_(list(project_ids)), _g.deleted_at.is_(None))
    )
    # Natural-sort by (module, trailing group_id number desc) in Python: the SQLite
    # RTRIM(x, charset) + CAST AS INTEGER form is not portable to MariaDB (0088).
    return sorted(
        rows,
        key=lambda r: (r.get("module") or "", -_trailing_number(r.get("group_id") or "")),
    )


def insert_group(
    group_id: str, project: str, module: str, title: str,
    priority: str = None, work_base_ref: str = None,
) -> None:
    """Create a group with status OPEN and an optional durable work base."""
    now = datetime.now().isoformat()
    get_store()._execute(sa.insert(tables.groups).values(
        group_id=group_id, project_id=project, module=module, title=title, priority=priority,
        status="OPEN", created_at=now, updated_at=now, work_base_ref=work_base_ref,
    ))


def update_work_base_ref(group_id: str, work_base_ref: str) -> None:
    """Persist a new durable Base Branch for an already-existing group.

    callers must already have confirmed the
    group is not locked (git.group_work_base.group_work_base_locked) -- this is
    a plain, unconditional write.
    """
    get_store()._execute(
        sa.update(tables.groups).where(_equals(_g.group_id, group_id))
        .values(work_base_ref=work_base_ref, updated_at=datetime.now().isoformat())
    )


def list_groups_pinning_work_base(project_id: str, work_base_ref: str) -> list[dict]:
    """Groups of ``project_id`` that still pin ``work_base_ref`` for their lifecycle.

    a stored work base is re-read by worktree
    provisioning, H1/H2 retry, restart/reprovision and terminal reopen, so it
    stays referenced until the group is discarded (it has a ``DC`` document) or
    soft-deleted. NULL rows are legacy groups that resolve through the project
    base and never match here.
    """
    discarded = sa.exists().where(_d.group_id == _g.group_id, _d.type_code == "DC")
    return get_store()._fetch_all(
        sa.select(_g.group_id)
        .where(_g.project_id == project_id, _equals(_g.work_base_ref, work_base_ref),
               _g.deleted_at.is_(None), sa.not_(discarded))
        .order_by(_g.group_id)
    )


def update_group_status(group_id: str, new_status: str) -> bool:
    now = datetime.now().isoformat()
    closed_at = now if new_status in ("CLOSED", "DISCARDED") else None
    get_store()._execute(
        sa.update(tables.groups).where(_equals(_g.group_id, group_id))
        .values(status=new_status, closed_at=closed_at, updated_at=now)
    )
    return True


def close_group(group_id: str) -> bool:
    return update_group_status(group_id, "CLOSED")


def update_group_status_validated(group_id: str, new_status: str) -> tuple:
    target_status = (new_status or "").strip().upper()
    if target_status not in _VALID_GROUP_STATUSES:
        return False, f"Invalid group status: {new_status}"
    group = get_group(group_id)
    if group is None:
        return False, f"Group not found: {group_id}"
    current_status = (group["status"] or "OPEN").upper()
    if current_status == target_status:
        return False, f"Already in status {target_status}: {group_id}"
    if current_status in {"CLOSED", "DISCARDED"}:
        return False, f"Cannot modify groups in a terminal state: {group_id} ({current_status})"
    update_group_status(group_id, target_status)
    return True, f"{group_id}: {current_status} → {target_status}"


def issue_group_id(project: str, module: str) -> str:
    """Reserve a group_id through numbering_service.reserve_group using the canonical format."""
    from flowgate.workspace.project.numbering import service as _ns
    group_code = _ns.reserve_group(project, module or "none")
    return f"{project}.{module or 'none'}.{group_code}"
