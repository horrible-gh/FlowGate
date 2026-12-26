"""Workspace service.

A workspace is the membership / project-access / policy boundary above projects:

* Membership: owner (exactly one), admin, member. Users stay system-wide identities.
* Project access: each workspace role has a default access ('admin' Project Admin, 'dev'
  Developer, 'review' Reviewer, 'none') and a member may carry a per-person exception for one
  project. This "workspace value" is computed at judgment time by rbac.permission_service, next
  to the person's direct and team roles (the highest one wins). Nothing is
  copied into `user_project_roles`, which holds direct grants only. A change here raises the
  permission version of the people it affects in the same transaction (`sync`).
* Policy: which AI / Agent the workspace's projects may use ('off' = no extra limit,
  'allowlist' = approved entries only) and who may create a project there.

A disabled workspace keeps its members, defaults and exceptions but gives no workspace value to
anyone, so re-enabling restores exactly the previous access.
"""
from __future__ import annotations

import re
import uuid
from flowgate.account.identity.repository.users import public_email
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import connection as _connection
from flowgate.infra.db import tables
from flowgate.account.identity.repository import workspaces as _db
from flowgate.account.identity.rbac import permission as _permission_service
from flowgate.account.identity.rbac import role as role_service

ROLES = ("owner", "admin", "member")
MEMBER_ROLES = ("admin", "member")
ACCESS_LEVELS = ("admin", "dev", "review", "none")
PROJECT_CREATE_POLICIES = ("owner", "owner_admin", "all")
AI_MODES = {"all": "off", "allow": "allowlist"}
RESOURCE_TYPES = ("provider", "agent")
NAME_MAX = 100

_u = tables.users.c
_p = tables.projects.c
_m = tables.workspace_members.c
_w = tables.workspaces.c
_upr = tables.user_project_roles.c
_ap = tables.ai_providers.c
_ag = tables.agents.c

# Project access level -> the fixed project role it gives (the viewer role has no access value).
ACCESS_TO_ROLE = dict(_permission_service.ACCESS_TO_ROLE)
# A project role (or old alias) read back as an access level.
ROLE_TO_ACCESS = {
    **_permission_service.ROLE_TO_ACCESS,
    **{alias: _permission_service.ROLE_TO_ACCESS[role] for alias, role in _permission_service.ROLE_ALIASES.items()},
}


class WorkspaceError(Exception):
    """A rejected workspace operation; `code` is the stable client-facing reason."""

    def __init__(self, status: int, code: str, message: str = "", details: Optional[dict] = None):
        super().__init__(message or code)
        self.status = status
        self.code = code
        # extra fields of the error body next to `code` (e.g. the teams of `member_via_team`)
        self.details = details or {}


def _store():
    return _connection.get_store()


def _is_sys_admin(user: Optional[dict]) -> bool:
    return bool(user and user.get("is_admin"))


def user_state(row: dict) -> str:
    """'disabled' / 'invited' (has a pending invitation and never signed in) / 'active'."""
    if not row.get("is_active"):
        return "disabled"
    if row.get("invited_at") and not row.get("last_login_at"):
        return "invited"
    return "active"


def _normalize_name(name: Optional[str]) -> tuple[str, str]:
    value = re.sub(r"\s+", " ", (name or "").strip())
    if not value:
        raise WorkspaceError(422, "name_required")
    if len(value) > NAME_MAX:
        raise WorkspaceError(422, "name_too_long")
    return value, value.lower()


# ── default workspace / project mapping ──────────────────────────────────────

def ensure_default_workspace() -> dict:
    """The default workspace, created when missing; an ownerless default gets the oldest active
    system administrator as owner (a fresh install runs migration 136 before any user exists)."""
    ws = _db.get_default()
    if ws is None:
        ws = _db.get(_db.DEFAULT_WORKSPACE_ID)
        if ws is None:
            ws = _db.create({
                "workspace_id": _db.DEFAULT_WORKSPACE_ID, "name": "FlowGate Workspace",
                "name_key": "flowgate workspace", "is_default": 1, "project_create_policy": "all",
            })
        else:
            ws = _db.update(ws["workspace_id"], {"is_default": 1})
    if not _db.owners().get(ws["workspace_id"]):
        admin = _store()._fetch_one(
            sa.select(_u.user_id).where(_u.is_admin == 1, _u.is_active == 1)
            .order_by(_u.created_at, _u.user_id).limit(1)
        )
        if admin:
            existing = _db.get_member(ws["workspace_id"], admin["user_id"])
            if existing:
                _db.set_member_role(ws["workspace_id"], admin["user_id"], "owner")
            else:
                _db.add_member(ws["workspace_id"], admin["user_id"], "owner", None)
    return ws


