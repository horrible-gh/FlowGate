"""Project CRUD."""
from __future__ import annotations
import os
from datetime import datetime
from typing import Optional, Any, Collection

import sqlalchemy as sa

from flowgate.infra.db import meta_cache, tables
from flowgate.infra.db.connection import get_store, now_iso

_p = tables.projects.c
_s = tables.project_settings.c
_pm = tables.project_modules.c
_g = tables.groups.c


def _equals(column, value: Any):
    """``column = value`` of a nullable column (SQLite: a TEXT PRIMARY KEY too). A missing value matches no row
    (``== None`` would be IS NULL)."""
    return sa.null() if value is None else column == value


def get_by_name(project_name: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.projects).where(_p.project_name == project_name)
    )


def _get_by_id_db(project_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.projects).where(_equals(_p.project_id, project_id))
    )


def get_by_id(project_id: str) -> Optional[dict]:
    """TTL-cached read — one screen load called this 11
    times from independent entry points. Returns a copy so a caller mutating
    its row cannot poison the cache; every writer below invalidates."""
    row = meta_cache.project_cache().get_or_load(
        project_id, lambda: _get_by_id_db(project_id)
    )
    return dict(row) if isinstance(row, dict) else row


def names_by_id(project_ids: list[str], readable: Optional[Collection[str]] = None) -> dict[str, str]:
    """``{project_id: project_name}`` of the given projects, in one read.

    ``readable`` limits the answer to these projects (``rbac.access.member_projects``; None: every
    project). A project that is missing or not among them has no entry.
    """
    ids = list(dict.fromkeys(project_id for project_id in project_ids if project_id))
    if not ids:
        return {}
    conditions = [_p.project_id.in_(ids)]
    if readable is not None:
        conditions.append(_p.project_id.in_(sorted(readable)) if readable else sa.null())
    rows = get_store()._fetch_all(sa.select(_p.project_id, _p.project_name).where(*conditions))
    return {row["project_id"]: row["project_name"] for row in rows}


def list_projects(
    is_active: int | None = None,
    visible_clause: tuple[str, list] | None = None,
) -> list[dict]:
    """Project rows, optionally limited by an ``AND ...`` fragment on ``project_id``.

    ``visible_clause`` comes from ``rbac.access.visible_project_clause`` so the
    member filter runs in SQL.
    """
    store = get_store()
    extra_sql, extra_params = visible_clause or ("", [])
    if is_active is not None:
        return store._fetch_all(
            "SELECT * FROM projects WHERE is_active = ?" + extra_sql + " ORDER BY project_id",
            [is_active, *extra_params],
        )
    if extra_sql:
        return store._fetch_all(
            "SELECT * FROM projects WHERE 1 = 1" + extra_sql + " ORDER BY project_id",
            list(extra_params),
        )
    return store._fetch_all("SELECT * FROM projects ORDER BY project_id")


# (tail item): the information_schema/table_exists probe for
# project_modules ran once per list_modules call. Migrations only ever CREATE
# this table, so remember the positive answer for the process lifetime; a False
# keeps re-probing, which stays correct while migrations are still landing.
_PM_TABLE_SEEN = False


def _project_modules_table_exists(store) -> bool:
    global _PM_TABLE_SEEN
    if not _PM_TABLE_SEEN and store.table_exists("project_modules"):
        _PM_TABLE_SEEN = True
    return _PM_TABLE_SEEN


