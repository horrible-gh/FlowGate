"""Role service — direct and team project roles.

Project roles are the four fixed roles (``permission_service.FIXED_ROLES``). A role id given
as an old alias (``role_manager`` / ``role_worker``) is stored as its fixed role. Anything
else is refused with ``ValueError``.

``user_project_roles`` holds direct grants only (workspace values are computed at judgment
time). A row on ``__SYSTEM__`` is still stored as given (it is shown as
a system role in the user settings) but never used by a judgment.

Every change runs in one transaction together with the permission version of everyone it
affects (``permission_service.bump_user_versions``), so either both commit or neither does,
and the next judgment in any process sees the change.
"""
from __future__ import annotations

import uuid
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.account.identity.rbac import permission as _permission_service
from flowgate.account.identity.repository import roles as db_roles
from flowgate.account.identity.repository.users import public_email

_u = tables.users.c
_p = tables.projects.c
_r = tables.roles.c
_upr = tables.user_project_roles.c
_t = tables.teams.c
_tm = tables.team_members.c
_tpr = tables.team_project_roles.c

SYSTEM_PROJECT = "__SYSTEM__"


def project_role_id(role_id: Optional[str]) -> str:
    """The fixed role a project grant is stored as, or ValueError."""
    role = _permission_service.fixed_role(role_id)
    if role is None:
        raise ValueError(f"Invalid role: {role_id}")
    return role


def get_user_role(user_id: str, project_id: str) -> Optional[dict]:
    """Return the user_project_roles row for the given user_id and project_id."""
    return get_store()._fetch_one(
        sa.select(tables.user_project_roles).where(_upr.user_id == user_id, _upr.project_id == project_id))


def list_user_roles(user_id: str) -> list[dict]:
    """List all direct project roles for the user (includes project and role names)."""
    return get_store()._fetch_all(
        sa.select(tables.user_project_roles, _r.role_name, _p.project_name).select_from(tables.user_project_roles)
        .join(tables.roles, _upr.role_id == _r.role_id)
        .outerjoin(tables.projects, _upr.project_id == _p.project_id)
        .where(_upr.user_id == user_id).order_by(_upr.project_id))


def list_project_members(project_id: str) -> list[dict]:
    """Direct project members with their role information.

    ``is_active`` lets the member screen dim a disabled account's row.
    """
    rows = get_store()._fetch_all(
        sa.select(_upr.user_id, _upr.project_id, _upr.role_id, _upr.granted_at, _upr.granted_by,
                  _u.username, _u.email, _u.is_active, _r.role_name).select_from(tables.user_project_roles)
        .join(tables.users, _upr.user_id == _u.user_id)
        .join(tables.roles, _upr.role_id == _r.role_id)
        .where(_upr.project_id == project_id).order_by(_r.role_id, _u.username))

    return [{**row, "email": public_email(row.get("email"))} for row in rows]


def assign_role(
    user_id: str,
    project_id: str,
    role_id: str,
    granted_by: Optional[str] = None,
) -> dict:
    """Give a user a direct role on a project (replace if one exists).

    A project role must be one of the four fixed roles (an alias is stored as its fixed role).
    A ``__SYSTEM__`` row keeps the given id, which must exist in ``roles``.
    """
    if project_id == SYSTEM_PROJECT:
        if not db_roles.get_by_id(role_id):
            raise ValueError(f"Invalid role: {role_id}")
        stored = role_id
    else:
        stored = project_role_id(role_id)

    store = get_store()
    now = now_iso()
    with store.transaction():
        existing = get_user_role(user_id, project_id)
        if existing:
            store._execute(sa.update(tables.user_project_roles)
                           .where(_upr.user_id == user_id, _upr.project_id == project_id)
                           .values(role_id=stored, granted_at=now, granted_by=granted_by))
        else:
            store._execute(sa.insert(tables.user_project_roles).values(
                user_id=user_id, project_id=project_id, role_id=stored, granted_at=now, granted_by=granted_by))
        _permission_service.bump_user_versions([user_id], store)
    return get_user_role(user_id, project_id)  # type: ignore[return-value]