def workspace_id_of_project(project_id: str) -> Optional[str]:
    row = _store()._fetch_one(sa.select(_p.workspace_id).where(_p.project_id == project_id))
    if row is None or project_id == _db.SYSTEM_PROJECT:
        return None
    return row.get("workspace_id") or ensure_default_workspace()["workspace_id"]


def _projects_of(ws: dict) -> list[dict]:
    return _db.list_projects(ws["workspace_id"], include_unassigned=bool(ws.get("is_default")))


# ── authorization ────────────────────────────────────────────────────────────

def _require(workspace_id: str) -> dict:
    ws = _db.get(workspace_id)
    if not ws:
        raise WorkspaceError(404, "workspace_not_found")
    return ws


def member_role(workspace_id: str, user_id: Optional[str]) -> Optional[str]:
    """The final workspace role: added directly or through an active team of the workspace."""
    if not user_id:
        return None
    row = _db.effective_member(workspace_id, user_id)
    return row["role"] if row else None


def _via_team(workspace_id: str, user_id: str) -> WorkspaceError:
    """The refusal for a per-person edit of someone who is a member through teams only."""
    entry = _db.effective_member(workspace_id, user_id) or {"teams": []}
    return WorkspaceError(409, "member_via_team", details={
        "teams": [{"team_id": t["team_id"], "name": t["name"]} for t in entry["teams"]]})


def can_view(user: dict, ws: dict) -> bool:
    from flowgate.account.identity.rbac import access

    return access.can_workspace(user, ws, "workspace.view")


def can_manage(user: dict, ws: dict) -> bool:
    """Members, project access and policy: system admin or workspace owner/admin, in an active
    workspace (a disabled one keeps only viewing and re-enabling, design 2.2-B 4)."""
    from flowgate.account.identity.rbac import access

    return access.can_workspace(user, ws, "workspace.member.manage")


def can_admin(user: dict, ws: dict) -> bool:
    """Rename / disable / delete: system admin or the workspace owner."""
    from flowgate.account.identity.rbac import access

    return access.can_workspace(user, ws, "workspace.admin")


def can_transfer_owner(user: dict, ws: dict) -> bool:
    """Hand over / name the Owner: only the current owner while the workspace has one, a system
    administrator only when it has none. A disabled workspace follows the same rule."""
    owners = {row["user_id"] for row in _store()._fetch_all(
        sa.select(_m.user_id).where(_m.workspace_id == ws["workspace_id"], _m.role == "owner"))}
    if owners:
        return bool(user) and user.get("user_id") in owners
    return _is_sys_admin(user)


def _denied_code(default: str) -> str:
    """The reason of a refused workspace request. Until the grant migration has completed every
    judgment refuses a non-administrator (design 7.1), and the reason says so."""
    return default if _permission_service.migration_ready() else "rbac_migration_incomplete"


def _check(allowed: bool) -> None:
    if not allowed:
        raise WorkspaceError(403, _denied_code("forbidden"))


def can_create_project(user: dict, workspace_id: str) -> bool:
    from flowgate.account.identity.rbac import access

    ws = _db.get(workspace_id)
    if not ws:
        return False
    return access.can_workspace(user, ws, "workspace.project.create")


# ── workspace value + permission versions ────────────────────────────────────

def _default_access(ws: dict, role: str) -> str:
    return ws.get(f"default_access_{role}") or "none"


def _effective(ws: dict, role: str, exception: Optional[str]) -> str:
    return exception or _default_access(ws, role)


