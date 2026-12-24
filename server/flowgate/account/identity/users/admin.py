"""User administration service.

admin: full CRUD + role assignment
manager: can only view members in their own projects (PM decision #2)
"""
from __future__ import annotations

import uuid

import sqlalchemy as sa

from flowgate.account.identity.rbac import role as role_service
from flowgate.account.identity.auth.backup_codes import count_unused, generate_codes, store_codes
from flowgate.account.identity.auth.password import hash_password
from flowgate.account.identity.repository import users as _db_users
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, is_unique_violation

_u = tables.users.c
_p = tables.projects.c
_r = tables.roles.c
_upr = tables.user_project_roles.c

SYSTEM_ROLE_IDS = frozenset({"role_admin", "role_manager", "role_worker", "role_viewer"})


class UsernameAlreadyExists(Exception):
    """The requested username is already reserved by another user."""


def _with_assignments(items: list[dict]) -> list[dict]:
    """Expose the current system role and project names for the user list."""
    if not items:
        return items
    rows = get_store()._fetch_all(
        sa.select(_upr.user_id, _upr.project_id, _upr.role_id, _p.project_name)
        .select_from(tables.user_project_roles)
        .outerjoin(tables.projects, _p.project_id == _upr.project_id)
        .where(_upr.user_id.in_([item["user_id"] for item in items])))
    assignments = {item["user_id"]: {"roles": [], "projects": []} for item in items}
    for row in rows:
        target = assignments[row["user_id"]]
        if row["project_id"] == role_service.SYSTEM_PROJECT:
            if row["role_id"] in SYSTEM_ROLE_IDS:
                target["roles"].append(row["role_id"].removeprefix("role_"))
        elif row.get("project_name"):
            target["projects"].append(row["project_name"])
    for item in items:
        if item.get("is_admin") and not assignments[item["user_id"]]["roles"]:
            assignments[item["user_id"]]["roles"] = ["admin"]
    return [{**item, **assignments[item["user_id"]]} for item in items]



def list_users_for_admin(
    search: str | None = None,
    role: str | None = None,
    is_active: int | None = None,
    page: int = 1,
    per_page: int = 20,
) -> dict:
    """Admin: list all users."""
    store = get_store()
    query = sa.select(tables.users)
    if search:
        pattern = f"%{search}%"
        query = query.where(sa.or_(_u.username.like(pattern),
                                   sa.and_(_u.email.not_like("os-no-email:%"), _u.email.like(pattern))))
    if is_active is not None:
        query = query.where(_u.is_active == is_active)
    if role:
        has_role = sa.exists().where(_upr.user_id == _u.user_id, _upr.project_id == "__SYSTEM__",
                                     _upr.role_id == role)
        query = query.where(sa.or_(has_role, _u.is_admin == 1) if role == "role_admin" else has_role)

    total_row = store._fetch_one(sa.select(sa.func.count().label("cnt")).select_from(query.subquery()))
    total = total_row["cnt"] if total_row else 0
    offset = (page - 1) * per_page
    items = store._fetch_all(query.order_by(_u.created_at.desc()).limit(per_page).offset(offset))
    return {"total": total, "page": page, "per_page": per_page, "items": _with_assignments(_sanitize_list(items))}



def list_users_for_manager(manager_id: str, page: int = 1, per_page: int = 20) -> dict:
    """Manager: list only members in the manager's own projects."""
    store = get_store()
    sql = (
        "SELECT DISTINCT u.* FROM users u"
        " INNER JOIN user_project_roles upr ON upr.user_id = u.user_id"
        " WHERE upr.project_id IN ("
        "   SELECT project_id FROM user_project_roles"
        "   WHERE user_id = ? AND project_id != '__SYSTEM__'"
        " )"
    )
    params = [manager_id]
    count_sql = f"SELECT COUNT(*) as cnt FROM ({sql}) t"
    total_row = store._fetch_one(count_sql, params)
    total = total_row["cnt"] if total_row else 0
    offset = (page - 1) * per_page
    full_sql = sql + " ORDER BY u.created_at DESC LIMIT ? OFFSET ?"
    items = store._fetch_all(full_sql, [*params, per_page, offset])
    return {"total": total, "page": page, "per_page": per_page, "items": _with_assignments(_sanitize_list(items))}



def get_user(user_id: str) -> dict | None:
    row = _db_users.get_by_id(user_id)
    return _sanitize(row) if row else None



def create_user(data: dict, created_by: str | None = None) -> dict:
    role_id = data.get("role_id", "role_viewer")
    if role_id not in SYSTEM_ROLE_IDS:
        raise ValueError("Invalid system role")
    project_roles = data.get("project_roles", [])
    if any(item["project_id"] == role_service.SYSTEM_PROJECT for item in project_roles):
        raise ValueError("System role must be set with role_id")
    uid = f"usr_{uuid.uuid4().hex[:16]}"
    password_hash = hash_password(data["password"])
    store = get_store()
    try:
        with store.transaction():
            row = _db_users.create(
                {
                    "user_id": uid,
                    "username": data["username"],
                    "email": data["email"],
                    "password": password_hash,
                    "is_active": data.get("is_active", 1),
                    "is_admin": int(role_id == "role_admin"),
                    "first_login_required": data.get("first_login_required", 1),
                }
            )
            role_service.assign_role(uid, role_service.SYSTEM_PROJECT, role_id, granted_by=created_by)
            for assignment in project_roles:
                _workspace_service().assign_direct_project_role(
                    uid, assignment["project_id"], assignment["role_id"],
                    _actor(created_by), system_grant=True,
                )
    except Exception as exc:
        if is_unique_violation(exc) and _db_users.get_by_username(data["username"]):
            raise UsernameAlreadyExists() from None
        raise
    return _sanitize(row)