def list_modules_bulk(project_ids: list[str]) -> dict[str, list[dict]]:
    """Batch counterpart of list_modules.

    ``_attach_project_modules()`` called list_modules() once per project, so
    ``GET /projects?status=active`` cost 1 + 2N queries (operations measurement:
    N=13 → 27 queries / 84.5ms). One IN-query pair per chunk replaces that loop,
    which makes the endpoint's query count independent of the project count.

    Chunked at 900 ids like documents.get_documents_by_ids(), to stay under
    SQLite's historical 999 bind-variable limit. PostgreSQL-only ``= ANY(%s)``
    is deliberately not used: SQLite and MySQL deployments run this same code.

    Returns ``{project_id: [{name, title}]}`` with a key for every requested id
    (an empty list when the project has no modules), applying exactly the
    ordering and title rules of list_modules().
    """
    result: dict[str, list[dict]] = {}
    if not project_ids:
        return result
    ids = list(dict.fromkeys(project_ids))
    store = get_store()
    # Same guard as the single-id path: a DB predating migration 028 has no
    # project_modules table, and labels then come from groups alone.
    has_pm = _project_modules_table_exists(store)
    # project_modules titles (first-class; authoritative title when present)
    pm_titles: dict[str, dict[str, str]] = {pid: {} for pid in ids}
    # union of module labels from both sources, per project
    labels: dict[str, list[str]] = {pid: [] for pid in ids}
    seen: dict[str, set[str]] = {pid: set() for pid in ids}

    def _add(pid: str, raw) -> None:
        label = (raw or "").strip() or "none"
        if label not in seen[pid]:
            seen[pid].add(label)
            labels[pid].append(label)

    chunk_size = 900
    for i in range(0, len(ids), chunk_size):
        chunk = ids[i:i + chunk_size]
        if has_pm:
            for r in store._fetch_all(
                sa.select(_pm.project_id, _pm.name, _pm.title).where(_pm.project_id.in_(chunk))
            ):
                pid = r.get("project_id")
                if pid not in pm_titles:
                    continue
                name = (r.get("name") or "").strip() or "none"
                pm_titles[pid][name] = (r.get("title") or "").strip() or name
        for r in store._fetch_all(
            sa.select(_g.project_id, _g.module).distinct().where(_g.project_id.in_(chunk))
        ):
            pid = r.get("project_id")
            if pid in seen:
                _add(pid, r.get("module"))

    for pid in ids:
        titles = pm_titles[pid]
        for name in titles:
            _add(pid, name)
        # 'none'/All first, then the rest alphabetically
        ordered = sorted(labels[pid], key=lambda l: (l != "none", l))
        result[pid] = [
            {"name": label, "title": "All" if label == "none" else (titles.get(label) or label)}
            for label in ordered
        ]
    return result


def list_modules(project_id: str) -> list[dict]:
    """Modules for a project = union of groups.module and project_modules,
    mirroring get_group_tree (process_service). The 'none' bucket is titled
    "All". Returns [{name, title}] with 'none'/All first.

    Single-id wrapper over list_modules_bulk(): the union/sort/title rules live
    in one place, so the batch and single-call paths cannot drift apart.
    """
    return list_modules_bulk([project_id]).get(project_id, [])


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    with store.transaction():
        store._execute(
            "INSERT INTO projects (project_id, project_name, description, color, is_active, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                data["project_id"], data["project_name"], data.get("description"),
                data.get("color"), data.get("is_active", 1),
                data.get("created_at", now), data.get("updated_at", now),
            ],
        )
        try:
            store._execute(
                "INSERT INTO project_settings (project_id, tr_self_check_enabled, updated_at) "
                "VALUES (?, 1, ?) ON CONFLICT(project_id) DO NOTHING",
                [data["project_id"], now],
            )
        except Exception:
            pass
    meta_cache.invalidate_project(data["project_id"])
    return get_by_id(data["project_id"])  # type: ignore[return-value]