def sync(workspace_id: str, user_ids: Optional[Iterable[str]] = None,
         project_ids: Optional[Iterable[str]] = None, actor: Optional[str] = None) -> None:
    """A workspace record changed for these members (all members when None): raise their
    permission version on the caller's transaction. The workspace value itself is computed at
    judgment time, so nothing is copied into user_project_roles. `project_ids` / `actor` are
    kept for callers; the version covers every project of the person."""
    members = [m["user_id"] for m in _db.list_members(workspace_id)]
    targets = members if user_ids is None else [uid for uid in user_ids if uid]
    _permission_service.bump_user_versions(targets, _store())


def _revoke_workspace_roles(ws: dict, user_id: str) -> None:
    """Removing a person's direct membership: their direct roles on its projects go too. Team
    memberships stay (a team is no longer inside one workspace), so someone who is also in a team
    added to this workspace remains a member through that team."""
    for project in _projects_of(ws):
        if role_service.get_user_role(user_id, project["project_id"]):
            role_service.revoke_role(user_id, project["project_id"])


# ── views ────────────────────────────────────────────────────────────────────

def _summary(ws: dict, user: dict, member_counts: dict, project_counts: dict, owners: dict,
             delete_blockers: dict) -> dict:
    from flowgate.account.identity.rbac import capabilities

    owner = owners.get(ws["workspace_id"])
    projects = project_counts.get(ws["workspace_id"], 0)
    if ws.get("is_default"):
        projects += project_counts.get(None, 0)
    blockers = delete_blockers.get(ws["workspace_id"]) or {}
    return {
        "workspace_id": ws["workspace_id"],
        "name": ws["name"],
        "status": ws["status"],
        "is_default": bool(ws.get("is_default")),
        "member_count": member_counts.get(ws["workspace_id"], 0),
        "project_count": projects,
        # what delete_workspace would refuse on (same counts as its workspace_not_empty details),
        # so the list can lock the delete button and say why before the request is sent
        "delete_blockers": {"projects": projects, "members": blockers.get("members", 0),
                            "teams": blockers.get("teams", 0)},
        "ai_policy_mode": ws.get("ai_policy_mode") or "off",
        "owner": {"user_id": owner["user_id"], "username": owner["username"], "email": public_email(owner.get("email"))}
        if owner else None,
        "my_role": member_role(ws["workspace_id"], user.get("user_id")),
        "capabilities": capabilities.workspace(user, ws),
        "can_manage": can_manage(user, ws),
        "can_admin": can_admin(user, ws),
        "can_transfer_owner": can_transfer_owner(user, ws),
    }


def list_workspaces(user: dict) -> dict:
    ensure_default_workspace()
    member_counts, project_counts, owners = _db.member_counts(), _db.project_counts(), _db.owners()
    delete_blockers = _db.delete_blockers()
    items = [
        _summary(ws, user, member_counts, project_counts, owners, delete_blockers)
        for ws in _db.list_all() if can_view(user, ws)
    ]
    return {"workspaces": items, "can_create": _is_sys_admin(user)}


def get_detail(user: dict, workspace_id: str) -> dict:
    ensure_default_workspace()
    ws = _require(workspace_id)
    _check(can_view(user, ws))
    summary = _summary(ws, user, _db.member_counts(), _db.project_counts(), _db.owners(), _db.delete_blockers())
    from flowgate.account.identity.rbac import access

    all_projects = _projects_of(ws)
    projects = [p for p in all_projects if access.can(user, p["project_id"], "project.view")]
    active_projects = [p["project_id"] for p in all_projects if p.get("is_active", 1)]
    exceptions = _db.list_exceptions(workspace_id)
    exc_map = {(e["project_id"], e["user_id"]): e["access"] for e in exceptions}
    members = []
    for row in _db.list_members(workspace_id):
        accessible = sum(
            1 for pid in active_projects
            if _effective(ws, row["role"], exc_map.get((pid, row["user_id"]))) != "none"
        )
        members.append({
            "user_id": row["user_id"],
            "username": row["username"],
            "email": public_email(row.get("email")),
            "role": row["role"],
            "direct_role": row["direct_role"],
            "sources": row["sources"],
            "state": user_state(row),
            "is_system_admin": bool(row.get("is_admin")),
            "last_login_at": row.get("last_login_at"),
            "joined_at": row.get("joined_at"),
            "project_count": 0 if ws["status"] != "active" else accessible,
        })
    return {
        **summary,
        "members": members,
        "projects": [
            {"project_id": p["project_id"], "project_name": p["project_name"], "is_active": bool(p.get("is_active", 1))}
            for p in projects
        ],
        "active_project_count": len(active_projects),
        "access": {
            "defaults": {role: _default_access(ws, role) for role in ROLES},
            "exceptions": [
                {"project_id": e["project_id"], "user_id": e["user_id"], "access": e["access"]}
                for e in exceptions
            ],
        },
        "policy": _policy_view(ws),
    }


