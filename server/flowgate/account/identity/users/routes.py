"""User administration API router.

GET    /api/v1/users              — list (admin: all, manager: own projects)
POST   /api/v1/users              — create (admin)
GET    /api/v1/users/{uid}        — detail (admin)
PATCH  /api/v1/users/{uid}        — update (admin)
DELETE /api/v1/users/{uid}        — deactivate (admin)
POST   /api/v1/users/{uid}/totp/reset     — reset TOTP (admin)
POST   /api/v1/users/{uid}/password/reset — force-reset password (admin)
POST   /api/v1/users/{uid}/unlock         — unlock account (admin)
GET    /api/v1/users/{uid}/project-roles
POST   /api/v1/users/{uid}/project-roles
DELETE /api/v1/users/{uid}/project-roles/{project_id}
GET    /api/v1/me/backup-codes    — current user's backup code status
POST   /api/v1/me/backup-codes    — regenerate current user's backup codes
"""
from __future__ import annotations

import secrets
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.rbac.decorators import _has_permission, require_permission
from flowgate.account.identity.users.admin import (
    create_user,
    EmailAlreadyExists,
    get_backup_code_status,
    get_user,
    get_user_project_roles,
    list_users_for_admin,
    list_users_for_manager,
    regenerate_backup_codes,
    reset_password,
    reset_totp,
    unlock_user,
    update_user,
    UsernameAlreadyExists,
)
from flowgate.account.identity.users import system_users as system_users
from flowgate.account.identity.workspaces.service import WorkspaceError

router = APIRouter(tags=["UserAdmin"])


@router.get("/users")
def list_users(
    search: str | None = Query(None),
    role: str | None = Query(None),
    is_active: int | None = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    user: dict = Depends(get_current_user),
):
    if _has_permission(user, "system.user.read", None):
        return list_users_for_admin(search=search, role=role, is_active=is_active, page=page, per_page=per_page)
    return list_users_for_manager(manager_id=user["user_id"], page=page, per_page=per_page)


SystemRoleId = Literal["role_admin", "role_manager", "role_worker", "role_viewer"]


class AssignRoleBody(BaseModel):
    project_id: str
    role_id: str


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str
    email: str
    password: str
    is_active: int = 1
    role_id: SystemRoleId = "role_viewer"
    project_roles: list[AssignRoleBody] = Field(default_factory=list)


@router.post("/users", status_code=201)
def create_user_endpoint(
    body: UserCreate,
    user: dict = Depends(require_permission("system.user.create")),
):
    from flowgate.account.identity.auth.password import validate_password
    from flowgate.infra.db.connection import get_store

    username = body.username.strip()
    if not username:
        raise HTTPException(status_code=422, detail={"code": "username_invalid"})
    if not system_users._EMAIL_RE.fullmatch(body.email):
        raise HTTPException(status_code=422, detail={"code": "email_invalid"})
    violations = validate_password(body.password)
    if violations:
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_password_policy", "violations": violations},
        )

    data = body.model_dump()
    data["username"] = username
    try:
        with get_store().transaction():
            system_users._lock_access()
            row = create_user(data, created_by=user.get("user_id"))
            system_users._audit(user, "user.create", row["user_id"])
            return row
    except UsernameAlreadyExists:
        raise HTTPException(status_code=409, detail={"code": "username_already_exists"}) from None
    except EmailAlreadyExists:
        raise HTTPException(status_code=409, detail={"code": "email_already_exists"}) from None
    except WorkspaceError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from None


@router.get("/users/{uid}")
def get_user_endpoint(uid: str, user: dict = Depends(require_permission("system.user.read"))):
    row = get_user(uid)
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    return row


class UserPatch(BaseModel):
    username: str | None = None
    email: str | None = None
    is_active: int | None = None
    role_id: SystemRoleId | None = None


