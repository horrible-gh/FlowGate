"""Group/subgroup CRUD."""
from __future__ import annotations
from datetime import datetime
from typing import Optional, Any
from flowgate.infra.db.connection import get_store, now_iso


def get_by_id(group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM groups WHERE group_id = ?", [group_id]
    )


def flow_labels(group_ids: list[str], access: tuple[str, list] = ("", [])) -> dict[str, dict]:
    """``{group_id: {"project_id", "project_name", "flow_title"}}`` of the given Flows, in one read.

    ``access`` limits the answer to readable projects: an SQL condition on ``g.project_id``
    (``rbac.access.member_permission_clause``) with its parameters. A Flow that is missing or not
    let through has no entry.
    """
    ids = list(dict.fromkeys(group_id for group_id in group_ids if group_id))
    if not ids:
        return {}
    clause, params = access
    marks = ", ".join("?" for _ in ids)
    rows = get_store()._fetch_all(
        "SELECT g.group_id, g.project_id, g.title, p.project_name FROM groups g "
        f"LEFT JOIN projects p ON p.project_id = g.project_id WHERE g.group_id IN ({marks})" + clause,
        [*ids, *params],
    )
    return {row["group_id"]: {"project_id": row["project_id"], "project_name": row["project_name"],
                              "flow_title": row["title"] or row["group_id"]} for row in rows}


def list_groups(
    project_id: str,
    module: str | None = None,
    status: str | None = None,
) -> list[dict]:
    store = get_store()
    sql = "SELECT * FROM groups WHERE project_id = ? AND deleted_at IS NULL"
    params: list = [project_id]
    if module is not None:
        sql += " AND module = ?"
        params.append(module)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY group_id"
    return store._fetch_all(sql, params)


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(
        "INSERT INTO groups (group_id, project_id, module, parent_id, title, priority, "
        "status, created_at, updated_at, closed_at, work_base_ref) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            data["group_id"], data["project_id"], data.get("module", "none"),
            data.get("parent_id"), data["title"], data.get("priority"),
            data.get("status", "OPEN"), data.get("created_at", now),
            data.get("updated_at", now), data.get("closed_at"),
            data.get("work_base_ref"),
        ],
    )
    return get_by_id(data["group_id"])  # type: ignore[return-value]


def update(group_id: str, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {k: v for k, v in updates.items() if k not in ("group_id", "created_at")}
    updates["updated_at"] = now_iso()
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    store._execute(
        f"UPDATE groups SET {set_clause} WHERE group_id = ?",
        [*updates.values(), group_id],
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
            "UPDATE groups SET archived_at = ?, archived_by = ?, archive_restored_at = NULL "
            "WHERE group_id = ? AND archived_at IS NULL", [now_iso(), actor, group_id],
        ) > 0
    return get_store()._execute_affected(
        "UPDATE groups SET archived_at = NULL, archived_by = NULL, archive_restored_at = ? "
        "WHERE group_id = ? AND archived_at IS NOT NULL", [now_iso(), group_id],
    ) > 0


def delete(group_id: str) -> None:
    get_store()._execute("DELETE FROM groups WHERE group_id = ?", [group_id])


# ── Subgroups ────────────────────────────────────────────────────────────────

def get_sub_group(sub_group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM sub_groups WHERE sub_group_id = ?", [sub_group_id]
    )


def list_sub_groups(group_id: str) -> list[dict]:
    return get_store()._fetch_all(
        "SELECT * FROM sub_groups WHERE group_id = ? ORDER BY sub_group_id", [group_id]
    )


def create_sub_group(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(
        "INSERT INTO sub_groups (sub_group_id, group_id, title, status, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [
            data["sub_group_id"], data["group_id"], data["title"],
            data.get("status", "OPEN"), data.get("created_at", now),
            data.get("updated_at", now),
        ],
    )
    return get_sub_group(data["sub_group_id"])  # type: ignore[return-value]


def update_sub_group(sub_group_id: str, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {k: v for k, v in updates.items() if k not in ("sub_group_id", "created_at")}
    updates["updated_at"] = now_iso()
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    store._execute(
        f"UPDATE sub_groups SET {set_clause} WHERE sub_group_id = ?",
        [*updates.values(), sub_group_id],
    )
    return get_sub_group(sub_group_id)


def delete_sub_group(sub_group_id: str) -> None:
    get_store()._execute("DELETE FROM sub_groups WHERE sub_group_id = ?", [sub_group_id])


# ─────────────────────────────────────────────────────────────────────────────
# Legacy compatibility API (migrated from store.py, phase 'groups').
# Ports the store.FlowGateStore group methods with identical SQL and return shapes.
# ─────────────────────────────────────────────────────────────────────────────

_VALID_GROUP_STATUSES: set = {"OPEN", "CLOSED", "DISCARDED"}


def get_group(group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM groups WHERE group_id = ?", [group_id]
    )


def get_all_groups(status: str = None) -> list[dict]:
    store = get_store()
    if status:
        return store._fetch_all(
            "SELECT * FROM groups WHERE status = ? ORDER BY created_at DESC", [status]
        )
    return store._fetch_all("SELECT * FROM groups ORDER BY created_at DESC")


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
    placeholders = ",".join(["?"] * len(project_ids))
    rows = get_store()._fetch_all(
        f"SELECT * FROM groups WHERE project_id IN ({placeholders})"
        f" AND deleted_at IS NULL",
        list(project_ids),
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
    get_store()._execute(
        "INSERT INTO groups"
        " (group_id, project_id, module, title, priority, status, created_at, updated_at, work_base_ref)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [group_id, project, module, title, priority, "OPEN", now, now, work_base_ref],
    )


def update_work_base_ref(group_id: str, work_base_ref: str) -> None:
    """Persist a new durable Base Branch for an already-existing group.

    callers must already have confirmed the
    group is not locked (git.group_work_base.group_work_base_locked) -- this is
    a plain, unconditional write.
    """
    get_store()._execute(
        "UPDATE groups SET work_base_ref = ?, updated_at = ? WHERE group_id = ?",
        [work_base_ref, datetime.now().isoformat(), group_id],
    )


def list_groups_pinning_work_base(project_id: str, work_base_ref: str) -> list[dict]:
    """Groups of ``project_id`` that still pin ``work_base_ref`` for their lifecycle.

    a stored work base is re-read by worktree
    provisioning, H1/H2 retry, restart/reprovision and terminal reopen, so it
    stays referenced until the group is discarded (it has a ``DC`` document) or
    soft-deleted. NULL rows are legacy groups that resolve through the project
    base and never match here.
    """
    return get_store()._fetch_all(
        "SELECT g.group_id FROM groups g"
        " WHERE g.project_id = ? AND g.work_base_ref = ? AND g.deleted_at IS NULL"
        " AND NOT EXISTS (SELECT 1 FROM documents d"
        " WHERE d.group_id = g.group_id AND d.type_code = 'DC')"
        " ORDER BY g.group_id",
        [project_id, work_base_ref],
    )


def update_group_status(group_id: str, new_status: str) -> bool:
    now = datetime.now().isoformat()
    closed_at = now if new_status in ("CLOSED", "DISCARDED") else None
    get_store()._execute(
        "UPDATE groups SET status = ?, closed_at = ?, updated_at = ? WHERE group_id = ?",
        [new_status, closed_at, now, group_id],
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