def _policy_view(ws: dict) -> dict:
    names = _resource_names()
    entries = []
    for entry in _db.list_allowlist(ws["workspace_id"]):
        if entry["status"] != "approved":
            continue
        key = (entry["resource_type"], entry["resource_id"])
        entries.append({
            "resource_type": entry["resource_type"],
            "resource_id": entry["resource_id"],
            "name": names.get(key, {}).get("name") or entry["resource_id"],
            "available": key in names,
            "status": entry["status"],
            "source": entry["source"],
        })
    return {
        "ai_mode": "allow" if ws.get("ai_policy_mode") == "allowlist" else "all",
        "allowlist": entries,
        "project_create": ws.get("project_create_policy") or "owner_admin",
    }


# ── workspace lifecycle ──────────────────────────────────────────────────────

def create_workspace(user: dict, name: str, owner_user_id: Optional[str]) -> dict:
    _check(_is_sys_admin(user))
    display, key = _normalize_name(name)
    if _db.get_by_name_key(key):
        raise WorkspaceError(409, "duplicate_name")
    owner_id = owner_user_id or user.get("user_id")
    owner = _store()._fetch_one(sa.select(_u.user_id, _u.is_active).where(_u.user_id == owner_id))
    if not owner or not owner.get("is_active"):
        raise WorkspaceError(422, "owner_invalid")
    workspace_id = f"ws_{uuid.uuid4().hex[:12]}"
    with _store().transaction():
        _db.create({"workspace_id": workspace_id, "name": display, "name_key": key,
                    "created_by": user.get("user_id")})
        _db.add_member(workspace_id, owner_id, "owner", user.get("user_id"))
    return get_detail(user, workspace_id)


def update_workspace(user: dict, workspace_id: str, name: Optional[str] = None,
                     status: Optional[str] = None) -> dict:
    ws = _require(workspace_id)
    _check(can_admin(user, ws))
    updates: dict = {}
    if name is not None:
        display, key = _normalize_name(name)
        clash = _db.get_by_name_key(key)
        if clash and clash["workspace_id"] != workspace_id:
            raise WorkspaceError(409, "duplicate_name")
        updates.update(name=display, name_key=key)
    if status is not None:
        if status not in ("active", "disabled"):
            raise WorkspaceError(422, "status_invalid")
        if status == "disabled" and ws.get("is_default"):
            raise WorkspaceError(409, "default_workspace_locked")
        updates["status"] = status
    with _store().transaction():
        _db.update(workspace_id, updates)
        if "status" in updates and updates["status"] != ws["status"]:
            sync(workspace_id, actor=user.get("user_id"))
    return get_detail(user, workspace_id)


def delete_workspace(user: dict, workspace_id: str) -> None:
    ws = _require(workspace_id)
    _check(can_admin(user, ws))
    if ws.get("is_default"):
        raise WorkspaceError(409, "default_workspace_locked")
    projects = len(_projects_of(ws))
    # direct members only: list_members also returns people who came in through teams only
    members = sum(1 for m in _db.list_members(workspace_id) if m["direct_role"] in ("admin", "member"))
    teams = len(_db.list_workspace_teams(workspace_id))
    if projects or members or teams:
        # tell the client what is left: projects, non-owner direct members, teams added
        raise WorkspaceError(409, "workspace_not_empty",
                             details={"projects": projects, "members": members, "teams": teams})
    _db.delete(workspace_id)


# ── members ──────────────────────────────────────────────────────────────────