def update(project_id: str, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {k: v for k, v in updates.items() if k not in ("project_id", "created_at")}
    updates["updated_at"] = now_iso()
    store._execute(
        sa.update(tables.projects).where(_equals(_p.project_id, project_id)).values(updates)
    )
    meta_cache.invalidate_project(project_id)
    return get_by_id(project_id)


def delete(project_id: str) -> None:
    store = get_store()
    with store.transaction():
        store._execute(sa.delete(tables.projects).where(_equals(_p.project_id, project_id)))
    meta_cache.invalidate_project(project_id)


def get_settings(project_id: str) -> Optional[dict]:
    row = get_store()._fetch_one(
        sa.select(tables.project_settings).where(_equals(_s.project_id, project_id))
    )
    if row is not None:
        row["tr_self_check_enabled"] = bool(row.get("tr_self_check_enabled", 1))
    return row


def tr_self_check_enabled(project_id: str) -> bool:
    """Self-check admission flag; a Project without a project_settings row gets the product default (ON)."""
    row = get_settings(project_id)
    if row is None:
        return True
    return bool(row.get("tr_self_check_enabled"))


def upsert_settings(project_id: str, data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    # Missing/None means the product default (ON); only an explicit false-like value is OFF.
    raw_enabled = data.get("tr_self_check_enabled")
    int_enabled = 0 if raw_enabled is not None and raw_enabled not in (1, True, "1", "true") else 1
    store._execute(
        "INSERT INTO project_settings "
        "(project_id, group_structure, digits_group, digits_sub_group, digits_type, "
        "storage_root_override, branch, source_mode_override, tr_self_check_enabled, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(project_id) DO UPDATE SET "
        "group_structure=excluded.group_structure, digits_group=excluded.digits_group, "
        "digits_sub_group=excluded.digits_sub_group, digits_type=excluded.digits_type, "
        "storage_root_override=excluded.storage_root_override, branch=excluded.branch, "
        "source_mode_override=excluded.source_mode_override, "
        "tr_self_check_enabled=excluded.tr_self_check_enabled, "
        "updated_at=excluded.updated_at",
        [
            project_id, data.get("group_structure", 2), data.get("digits_group", 4),
            data.get("digits_sub_group", 3), data.get("digits_type", 4),
            data.get("storage_root_override"), data.get("branch", "main"),
            data.get("source_mode_override"), int_enabled, now,
        ],
    )
    return get_settings(project_id)  # type: ignore[return-value]


COMMIT_MESSAGE_COLUMNS = ("commit_message_mode", "commit_message_style")


def save_commit_message(project_id: str, values: dict[str, Any]) -> None:
    """Write the COMMIT_MESSAGE_COLUMNS that are in ``values``; every other setting of the project stays as it is.

    A row made here gets the product default of the self-check (ON), which is not the default of its column."""
    names = [name for name in COMMIT_MESSAGE_COLUMNS if name in values]
    if not names:
        return
    set_parts = [f"{name}=excluded.{name}" for name in (*names, "updated_at")]
    get_store()._execute(
        "INSERT INTO project_settings "
        "(project_id, commit_message_mode, commit_message_style, tr_self_check_enabled, updated_at) "
        "VALUES (?, ?, ?, 1, ?) "
        "ON CONFLICT(project_id) DO UPDATE SET " + ", ".join(set_parts),
        [project_id, *(values.get(name) for name in COMMIT_MESSAGE_COLUMNS), now_iso()],
    )


# ─────────────────────────────────────────────────────────────────────────────
# Legacy compatibility API (migrated from store.py, phase 1).
# Ports the store.FlowGateStore methods previously called by the legacy shim in db/__init__.py.
# Preserves signatures and compatibility return keys such as project, docs_root, and module.
# ─────────────────────────────────────────────────────────────────────────────

# project_root is deprecated and absent from the schema; keep it in an in-process cache to match store.py.
_LEGACY_PROJECT_ROOTS: dict[str, str] = {}


def get_project_modules(project_id: str) -> list[dict]:
    """Return project_modules entries for get_group_tree, or [] if the table does not exist."""
    store = get_store()
    if not _project_modules_table_exists(store):
        return []
    return store._fetch_all(
        sa.select(tables.project_modules).where(_pm.project_id == project_id).order_by(_pm.name)
    )


def get_module_work_base_ref(project_id: str, module: str) -> Optional[str]:
    """The work base stored on the Group (``project_modules`` row) ``module``; None when not set or there is no row."""
    row = get_store()._fetch_one(
        sa.select(_pm.work_base_ref).where(_pm.project_id == project_id, _pm.name == module)
    )
    return (row or {}).get("work_base_ref")


def get_project_settings() -> list[dict]:
    """Return all project_settings with schema fields mapped to compatibility keys.

    Maps project_id and storage_root_override to project, docs_root, and project_root.
    project_root is populated from the environment or cache.
    """
    rows = get_store()._fetch_all(
        "SELECT project_id AS project, storage_root_override AS docs_root,"
        " '' AS project_root, updated_at"
        " FROM project_settings ORDER BY project_id"
    )
    for item in rows:
        env_key = f"FLOWGATE_PROJECT_ROOT_OVERRIDE_{item['project']}"
        item["project_root"] = os.environ.get(
            env_key, _LEGACY_PROJECT_ROOTS.get(item["project"], "")
        )
    return rows


def get_project_settings_by_project(project: str) -> Optional[dict]:
    """Return settings for a project using compatibility keys."""
    item = get_store()._fetch_one(
        "SELECT project_id AS project, storage_root_override AS docs_root,"
        " '' AS project_root, updated_at"
        " FROM project_settings WHERE project_id = ?",
        [project],
    )
    if item is not None:
        env_key = f"FLOWGATE_PROJECT_ROOT_OVERRIDE_{project}"
        item["project_root"] = os.environ.get(
            env_key, _LEGACY_PROJECT_ROOTS.get(project, "")
        )
    return item


def upsert_project_settings(project: str, docs_root: str, project_root: str = "") -> None:
    """Insert or update project_settings; keep deprecated project_root only in the environment/cache."""
    env_key = f"FLOWGATE_PROJECT_ROOT_OVERRIDE_{project}"
    if project_root:
        _LEGACY_PROJECT_ROOTS[project] = project_root
        os.environ[env_key] = project_root
    else:
        _LEGACY_PROJECT_ROOTS.pop(project, None)
        os.environ.pop(env_key, None)
    now = datetime.now().isoformat()
    storage_root_override = docs_root.strip() if docs_root else ""
    get_store()._execute(
        "INSERT INTO project_settings"
        " (project_id, storage_root_override, tr_self_check_enabled, updated_at)"
        " VALUES (?, ?, 1, ?)"
        " ON CONFLICT(project_id) DO UPDATE SET"
        "     storage_root_override = excluded.storage_root_override,"
        "     updated_at = excluded.updated_at",
        [project, storage_root_override, now],
    )


def remove_project_settings(project: str) -> None:
    """Delete project_settings."""
    _LEGACY_PROJECT_ROOTS.pop(project, None)
    os.environ.pop(f"FLOWGATE_PROJECT_ROOT_OVERRIDE_{project}", None)
    get_store()._execute(
        sa.delete(tables.project_settings).where(_equals(_s.project_id, project))
    )


def get_allowed_projects() -> list[dict]:
    """Return active projects with compatibility keys project and module (empty string)."""
    return get_store()._fetch_all(
        "SELECT project_id AS project, project_name, '' AS module"
        " FROM projects WHERE is_active = 1 ORDER BY project_id"
    )


def get_allowed_project_names() -> set:
    """Return the set of active project IDs."""
    rows = get_store()._fetch_all(
        sa.select(_p.project_id.label("project")).where(_p.is_active == 1)
    )
    return {r["project"] for r in rows}


def add_allowed_project(project: str, module: str = "") -> None:
    """Register or activate a project; ignore module because the project schema does not include it."""
    now = now_iso()
    get_store()._execute(
        "INSERT INTO projects (project_id, project_name, is_active, created_at, updated_at)"
        " VALUES (?, ?, 1, ?, ?)"
        " ON CONFLICT(project_id) DO UPDATE SET"
        "   is_active = 1,"
        "   updated_at = excluded.updated_at"
        " WHERE projects.is_active = 0",
        [project, project, now, now],
    )
    meta_cache.invalidate_project(project)


def remove_allowed_project(project: str, module: str = "") -> None:
    """Deactivate a project (soft delete); ignore module."""
    get_store()._execute(
        sa.update(tables.projects).where(_equals(_p.project_id, project))
        .values(is_active=0, updated_at=now_iso())
    )
    meta_cache.invalidate_project(project)
