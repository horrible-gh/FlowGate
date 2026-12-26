"""Workspace CRUD (migration 136).

Every function reads the store through the `connection` module attribute, so a test that swaps
`connection.get_store` reaches these queries as well.
"""
from __future__ import annotations

from typing import Any, Optional

import sqlalchemy as sa

from flowgate.infra.db import connection as _connection
from flowgate.infra.db import tables
from flowgate.infra.db.connection import now_iso
from flowgate.account.identity.repository.users import public_email

DEFAULT_WORKSPACE_ID = "ws_default"
SYSTEM_PROJECT = "__SYSTEM__"

_w = tables.workspaces.c
_p = tables.projects.c
_u = tables.users.c
_m = tables.workspace_members.c
_t = tables.teams.c
_wt = tables.workspace_teams.c
_x = tables.workspace_project_access.c
_a = tables.workspace_ai_allowlist.c


def _store():
    return _connection.get_store()


# ── workspaces ───────────────────────────────────────────────────────────────

def get(workspace_id: str) -> Optional[dict]:
    return _store()._fetch_one(sa.select(tables.workspaces).where(_w.workspace_id == workspace_id))


def get_by_name_key(name_key: str) -> Optional[dict]:
    return _store()._fetch_one(sa.select(tables.workspaces).where(_w.name_key == name_key))


def get_default() -> Optional[dict]:
    return _store()._fetch_one(
        sa.select(tables.workspaces).where(_w.is_default == 1).order_by(_w.created_at, _w.workspace_id).limit(1)
    )


def list_all() -> list[dict]:
    return _store()._fetch_all(
        sa.select(tables.workspaces).order_by(_w.is_default.desc(), _w.created_at, _w.workspace_id))


def create(data: dict[str, Any]) -> dict:
    now = now_iso()
    _store()._execute(sa.insert(tables.workspaces).values(
        workspace_id=data["workspace_id"], name=data["name"], name_key=data["name_key"],
        status=data.get("status", "active"), is_default=int(data.get("is_default", 0)),
        ai_policy_mode=data.get("ai_policy_mode", "off"),
        project_create_policy=data.get("project_create_policy", "owner_admin"),
        default_access_owner=data.get("default_access_owner", "admin"),
        default_access_admin=data.get("default_access_admin", "dev"),
        default_access_member=data.get("default_access_member", "none"),
        created_by=data.get("created_by"), created_at=now, updated_at=now,
    ))
    return get(data["workspace_id"])  # type: ignore[return-value]


def update(workspace_id: str, updates: dict[str, Any]) -> Optional[dict]:
    updates = {k: v for k, v in updates.items() if k not in ("workspace_id", "created_at", "created_by")}
    if updates:
        updates["updated_at"] = now_iso()
        _store()._execute(sa.update(tables.workspaces).where(_w.workspace_id == workspace_id).values(updates))
    return get(workspace_id)


def delete(workspace_id: str) -> None:
    _store()._execute(sa.delete(tables.workspaces).where(_w.workspace_id == workspace_id))


# ── projects ─────────────────────────────────────────────────────────────────

def list_projects(workspace_id: str, include_unassigned: bool = False) -> list[dict]:
    """Projects in a workspace. The default workspace also owns rows whose workspace_id is NULL
    (a project inserted by a path that predates migration 136)."""
    # Only ``include_unassigned`` reads the projects without a workspace (``== None`` would be IS NULL).
    in_workspace = sa.null() if workspace_id is None else _p.workspace_id == workspace_id
    if include_unassigned:
        in_workspace = sa.or_(in_workspace, _p.workspace_id.is_(None))
    return _store()._fetch_all(
        sa.select(_p.project_id, _p.project_name, _p.is_active, _p.color, _p.workspace_id)
        .where(_p.project_id != SYSTEM_PROJECT, in_workspace)
        .order_by(_p.project_name, _p.project_id)
    )


def project_counts() -> dict[Optional[str], int]:
    rows = _store()._fetch_all(
        sa.select(_p.workspace_id, sa.func.count().label("cnt"))
        .where(_p.project_id != SYSTEM_PROJECT)
        .group_by(_p.workspace_id)
    )
    return {row["workspace_id"]: int(row["cnt"]) for row in rows}


def set_project_workspace(project_id: str, workspace_id: str) -> None:
    from flowgate.infra.db import meta_cache

    _store()._execute(sa.update(tables.projects).where(_p.project_id == project_id)
                      .values(workspace_id=workspace_id, updated_at=now_iso()))
    meta_cache.invalidate_project(project_id)


# ── members ──────────────────────────────────────────────────────────────────

# Membership is judged by one rule (rbac.permission.workspace_memberships): added directly, or a
# member of an active team that was added to the workspace. `get_member` is the direct row only
# (what the per-person add / role change / remove edits); everything else reads the rule.

_ROLE_ORDER = {"owner": 0, "admin": 1, "member": 2}


def _memberships(workspace_id: Optional[str] = None, user_id: Optional[str] = None) -> dict:
    from flowgate.account.identity.rbac import permission as _permission

    return _permission.workspace_memberships(_store(), workspace_id, user_id)