def list_member_candidates(user: dict, workspace_id: str, query: Optional[str] = None) -> list[dict]:
    ws = _require(workspace_id)
    _check(can_manage(user, ws))
    direct_member = sa.select(_m.user_id).where(_m.workspace_id == workspace_id, _m.user_id == _u.user_id)
    statement = (
        sa.select(_u.user_id, _u.username, _u.email, _u.is_active, _u.invited_at, _u.last_login_at)
        .where(_u.is_active == 1, sa.not_(sa.exists(direct_member)))
    )
    if query:
        pattern = f"%{query}%"
        statement = statement.where(sa.or_(
            _u.username.like(pattern),
            sa.and_(_u.email.not_like("os-no-email:%"), _u.email.like(pattern)),
        ))
    statement = statement.order_by(_u.username).limit(50)
    return [
        {"user_id": r["user_id"], "username": r["username"], "email": public_email(r.get("email")), "state": user_state(r)}
        for r in _store()._fetch_all(statement)
    ]


def add_member(user: dict, workspace_id: str, target_user_id: str, role: str) -> dict:
    ws = _require(workspace_id)
    _check(can_manage(user, ws))
    if role not in MEMBER_ROLES:
        raise WorkspaceError(422, "role_invalid")
    target = _store()._fetch_one(sa.select(_u.user_id, _u.is_active).where(_u.user_id == target_user_id))
    if not target:
        raise WorkspaceError(404, "user_not_found")
    if not target.get("is_active"):
        raise WorkspaceError(422, "user_disabled")
    if _db.get_member(workspace_id, target_user_id):
        raise WorkspaceError(409, "already_member")
    with _store().transaction():
        _db.add_member(workspace_id, target_user_id, role, user.get("user_id"))
        sync(workspace_id, [target_user_id], actor=user.get("user_id"))
    return get_detail(user, workspace_id)


def change_member_role(user: dict, workspace_id: str, target_user_id: str, role: str) -> dict:
    ws = _require(workspace_id)
    _check(can_manage(user, ws))
    if role not in MEMBER_ROLES:
        raise WorkspaceError(422, "role_invalid")
    current = _db.get_member(workspace_id, target_user_id)
    if not current:
        if _db.effective_member(workspace_id, target_user_id):
            raise _via_team(workspace_id, target_user_id)
        raise WorkspaceError(404, "member_not_found")
    if current["role"] == "owner":
        raise WorkspaceError(409, "owner_locked")
    with _store().transaction():
        _db.set_member_role(workspace_id, target_user_id, role)
        sync(workspace_id, [target_user_id], actor=user.get("user_id"))
    return get_detail(user, workspace_id)


def remove_member(user: dict, workspace_id: str, target_user_id: str) -> dict:
    """Remove the person's direct membership, exceptions and direct project roles. Someone who
    is a member through teams only cannot be removed one by one (409 member_via_team)."""
    ws = _require(workspace_id)
    _check(can_manage(user, ws))
    current = _db.get_member(workspace_id, target_user_id)
    if not current:
        if _db.effective_member(workspace_id, target_user_id):
            raise _via_team(workspace_id, target_user_id)
        raise WorkspaceError(404, "member_not_found")
    if current["role"] == "owner":
        raise WorkspaceError(409, "owner_locked")
    with _store().transaction():
        _revoke_workspace_roles(ws, target_user_id)
        _db.remove_member(workspace_id, target_user_id)
        if not _db.effective_member(workspace_id, target_user_id):
            _db.clear_member_exceptions(workspace_id, target_user_id)
        sync(workspace_id, [target_user_id])
    return get_detail(user, workspace_id)