def revoke_role(user_id: str, project_id: str) -> None:
    """Remove a user's direct role on a project."""
    store = get_store()
    with store.transaction():
        store._execute(sa.delete(tables.user_project_roles)
                       .where(_upr.user_id == user_id, _upr.project_id == project_id))
        _permission_service.bump_user_versions([user_id], store)


# ── teams (query 643: teams exist; the API and screens are cards 4·5) ─────────

def get_team(team_id: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.teams).where(_t.team_id == team_id))


def team_member_ids(team_id: str) -> list[str]:
    rows = get_store()._fetch_all(sa.select(_tm.user_id).where(_tm.team_id == team_id))
    return [row["user_id"] for row in rows]


def create_team(name: str, created_by: Optional[str] = None) -> dict:
    """A team that belongs to no workspace yet (no grant, so no version changes). Workspaces add
    it through ``workspace_teams`` (migration 217)."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Team name is required")
    team_id = f"team_{uuid.uuid4().hex[:12]}"
    now = now_iso()
    get_store()._execute(sa.insert(tables.teams).values(
        team_id=team_id, name=name, created_by=created_by, created_at=now, updated_at=now))
    return get_team(team_id)  # type: ignore[return-value]


def delete_team(team_id: str) -> None:
    """Delete a team, its memberships and its project roles; its members' versions rise."""
    store = get_store()
    with store.transaction():
        members = team_member_ids(team_id)
        store._execute(sa.delete(tables.team_project_roles).where(_tpr.team_id == team_id))
        store._execute(sa.delete(tables.team_members).where(_tm.team_id == team_id))
        store._execute(sa.delete(tables.teams).where(_t.team_id == team_id))
        _permission_service.bump_user_versions(members, store)


def add_team_member(team_id: str, user_id: str, added_by: Optional[str] = None) -> None:
    store = get_store()
    with store.transaction():
        exists = store._fetch_one(
            sa.select(_tm.team_id).where(_tm.team_id == team_id, _tm.user_id == user_id))
        if not exists:
            store._execute(sa.insert(tables.team_members).values(
                team_id=team_id, user_id=user_id, added_by=added_by, created_at=now_iso()))
        _permission_service.bump_user_versions([user_id], store)


def remove_team_member(team_id: str, user_id: str) -> None:
    store = get_store()
    with store.transaction():
        store._execute(sa.delete(tables.team_members).where(_tm.team_id == team_id, _tm.user_id == user_id))
        _permission_service.bump_user_versions([user_id], store)


def get_team_role(team_id: str, project_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.team_project_roles).where(_tpr.team_id == team_id, _tpr.project_id == project_id))


def assign_team_role(team_id: str, project_id: str, role_id: str, granted_by: Optional[str] = None) -> dict:
    """Give a team a role on a project (replace if one exists); every member's version rises."""
    stored = project_role_id(role_id)
    store = get_store()
    now = now_iso()
    with store.transaction():
        if get_team_role(team_id, project_id):
            store._execute(sa.update(tables.team_project_roles)
                           .where(_tpr.team_id == team_id, _tpr.project_id == project_id)
                           .values(role_id=stored, granted_by=granted_by, granted_at=now))
        else:
            store._execute(sa.insert(tables.team_project_roles).values(
                team_id=team_id, project_id=project_id, role_id=stored, granted_by=granted_by, granted_at=now))
        _permission_service.bump_user_versions(team_member_ids(team_id), store)
    return get_team_role(team_id, project_id)  # type: ignore[return-value]


def revoke_team_role(team_id: str, project_id: str) -> None:
    store = get_store()
    with store.transaction():
        store._execute(sa.delete(tables.team_project_roles)
                       .where(_tpr.team_id == team_id, _tpr.project_id == project_id))
        _permission_service.bump_user_versions(team_member_ids(team_id), store)