def _sources(entry: dict) -> list[dict]:
    """How the person got in: the direct row and/or each team, with the role each one gives."""
    sources = []
    if entry["direct_role"]:
        sources.append({"kind": "direct", "role": entry["direct_role"]})
    sources.extend({"kind": "team", **team} for team in entry["teams"])
    return sources


def list_members(workspace_id: str) -> list[dict]:
    """Every member with the final `role`, the `direct_role` (None: through teams only) and
    `sources`."""
    entries = _memberships(workspace_id=workspace_id)
    users: dict[str, dict] = {}
    ids = sorted(uid for _wid, uid in entries)
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for row in _store()._fetch_all(
            sa.select(_u.user_id, _u.username, _u.email, _u.is_active, _u.is_admin, _u.last_login_at, _u.invited_at)
            .where(_u.user_id.in_(chunk))
        ):
            users[row["user_id"]] = row
    rows = [
        {**users[uid], "workspace_id": workspace_id, "role": entry["role"],
         "direct_role": entry["direct_role"], "sources": _sources(entry), "joined_at": entry["joined_at"]}
        for (_wid, uid), entry in entries.items() if uid in users
    ]
    rows.sort(key=lambda row: (_ROLE_ORDER.get(row["role"], 9), row["username"] or ""))
    return rows


def get_member(workspace_id: str, user_id: str) -> Optional[dict]:
    """The person's direct row (None for a non-member and for a member through teams only)."""
    return _store()._fetch_one(
        sa.select(tables.workspace_members).where(_m.workspace_id == workspace_id, _m.user_id == user_id))


def effective_member(workspace_id: str, user_id: str) -> Optional[dict]:
    """The person's membership by the one rule (`role`, `direct_role`, `teams`); None: not a member."""
    return _memberships(workspace_id, user_id).get((workspace_id, user_id))


def member_counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    for workspace_id, _uid in _memberships():
        counts[workspace_id] = counts.get(workspace_id, 0) + 1
    return counts


def delete_blockers() -> dict[str, dict[str, int]]:
    """Per workspace, what besides projects keeps it from being deleted, counted the way
    workspaces.service.delete_workspace counts it: `members` are the direct members other than
    the owner, `teams` the teams added to it. A workspace with neither has no entry."""
    counts: dict[str, dict[str, int]] = {}
    for (workspace_id, _uid), entry in _memberships().items():
        if entry["direct_role"] in ("admin", "member"):
            counts.setdefault(workspace_id, {"members": 0, "teams": 0})["members"] += 1
    from flowgate.account.identity.rbac import permission as _permission

    if not _permission._caps(_store())["workspace_teams"]:  # a schema before migration 217 has no teams
        return counts
    for row in _store()._fetch_all(
        sa.select(_wt.workspace_id, sa.func.count().label("cnt"))
        .select_from(tables.workspace_teams)
        .join(tables.teams, _t.team_id == _wt.team_id)
        .group_by(_wt.workspace_id)
    ):
        counts.setdefault(row["workspace_id"], {"members": 0, "teams": 0})["teams"] = int(row["cnt"])
    return counts


def owners() -> dict[str, dict]:
    rows = _store()._fetch_all(
        sa.select(_m.workspace_id, _m.user_id, _u.username, _u.email)
        .select_from(tables.workspace_members)
        .join(tables.users, _u.user_id == _m.user_id)
        .where(_m.role == "owner")
    )
    return {row["workspace_id"]: {**row, "email": public_email(row.get("email"))} for row in rows}


def _with_workspace(entries: dict) -> list[dict]:
    names = {w["workspace_id"]: w for w in list_all()}
    return [
        {"user_id": uid, "workspace_id": wid, "role": entry["role"], "direct_role": entry["direct_role"],
         "sources": _sources(entry), "name": names[wid]["name"], "status": names[wid]["status"],
         "is_default": names[wid].get("is_default")}
        for (wid, uid), entry in entries.items() if wid in names
    ]


def memberships_for_user(user_id: str) -> list[dict]:
    return sorted(_with_workspace(_memberships(user_id=user_id)), key=lambda row: row["name"])


def all_memberships() -> list[dict]:
    return sorted(_with_workspace(_memberships()), key=lambda row: (0 if row["is_default"] else 1, row["name"]))


def add_member(workspace_id: str, user_id: str, role: str, added_by: Optional[str]) -> None:
    now = now_iso()
    _store()._execute(sa.insert(tables.workspace_members).values(
        workspace_id=workspace_id, user_id=user_id, role=role, added_by=added_by, created_at=now, updated_at=now))


def set_member_role(workspace_id: str, user_id: str, role: str) -> None:
    _store()._execute(
        sa.update(tables.workspace_members)
        .where(_m.workspace_id == workspace_id, _m.user_id == user_id)
        .values(role=role, updated_at=now_iso())
    )


def remove_member(workspace_id: str, user_id: str) -> None:
    _store()._execute(
        sa.delete(tables.workspace_members).where(_m.workspace_id == workspace_id, _m.user_id == user_id))