def transfer_owner(user: dict, workspace_id: str, target_user_id: str) -> dict:
    """Hand the Owner role to a member: in one transaction the current owner becomes Admin and the
    target becomes Owner, so the workspace never keeps zero or two owners. A direct member is
    promoted in place; someone who is in through teams only is added as a direct Owner member and
    keeps the team membership. A workspace without an owner (run by a system administrator) only
    gets the target made Owner. Nothing is deleted, so transferring back leaves the previous owner
    as Admin and the target as a direct member."""
    _require(workspace_id)
    with _store().transaction():
        # Lock the workspace row before judging, so the owner check and the change see the same
        # owner: of two concurrent requests the second is judged on the owner the first left.
        _store()._execute(
            sa.update(tables.workspaces).where(_w.workspace_id == workspace_id).values(name=_w.name))
        ws = _require(workspace_id)
        _check(can_transfer_owner(user, ws))
        current = _db.get_member(workspace_id, target_user_id)
        if not current and not _db.effective_member(workspace_id, target_user_id):
            raise WorkspaceError(404, "member_not_found")
        if current and current["role"] == "owner":
            raise WorkspaceError(409, "already_owner")
        target = _store()._fetch_one(sa.select(_u.user_id, _u.is_active).where(_u.user_id == target_user_id))
        if not target or not target.get("is_active"):
            raise WorkspaceError(422, "user_disabled")
        previous = [row["user_id"] for row in _store()._fetch_all(
            sa.select(_m.user_id).where(_m.workspace_id == workspace_id, _m.role == "owner"))]
        for owner_id in previous:
            _db.set_member_role(workspace_id, owner_id, "admin")
        if current:
            _db.set_member_role(workspace_id, target_user_id, "owner")
        else:
            # in through teams only: register a direct Owner row, team membership stays untouched
            _db.add_member(workspace_id, target_user_id, "owner", user.get("user_id"))
        sync(workspace_id, [*previous, target_user_id], actor=user.get("user_id"))
    return get_detail(user, workspace_id)


def add_user_to_workspace(workspace_id: str, user_id: str, role: str, actor: Optional[str]) -> None:
    """System user creation with a workspace: the creator is a system administrator."""
    ws = _require(workspace_id)
    if role not in MEMBER_ROLES:
        raise WorkspaceError(422, "role_invalid")
    if not _db.get_member(workspace_id, user_id):
        _db.add_member(workspace_id, user_id, role, actor)
        sync(ws["workspace_id"], [user_id], actor=actor)


# ── project access ───────────────────────────────────────────────────────────

def set_default_access(user: dict, workspace_id: str, defaults: dict) -> dict:
    ws = _require(workspace_id)
    _check(can_manage(user, ws))
    updates = {}
    for role, access in (defaults or {}).items():
        if role not in ROLES:
            raise WorkspaceError(422, "role_invalid")
        if access not in ACCESS_LEVELS:
            raise WorkspaceError(422, "access_invalid")
        updates[f"default_access_{role}"] = access
    with _store().transaction():
        _db.update(workspace_id, updates)
        sync(workspace_id, actor=user.get("user_id"))
    return get_detail(user, workspace_id)


def set_project_access(user: dict, workspace_id: str, project_id: str, target_user_id: str,
                       access: str) -> dict:
    """access 'default' clears the person's exception for that project."""
    ws = _require(workspace_id)
    _check(can_manage(user, ws))
    if access != "default" and access not in ACCESS_LEVELS:
        raise WorkspaceError(422, "access_invalid")
    if project_id not in {p["project_id"] for p in _projects_of(ws)}:
        raise WorkspaceError(404, "project_not_found")
    if not _db.effective_member(workspace_id, target_user_id):
        raise WorkspaceError(404, "member_not_found")
    with _store().transaction():
        if access == "default":
            _db.clear_exception(project_id, target_user_id)
        else:
            _db.set_exception(workspace_id, project_id, target_user_id, access, user.get("user_id"))
        sync(workspace_id, [target_user_id], [project_id], actor=user.get("user_id"))
    return get_detail(user, workspace_id)