def update_user(user_id: str, data: dict) -> dict | None:
    row = _db_users.get_by_id(user_id)
    if row and row.get("auth_source") == "os":
        from flowgate.account.identity.users.system_users import SystemUserError
        if "password" in data or data.get("first_login_required"):
            raise SystemUserError(409, "os_user_no_password")
        if "username" in data and data["username"] != row["username"]:
            raise SystemUserError(409, "os_username_immutable")
    allowed = {"username", "email", "is_active", "is_admin", "first_login_required", "totp_secret", "totp_locked_until", "totp_failed_count", "password"}
    updates = {k: v for k, v in data.items() if k in allowed}
    role_id = data.get("role_id")
    if role_id is not None:
        if role_id not in SYSTEM_ROLE_IDS:
            raise ValueError("Invalid system role")
        updates["is_admin"] = int(role_id == "role_admin")
    if not updates:
        return get_user(user_id)
    with get_store().transaction():
        row = _db_users.update(user_id, updates)
        if row and role_id:
            role_service.assign_role(user_id, role_service.SYSTEM_PROJECT, role_id)
    return _sanitize(row) if row else None



def deactivate_user(user_id: str) -> dict | None:
    """Soft delete — is_active=0."""
    row = _db_users.update(user_id, {"is_active": 0})
    return _sanitize(row) if row else None



def reset_totp(user_id: str) -> bool:
    """Reset TOTP: totp_secret = NULL."""
    row = _db_users.get_by_id(user_id)
    if not row:
        return False
    _db_users.update(user_id, {"totp_secret": None})
    return True



def reset_password(user_id: str, new_password: str) -> bool:
    """Force-reset the password."""
    row = _db_users.get_by_id(user_id)
    if not row:
        return False
    if row.get("auth_source") == "os":
        from flowgate.account.identity.users.system_users import SystemUserError
        raise SystemUserError(409, "os_user_no_password")
    _db_users.update(
        user_id,
        {
            "password": hash_password(new_password),
            "first_login_required": 1,
        },
    )
    return True



def unlock_user(user_id: str) -> bool:
    """Unlock the account: clear the password and TOTP failure counters and lock times."""
    row = _db_users.get_by_id(user_id)
    if not row:
        return False
    _db_users.update(
        user_id,
        {
            "login_locked_until": None,
            "login_failed_count": 0,
            "totp_locked_until": None,
            "totp_failed_count": 0,
        },
    )
    return True



def get_backup_code_status(user_id: str) -> dict:
    """Backup-code usage status for the user."""
    from flowgate.account.identity.repository import totp_backup_codes as _bc_db

    rows = _bc_db.list_by_user(user_id)
    total = len(rows)
    used = sum(1 for r in rows if r.get("used_at"))
    last_created = max((r.get("created_at", "") for r in rows), default=None)
    return {
        "total": total,
        "used": used,
        "unused": count_unused(user_id) if rows else 0,
        "last_created": last_created,
    }



def regenerate_backup_codes(user_id: str) -> list[str]:
    """Invalidate existing codes + generate 10 new ones. Return plaintext codes (one time only)."""
    codes = generate_codes()
    store_codes(user_id, codes)
    return codes



def get_user_project_roles(user_id: str) -> list[dict]:
    store = get_store()
    return store._fetch_all(
        sa.select(tables.user_project_roles, _r.role_name).select_from(tables.user_project_roles)
        .join(tables.roles, _r.role_id == _upr.role_id).where(_upr.user_id == user_id))



def assign_project_role(
    user_id: str,
    project_id: str,
    role_id: str,
    granted_by: str | None = None,
) -> dict:
    """a project role always goes through the workspace (membership/exception
    and the role row in one transaction, the requirement). The caller holds a system-level grant."""
    return _workspace_service().assign_direct_project_role(
        user_id, project_id, role_id, _actor(granted_by), system_grant=True)



def revoke_project_role(user_id: str, project_id: str) -> bool:
    _workspace_service().revoke_direct_project_role(user_id, project_id)
    return True



def _workspace_service():
    from flowgate.account.identity.workspaces import service as workspace_service

    return workspace_service



def _actor(user_id: str | None) -> dict | None:
    return {"user_id": user_id} if user_id else None



def _sanitize(user: dict | None) -> dict | None:
    if user is None:
        return None
    result = {k: v for k, v in user.items() if k not in ("password", "totp_secret")}
    result.setdefault("auth_source", "local")
    result["email"] = _db_users.public_email(result.get("email"))
    return result



def _sanitize_list(users: list[dict]) -> list[dict]:
    return [_sanitize(u) for u in users]