@router.patch("/users/{uid}")
def update_user_endpoint(
    uid: str,
    body: UserPatch,
    user: dict = Depends(require_permission("system.user.update")),
):
    from flowgate.infra.db.connection import get_store

    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    enabled = fields.pop("is_active", None)
    if enabled not in (None, 0, 1):
        raise HTTPException(status_code=422, detail={"code": "status_invalid"})
    try:
        with get_store().transaction():
            system_users._lock_access()
            if not get_user(uid):
                raise HTTPException(status_code=404, detail="User not found")
            if enabled is not None:
                operation = system_users.enable_user if enabled else system_users.disable_user
                operation(user, uid)
            if "role_id" in fields:
                system_users.set_admin(user, uid, fields["role_id"] == "role_admin")
            row = update_user(uid, fields)
            if fields:
                system_users._audit(user, "user.update", uid)
            return row
    except UsernameAlreadyExists:
        raise HTTPException(status_code=409, detail={"code": "username_already_exists"}) from None
    except EmailAlreadyExists:
        raise HTTPException(status_code=409, detail={"code": "email_already_exists"}) from None
    except system_users.SystemUserError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, **exc.details}) from None


@router.delete("/users/{uid}", status_code=200)
def delete_user_endpoint(uid: str, user: dict = Depends(require_permission("system.user.disable"))):
    try:
        system_users.disable_user(user, uid)
    except system_users.SystemUserError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, **exc.details}) from None
    return {"detail": "deactivated", "user": get_user(uid)}


@router.post("/users/{uid}/totp/reset")
def totp_reset(uid: str, user: dict = Depends(require_permission("system.user.update"))):
    if not reset_totp(uid):
        raise HTTPException(status_code=404, detail="User not found")
    return {"detail": "TOTP reset"}


class PasswordResetBody(BaseModel):
    new_password: str | None = None


@router.post("/users/{uid}/password/reset")
def password_reset(
    uid: str,
    body: PasswordResetBody,
    user: dict = Depends(require_permission("system.user.update")),
):
    password = body.new_password or secrets.token_urlsafe(12)
    try:
        if not reset_password(uid, password):
            raise HTTPException(status_code=404, detail="User not found")
    except system_users.SystemUserError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from None
    return {"detail": "password reset", "new_password": password}


@router.post("/users/{uid}/unlock")
def unlock(uid: str, user: dict = Depends(require_permission("system.user.update"))):
    if not unlock_user(uid):
        raise HTTPException(status_code=404, detail="User not found")
    return {"detail": "unlocked"}


@router.get("/users/{uid}/project-roles")
def get_roles(uid: str, user: dict = Depends(require_permission("system.user.read"))):
    return {"roles": get_user_project_roles(uid)}


@router.post("/users/{uid}/project-roles", status_code=201)
def assign_role(
    uid: str,
    body: AssignRoleBody,
    revision: int | None = None,
    preview: bool = False,
    user: dict = Depends(require_permission("system.user.assign_admin")),
):
    from flowgate.account.identity.rbac.admin_routes import change_direct_role

    return change_direct_role(user, body.project_id, uid, body.role_id, revision, preview)


@router.delete("/users/{uid}/project-roles/{project_id}", status_code=200)
def revoke_role(
    uid: str,
    project_id: str,
    revision: int | None = None,
    preview: bool = False,
    user: dict = Depends(require_permission("system.user.assign_admin")),
):
    from flowgate.account.identity.rbac.admin_routes import change_direct_role

    return change_direct_role(user, project_id, uid, None, revision, preview)


@router.get("/me/backup-codes")
def my_backup_codes(user: dict = Depends(get_current_user)):
    return get_backup_code_status(user["user_id"])


@router.post("/me/backup-codes")
def my_regen_backup_codes(user: dict = Depends(get_current_user)):
    codes = regenerate_backup_codes(user["user_id"])
    return {"codes": codes, "warning": "These codes are shown only once. Please save them."}