def record_direct_assignment(user_id: str, project_id: str, role_id: Optional[str],
                             actor: Optional[str] = None, *, may_add_member: bool = True) -> None:
    """Keep the workspace record in step with a direct project role granted/revoked through the
    per-project role APIs. Runs inside the caller's transaction.

    A grant to someone outside the workspace makes them a Member (a project member is a workspace
    member, the requirement) with 'none' on every other project of it, so the grant opens exactly that
    one project. When the person's workspace value on that project is higher than the granted role,
    a 'none' exception is set, so the granted role is the role they end up with (the screens' meaning
    of "give this role"). A revoke sets 'none' where the default would reopen the project. A
    disabled workspace takes no grant, and only the four fixed roles (or an old alias) are project
    roles."""
    if project_id == _db.SYSTEM_PROJECT:
        return
    workspace_id = workspace_id_of_project(project_id)
    if not workspace_id:
        return
    ws = _db.get(workspace_id)
    member = _db.effective_member(workspace_id, user_id)
    if role_id is None:
        if not member:
            return
        if _default_access(ws, member["role"]) == "none":
            _db.clear_exception(project_id, user_id)
        else:
            _db.set_exception(workspace_id, project_id, user_id, "none", actor)
        return
    role = _permission_service.fixed_role(role_id)
    if role is None:
        raise WorkspaceError(422, "role_invalid")
    if ws.get("status") != "active":
        raise WorkspaceError(409, "workspace_disabled")
    if not member:
        if not may_add_member:
            raise WorkspaceError(403, "not_workspace_member")
        _db.add_member(workspace_id, user_id, "member", actor)
        member = {"role": "member"}
        if _default_access(ws, "member") != "none":
            for project in _projects_of(ws):
                if project["project_id"] != project_id:
                    _db.set_exception(workspace_id, project["project_id"], user_id, "none", actor)
    exception = _db.get_exception(project_id, user_id)
    value = _effective(ws, member["role"], (exception or {}).get("access"))
    workspace_role = ACCESS_TO_ROLE.get(value)
    if workspace_role and _permission_service.higher_role(workspace_role, role) != role:
        _db.set_exception(workspace_id, project_id, user_id, "none", actor)


def assign_direct_project_role(user_id: str, project_id: str, role_id: str,
                               actor: Optional[dict] = None, system_grant: bool = False) -> dict:
    """The one path for a project role granted through a per-project role API (project user settings,
    /rbac/users/{id}/roles): workspace membership/exception, the role row and its materialisation
    commit together. Pulling an outsider into the workspace needs a system-level grant
    (system_grant / system admin) or the workspace's owner/admin."""
    actor_id = (actor or {}).get("user_id")
    with _store().transaction():
        workspace_id = workspace_id_of_project(project_id)
        if workspace_id:
            ws = _db.get(workspace_id)
            may_add = system_grant or _is_sys_admin(actor) or can_manage(actor or {}, ws)
            record_direct_assignment(user_id, project_id, role_id, actor_id, may_add_member=may_add)
        row = role_service.assign_role(user_id, project_id, role_id, granted_by=actor_id)
        if workspace_id:
            sync(workspace_id, [user_id], actor=actor_id)
    return row


def revoke_direct_project_role(user_id: str, project_id: str, actor: Optional[dict] = None) -> None:
    """Counterpart of assign_direct_project_role: the role row and the workspace exception that
    keeps it revoked commit together."""
    with _store().transaction():
        record_direct_assignment(user_id, project_id, None, (actor or {}).get("user_id"))
        role_service.revoke_role(user_id, project_id)
        workspace_id = workspace_id_of_project(project_id)
        if workspace_id:
            sync(workspace_id, [user_id])

def on_project_created(user: dict, project_id: str, workspace_id: str) -> None:
    """Place a new project in its workspace and give the creator Project Admin access when the
    role default would not (a creator must be able to open what they made)."""
    ws = _require(workspace_id)
    _db.set_project_workspace(project_id, workspace_id)
    uid = user.get("user_id")
    role = member_role(workspace_id, uid)
    if role and not _is_sys_admin(user) and _default_access(ws, role) != "admin":
        _db.set_exception(workspace_id, project_id, uid, "admin", uid)
    # Everyone holding a direct or team role on the project, and the workspace's members.
    holders = [row["user_id"] for row in _store()._fetch_all(
        sa.select(_upr.user_id).where(_upr.project_id == project_id))]
    sync(workspace_id, actor=uid)
    _permission_service.bump_user_versions(holders, _store())


def resolve_create_workspace(user: dict, workspace_id: Optional[str]) -> str:
    """The workspace a new project goes to: the requested one, else the default. Raises when the
    caller may not create a project there (the workspace policy for who can create projects)."""
    target = workspace_id or ensure_default_workspace()["workspace_id"]
    ws = _db.get(target)
    if not ws:
        raise WorkspaceError(404, "workspace_not_found")
    if ws["status"] != "active":
        raise WorkspaceError(409, "workspace_disabled")
    if not can_create_project(user, target):
        raise WorkspaceError(403, _denied_code("project_create_forbidden"))
    return target


# ── policy ───────────────────────────────────────────────────────────────────

