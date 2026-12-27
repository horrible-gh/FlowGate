"""Teams (system-wide) and the teams added to a workspace.

A team is a set of people that belongs to no workspace (migration 217). It is added to any
number of workspaces with a role (admin / member, never owner); its members are then members
of each of those workspaces (rbac.permission.workspace_memberships).

GET    /api/v1/teams                                 list (system admin, or workspace.member.manage anywhere)
GET    /api/v1/teams/{tid}                           detail: members, workspaces, project roles
POST   /api/v1/teams                                 create (system admin)
PATCH  /api/v1/teams/{tid}                           rename (system admin)
POST   /api/v1/teams/{tid}/disable                   turn off (system admin)
POST   /api/v1/teams/{tid}/enable                    turn back on (system admin)
PUT    /api/v1/teams/{tid}/members/{uid}             add a person (system admin)
DELETE /api/v1/teams/{tid}/members/{uid}             remove a person (system admin)
GET    /api/v1/workspaces/{wid}/teams                teams added to the workspace, with members
PUT    /api/v1/workspaces/{wid}/teams/{tid}          add the team or change its role (workspace.member.manage)
DELETE /api/v1/workspaces/{wid}/teams/{tid}          take the team out (its project roles there go too)

Every change runs through ``mutation.change`` (``?revision=`` / ``?preview=true``) and raises the
permission version of the people it affects.
"""
from __future__ import annotations

from typing import Literal

import sqlalchemy as sa
from fastapi import Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.repository import users, workspaces
from flowgate.account.identity.repository.users import public_email
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.account.identity.rbac import (
    access,
    mutation,
    permission as permission_service,
    role as role_service,
)
from flowgate.account.identity.workspaces import service as ws

MANAGE = "workspace.member.manage"

_t = tables.teams.c
_tm = tables.team_members.c
_r = tables.team_project_roles.c
_p = tables.projects.c
_u = tables.users.c
_w = tables.workspaces.c
_wt = tables.workspace_teams.c