# ── teams added to a workspace (migration 217) ───────────────────────────────

def list_workspace_teams(workspace_id: str) -> list[dict]:
    return _store()._fetch_all(
        sa.select(_t.team_id, _t.name, _t.is_active, _wt.role, _wt.created_at.label("added_at"))
        .select_from(tables.workspace_teams)
        .join(tables.teams, _t.team_id == _wt.team_id)
        .where(_wt.workspace_id == workspace_id)
        .order_by(_t.name, _t.team_id)
    )


def get_workspace_team(workspace_id: str, team_id: str) -> Optional[dict]:
    return _store()._fetch_one(
        sa.select(tables.workspace_teams).where(_wt.workspace_id == workspace_id, _wt.team_id == team_id))


def workspaces_of_team(team_id: str) -> list[dict]:
    return _store()._fetch_all(
        sa.select(_w.workspace_id, _w.name, _w.status, _w.is_default, _wt.role)
        .select_from(tables.workspace_teams)
        .join(tables.workspaces, _w.workspace_id == _wt.workspace_id)
        .where(_wt.team_id == team_id)
        .order_by(_w.is_default.desc(), _w.name)
    )


def set_workspace_team(workspace_id: str, team_id: str, role: str, added_by: Optional[str]) -> None:
    now = now_iso()
    if get_workspace_team(workspace_id, team_id):
        _store()._execute(
            sa.update(tables.workspace_teams)
            .where(_wt.workspace_id == workspace_id, _wt.team_id == team_id)
            .values(role=role, updated_at=now)
        )
    else:
        _store()._execute(sa.insert(tables.workspace_teams).values(
            workspace_id=workspace_id, team_id=team_id, role=role, added_by=added_by,
            created_at=now, updated_at=now))


def remove_workspace_team(workspace_id: str, team_id: str) -> None:
    _store()._execute(
        sa.delete(tables.workspace_teams).where(_wt.workspace_id == workspace_id, _wt.team_id == team_id))


# ── per-person project access exceptions ─────────────────────────────────────

def list_exceptions(workspace_id: str) -> list[dict]:
    return _store()._fetch_all(
        sa.select(_x.project_id, _x.user_id, _x.access).where(_x.workspace_id == workspace_id))


def get_exception(project_id: str, user_id: str) -> Optional[dict]:
    return _store()._fetch_one(
        sa.select(tables.workspace_project_access).where(_x.project_id == project_id, _x.user_id == user_id))


def set_exception(workspace_id: str, project_id: str, user_id: str, access: str,
                  updated_by: Optional[str]) -> None:
    now = now_iso()
    if get_exception(project_id, user_id):
        _store()._execute(
            sa.update(tables.workspace_project_access)
            .where(_x.project_id == project_id, _x.user_id == user_id)
            .values(access=access, workspace_id=workspace_id, updated_by=updated_by, updated_at=now)
        )
    else:
        _store()._execute(sa.insert(tables.workspace_project_access).values(
            project_id=project_id, user_id=user_id, workspace_id=workspace_id, access=access,
            updated_by=updated_by, updated_at=now))


def clear_exception(project_id: str, user_id: str) -> None:
    _store()._execute(
        sa.delete(tables.workspace_project_access).where(_x.project_id == project_id, _x.user_id == user_id))


def clear_member_exceptions(workspace_id: str, user_id: str) -> None:
    _store()._execute(
        sa.delete(tables.workspace_project_access)
        .where(_x.workspace_id == workspace_id, _x.user_id == user_id)
    )


def clear_project_exceptions(project_id: str) -> None:
    _store()._execute(sa.delete(tables.workspace_project_access).where(_x.project_id == project_id))


# ── AI allowlist ─────────────────────────────────────────────────────────────

def list_allowlist(workspace_id: str) -> list[dict]:
    return _store()._fetch_all(
        sa.select(tables.workspace_ai_allowlist)
        .where(_a.workspace_id == workspace_id)
        .order_by(_a.resource_type, _a.created_at, _a.resource_id)
    )


def get_allow_entry(workspace_id: str, resource_type: str, resource_id: str) -> Optional[dict]:
    return _store()._fetch_one(
        sa.select(tables.workspace_ai_allowlist).where(
            _a.workspace_id == workspace_id, _a.resource_type == resource_type, _a.resource_id == resource_id)
    )


def upsert_allow_entry(workspace_id: str, resource_type: str, resource_id: str, status: str,
                       source: str, actor: Optional[str]) -> None:
    now = now_iso()
    if get_allow_entry(workspace_id, resource_type, resource_id):
        _store()._execute(
            sa.update(tables.workspace_ai_allowlist)
            .where(_a.workspace_id == workspace_id, _a.resource_type == resource_type,
                   _a.resource_id == resource_id)
            .values(status=status, decided_by=actor, updated_at=now)
        )
    else:
        _store()._execute(sa.insert(tables.workspace_ai_allowlist).values(
            workspace_id=workspace_id, resource_type=resource_type, resource_id=resource_id, status=status,
            source=source, requested_by=actor, decided_by=actor, created_at=now, updated_at=now))