def set_policy(user: dict, workspace_id: str, ai_mode: Optional[str] = None,
               project_create: Optional[str] = None) -> dict:
    ws = _require(workspace_id)
    _check(can_manage(user, ws))
    updates = {}
    if ai_mode is not None:
        if ai_mode not in AI_MODES:
            raise WorkspaceError(422, "ai_mode_invalid")
        updates["ai_policy_mode"] = AI_MODES[ai_mode]
    if project_create is not None:
        if project_create not in PROJECT_CREATE_POLICIES:
            raise WorkspaceError(422, "project_create_invalid")
        updates["project_create_policy"] = project_create
    _db.update(workspace_id, updates)
    return get_detail(user, workspace_id)


def _resource_names() -> dict[tuple[str, str], dict]:
    names: dict[tuple[str, str], dict] = {}
    for row in _store()._fetch_all(
        sa.select(_ap.provider_id, _ap.name, _ap.kind, _ap.enabled)
        .where(_ap.project_id.is_(None), sa.func.coalesce(_ap.owner_scope, "system") == "system",
               _ap.deleted_at.is_(None))
        .order_by(_ap.sort_order, _ap.name)
    ):
        names[("provider", row["provider_id"])] = {"name": row["name"], "kind": row.get("kind"),
                                                  "enabled": bool(row.get("enabled"))}
    try:
        # a deleted Agent (deleted_at set) is no longer offered, like a deleted provider.
        agents = _store()._fetch_all(
            sa.select(_ag.agent_id, _ag.name, _ag.enabled)
            .where(_ag.owner_user_id.is_(None), _ag.deleted_at.is_(None))
            .order_by(_ag.name))
    except Exception:  # noqa: BLE001 — an install without the agent registry lists no agents
        agents = []
    for row in agents:
        names[("agent", row["agent_id"])] = {"name": row["name"], "enabled": bool(row.get("enabled"))}
    return names


def list_policy_resources(user: dict, workspace_id: str) -> dict:
    ws = _require(workspace_id)
    _check(can_manage(user, ws))
    providers, agents = [], []
    for (kind, rid), info in _resource_names().items():
        item = {"resource_type": kind, "resource_id": rid, "name": info["name"], "enabled": info["enabled"]}
        (providers if kind == "provider" else agents).append(item)
    return {"providers": providers, "agents": agents}


def allow_resource(user: dict, workspace_id: str, resource_type: str, resource_id: str) -> dict:
    ws = _require(workspace_id)
    _check(can_manage(user, ws))
    if resource_type not in RESOURCE_TYPES:
        raise WorkspaceError(422, "resource_type_invalid")
    if (resource_type, resource_id) not in _resource_names():
        raise WorkspaceError(404, "resource_not_found")
    _db.upsert_allow_entry(workspace_id, resource_type, resource_id, "approved", "admin", user.get("user_id"))
    return get_detail(user, workspace_id)


def revoke_resource(user: dict, workspace_id: str, resource_type: str, resource_id: str) -> dict:
    """Removing a chip revokes the approval (the row stays as history): a new run is refused at
    once; a run already started is not stopped."""
    ws = _require(workspace_id)
    _check(can_manage(user, ws))
    if not _db.get_allow_entry(workspace_id, resource_type, resource_id):
        raise WorkspaceError(404, "resource_not_found")
    _db.upsert_allow_entry(workspace_id, resource_type, resource_id, "revoked", "admin", user.get("user_id"))
    return get_detail(user, workspace_id)


def allowed_resource_ids(project_id: str, resource_type: str = "provider") -> Optional[set[str]]:
    """None when the project's workspace does not limit AI (policy 'off'); otherwise the approved
    ids. The server enforces this where it starts a run (ai_settings_service.resolve_effective)."""
    workspace_id = workspace_id_of_project(project_id)
    if not workspace_id:
        return None
    ws = _db.get(workspace_id)
    if not ws or ws.get("ai_policy_mode") != "allowlist":
        return None
    return {
        e["resource_id"] for e in _db.list_allowlist(workspace_id)
        if e["resource_type"] == resource_type and e["status"] == "approved"
    }


def is_agent_allowed(project_id: str, agent_id: str) -> bool:
    allowed = allowed_resource_ids(project_id, "agent")
    return allowed is None or agent_id in allowed