class TeamName(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class WorkspaceTeamRole(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["admin", "member"] = "member"


# ── judgments ────────────────────────────────────────────────────────────────

def _require_admin(actor):
    ws._check(access.is_admin(actor))


def can_read(actor) -> bool:
    """System administrators, and anyone who manages the members of some workspace."""
    if access.is_admin(actor):
        return True
    return any(access.can_workspace(actor, row, MANAGE) for row in workspaces.list_all())


def _team(team_id):
    team = role_service.get_team(team_id)
    if not team:
        raise ws.WorkspaceError(404, "team_not_found")
    return team


def _named(name, team_id=None):
    """A trimmed team name that no other team uses (names are unique across the install)."""
    name = name.strip()
    if not name:
        raise ws.WorkspaceError(422, "name_required")
    row = get_store()._fetch_one(sa.select(_t.team_id).where(sa.func.lower(_t.name) == sa.func.lower(name)))
    if row and row["team_id"] != team_id:
        raise ws.WorkspaceError(409, "team_name_exists")
    return name


# ── reads ────────────────────────────────────────────────────────────────────

def team_grants(team_id):
    return get_store()._fetch_all(
        sa.select(_r.project_id, _p.project_name, _p.workspace_id, _r.role_id)
        .select_from(tables.team_project_roles)
        .outerjoin(tables.projects, _p.project_id == _r.project_id)
        .where(_r.team_id == team_id)
        .order_by(_r.project_id)
    )


def team_members(team_id):
    rows = get_store()._fetch_all(
        sa.select(_u.user_id, _u.username, _u.email, _u.is_active, _u.invited_at, _u.last_login_at,
                  _tm.created_at.label("added_at"))
        .select_from(tables.team_members)
        .join(tables.users, _u.user_id == _tm.user_id)
        .where(_tm.team_id == team_id)
        .order_by(_u.username)
    )
    return [{"user_id": row["user_id"], "username": row["username"], "email": public_email(row.get("email")),
             "state": ws.user_state(row), "added_at": row["added_at"]} for row in rows]


def _team_workspaces(team_id):
    return [{"workspace_id": row["workspace_id"], "name": row["name"], "status": row["status"],
             "role": row["role"]} for row in workspaces.workspaces_of_team(team_id)]


def _view(team):
    return {"team_id": team["team_id"], "name": team["name"], "is_active": bool(team["is_active"]),
            "created_at": team["created_at"], "updated_at": team["updated_at"]}


def _affected_projects(team_id, workspace_ids=None):
    """Projects whose access a change of this team can alter: the team's project roles and the
    projects of the workspaces it is added to (their role defaults apply to its members)."""
    projects = {row["project_id"] for row in team_grants(team_id)}
    linked = workspaces.workspaces_of_team(team_id) if workspace_ids is None else [
        workspaces.get(workspace_id) for workspace_id in workspace_ids]
    for row in linked:
        if row:
            projects.update(p["project_id"] for p in ws._projects_of(row))
    return sorted(projects)


def _bump(team_id):
    permission_service.bump_user_versions(role_service.team_member_ids(team_id), get_store())


# ── /teams ───────────────────────────────────────────────────────────────────

def _mutate(actor, operation, target, prepare, revision, preview):
    def check():
        _require_admin(actor)
        return prepare()

    return mutation.change(actor, operation, target, check, revision=revision, preview=preview)


def install_teams(router, run):
    """Add the system-wide team endpoints."""
    root = "/teams"

    @router.get(root)
    def list_teams(actor: dict = Depends(get_current_user)):
        def read():
            ws._check(can_read(actor))
            store = get_store()
            counts = {row["team_id"]: int(row["cnt"]) for row in store._fetch_all(
                sa.select(_tm.team_id, sa.func.count().label("cnt")).group_by(_tm.team_id))}
            linked: dict[str, list] = {}
            for row in store._fetch_all(
                sa.select(_wt.team_id, _w.workspace_id, _w.name, _w.status, _wt.role)
                .select_from(tables.workspace_teams)
                .join(tables.workspaces, _w.workspace_id == _wt.workspace_id)
                .order_by(_w.is_default.desc(), _w.name)
            ):
                linked.setdefault(row["team_id"], []).append(
                    {"workspace_id": row["workspace_id"], "name": row["name"], "status": row["status"],
                     "role": row["role"]})
            return {
                "teams": [{**_view(team), "member_count": counts.get(team["team_id"], 0),
                           "workspaces": linked.get(team["team_id"], [])}
                          for team in store._fetch_all(sa.select(tables.teams).order_by(_t.name, _t.team_id))],
                "can_manage": access.is_admin(actor),
            }
        return run(read)

    @router.get(root + "/{team_id}")
    def get_team(team_id: str, actor: dict = Depends(get_current_user)):
        def read():
            ws._check(can_read(actor))
            team = _team(team_id)
            return {**_view(team), "created_by": team.get("created_by"), "members": team_members(team_id),
                    "workspaces": _team_workspaces(team_id), "project_roles": team_grants(team_id),
                    "can_manage": access.is_admin(actor)}
        return run(read)

    @router.post(root, status_code=201)
    def create(body: TeamName, revision: int | None = Query(None), preview: bool = Query(False),
               actor: dict = Depends(get_current_user)):
        def prepare():
            name = _named(body.name)
            return (), lambda: _view(role_service.create_team(name, actor["user_id"]))
        return run(lambda: _mutate(actor, "team.create", "teams", prepare, revision, preview))

    @router.patch(root + "/{team_id}")
    def rename(team_id: str, body: TeamName, revision: int | None = Query(None),
               preview: bool = Query(False), actor: dict = Depends(get_current_user)):
        def prepare():
            _team(team_id)
            name = _named(body.name, team_id)

            def apply():
                get_store()._execute(sa.update(tables.teams).where(_t.team_id == team_id)
                                     .values(name=name, updated_at=now_iso()))
                return _view(role_service.get_team(team_id))
            return (), apply
        return run(lambda: _mutate(actor, "team.rename", team_id, prepare, revision, preview))

    @router.post(root + "/{team_id}/disable")
    def disable(team_id: str, revision: int | None = Query(None), preview: bool = Query(False),
                actor: dict = Depends(get_current_user)):
        def prepare():
            _team(team_id)

            def apply():
                get_store()._execute(sa.update(tables.teams).where(_t.team_id == team_id)
                                     .values(is_active=0, updated_at=now_iso()))
                _bump(team_id)
                return _view(role_service.get_team(team_id))
            return _affected_projects(team_id), apply
        return run(lambda: _mutate(actor, "team.disable", team_id, prepare, revision, preview))

    @router.post(root + "/{team_id}/enable")
    def enable(team_id: str, revision: int | None = Query(None), preview: bool = Query(False),
               actor: dict = Depends(get_current_user)):
        def prepare():
            _team(team_id)

            def apply():
                current = role_service.get_team(team_id)
                if current["is_active"]:
                    # already on: nothing changes, so the stored row (and updated_at) is returned as is
                    return _view(current)
                # turning off kept members, workspace links and project roles: they all come back
                get_store()._execute(sa.update(tables.teams).where(_t.team_id == team_id)
                                     .values(is_active=1, updated_at=now_iso()))
                _bump(team_id)
                return _view(role_service.get_team(team_id))
            return _affected_projects(team_id), apply
        return run(lambda: _mutate(actor, "team.enable", team_id, prepare, revision, preview))

    def member_change(team_id, user_id, add, actor, revision, preview):
        def prepare():
            team = _team(team_id)
            if add:
                if not team["is_active"]:
                    raise ws.WorkspaceError(409, "team_disabled")
                target = users.get_by_id(user_id)
                if not target:
                    raise ws.WorkspaceError(404, "user_not_found")
                if not target["is_active"]:
                    raise ws.WorkspaceError(422, "user_inactive")

                def apply():
                    role_service.add_team_member(team_id, user_id, actor["user_id"])
                    return {"team_id": team_id, "user_id": user_id, "member": True}
            else:
                def apply():
                    store = get_store()
                    if user_id not in role_service.team_member_ids(team_id):
                        # not a member of this team: nothing is removed, so nothing else is cleaned up
                        return {"team_id": team_id, "user_id": user_id, "member": False}
                    role_service.remove_team_member(team_id, user_id)
                    # someone no longer in a workspace of this team loses its project roles there
                    for workspace in workspaces.workspaces_of_team(team_id):
                        if not workspaces.effective_member(workspace["workspace_id"], user_id):
                            ws._revoke_workspace_roles(workspace, user_id)
                            workspaces.clear_member_exceptions(workspace["workspace_id"], user_id)
                    permission_service.bump_user_versions([user_id], store)
                    return {"team_id": team_id, "user_id": user_id, "member": False}
            return _affected_projects(team_id), apply
        op = "team.member.add" if add else "team.member.remove"
        return run(lambda: _mutate(actor, op, f"{team_id}/{user_id}", prepare, revision, preview))

    @router.put(root + "/{team_id}/members/{user_id}")
    def add_member(team_id: str, user_id: str, revision: int | None = Query(None),
                   preview: bool = Query(False), actor: dict = Depends(get_current_user)):
        return member_change(team_id, user_id, True, actor, revision, preview)

    @router.delete(root + "/{team_id}/members/{user_id}")
    def remove_member(team_id: str, user_id: str, revision: int | None = Query(None),
                      preview: bool = Query(False), actor: dict = Depends(get_current_user)):
        return member_change(team_id, user_id, False, actor, revision, preview)


# ── /workspaces/{workspace_id}/teams ─────────────────────────────────────────

def _workspace(actor, workspace_id):
    workspace = ws._require(workspace_id)
    ws._check(access.can_workspace(actor, workspace, MANAGE))
    return workspace


def _link_change(actor, workspace_id, team_id, role, revision, preview):
    """Add the team / change its role (role given) or take it out (role None)."""
    def prepare():
        workspace = _workspace(actor, workspace_id)
        team = _team(team_id)
        current = workspaces.get_workspace_team(workspace_id, team_id)
        project_ids = [project["project_id"] for project in ws._projects_of(workspace)]
        if role is None:
            if not current:
                raise ws.WorkspaceError(404, "team_not_in_workspace")

            def apply():
                store = get_store()
                members = role_service.team_member_ids(team_id)
                workspaces.remove_workspace_team(workspace_id, team_id)
                # the team's roles on this workspace's projects end with the link
                for project_id in project_ids:
                    store._execute(sa.delete(tables.team_project_roles)
                                   .where(_r.team_id == team_id, _r.project_id == project_id))
                # someone still a member another way (directly or another team) keeps the
                # project roles and exceptions; anyone else loses both
                for user_id in members:
                    if not workspaces.effective_member(workspace_id, user_id):
                        ws._revoke_workspace_roles(workspace, user_id)
                        workspaces.clear_member_exceptions(workspace_id, user_id)
                permission_service.bump_user_versions(members, store)
                return {"workspace_id": workspace_id, "team_id": team_id, "role": None}
        else:
            if not team["is_active"]:
                raise ws.WorkspaceError(409, "team_disabled")

            def apply():
                workspaces.set_workspace_team(workspace_id, team_id, role, actor["user_id"])
                _bump(team_id)
                return {"workspace_id": workspace_id, "team_id": team_id, "role": role}
        return project_ids, apply

    op = "workspace_team_remove" if role is None else "workspace_team_set"
    return mutation.change(actor, op, f"{workspace_id}/{team_id}", prepare, revision=revision, preview=preview)


def install(router, run):
    """Add the workspace team endpoints, then the system-wide team endpoints, to the router."""
    root = "/workspaces/{workspace_id}/teams"

    @router.get(root)
    def list_workspace_teams(workspace_id: str, actor: dict = Depends(get_current_user)):
        def read():
            _workspace(actor, workspace_id)
            teams = []
            for row in workspaces.list_workspace_teams(workspace_id):
                members = team_members(row["team_id"])
                teams.append({"team_id": row["team_id"], "name": row["name"], "is_active": bool(row["is_active"]),
                              "role": row["role"], "added_at": row["added_at"],
                              "member_count": len(members), "members": members})
            return {"teams": teams}
        return run(read)

    @router.put(root + "/{team_id}")
    def set_workspace_team(workspace_id: str, team_id: str, body: WorkspaceTeamRole,
                           revision: int | None = Query(None), preview: bool = Query(False),
                           actor: dict = Depends(get_current_user)):
        return run(lambda: _link_change(actor, workspace_id, team_id, body.role, revision, preview))

    @router.delete(root + "/{team_id}")
    def remove_workspace_team(workspace_id: str, team_id: str, revision: int | None = Query(None),
                              preview: bool = Query(False), actor: dict = Depends(get_current_user)):
        return run(lambda: _link_change(actor, workspace_id, team_id, None, revision, preview))

    install_teams(router, run)
