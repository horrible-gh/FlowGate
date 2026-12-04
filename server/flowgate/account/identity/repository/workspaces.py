"""Workspace CRUD (migration 136).

Every function reads the store through the `connection` module attribute, so a test that swaps
`connection.get_store` reaches these queries as well.
"""
from __future__ import annotations

from typing import Any, Optional

from flowgate.infra.db import connection as _connection
from flowgate.infra.db.connection import now_iso
from flowgate.account.identity.repository.users import public_email

DEFAULT_WORKSPACE_ID = "ws_default"
SYSTEM_PROJECT = "__SYSTEM__"


def _store():
    return _connection.get_store()


# ── workspaces ───────────────────────────────────────────────────────────────

def get(workspace_id: str) -> Optional[dict]:
    return _store()._fetch_one("SELECT * FROM workspaces WHERE workspace_id = ?", [workspace_id])


def get_by_name_key(name_key: str) -> Optional[dict]:
    return _store()._fetch_one("SELECT * FROM workspaces WHERE name_key = ?", [name_key])


def get_default() -> Optional[dict]:
    return _store()._fetch_one(
        "SELECT * FROM workspaces WHERE is_default = 1 ORDER BY created_at, workspace_id LIMIT 1"
    )


def list_all() -> list[dict]:
    return _store()._fetch_all("SELECT * FROM workspaces ORDER BY is_default DESC, created_at, workspace_id")


def create(data: dict[str, Any]) -> dict:
    now = now_iso()
    _store()._execute(
        "INSERT INTO workspaces (workspace_id, name, name_key, status, is_default, ai_policy_mode, "
        "project_create_policy, default_access_owner, default_access_admin, default_access_member, "
        "created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            data["workspace_id"], data["name"], data["name_key"], data.get("status", "active"),
            int(data.get("is_default", 0)), data.get("ai_policy_mode", "off"),
            data.get("project_create_policy", "owner_admin"),
            data.get("default_access_owner", "admin"), data.get("default_access_admin", "dev"),
            data.get("default_access_member", "none"), data.get("created_by"), now, now,
        ],
    )
    return get(data["workspace_id"])  # type: ignore[return-value]


def update(workspace_id: str, updates: dict[str, Any]) -> Optional[dict]:
    updates = {k: v for k, v in updates.items() if k not in ("workspace_id", "created_at", "created_by")}
    if updates:
        updates["updated_at"] = now_iso()
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        _store()._execute(
            f"UPDATE workspaces SET {set_clause} WHERE workspace_id = ?",
            [*updates.values(), workspace_id],
        )
    return get(workspace_id)


def delete(workspace_id: str) -> None:
    _store()._execute("DELETE FROM workspaces WHERE workspace_id = ?", [workspace_id])


# ── projects ─────────────────────────────────────────────────────────────────

def list_projects(workspace_id: str, include_unassigned: bool = False) -> list[dict]:
    """Projects in a workspace. The default workspace also owns rows whose workspace_id is NULL
    (a project inserted by a path that predates migration 136)."""
    sql = (
        "SELECT project_id, project_name, is_active, color, workspace_id FROM projects "
        "WHERE project_id <> ? AND (workspace_id = ?"
        + (" OR workspace_id IS NULL" if include_unassigned else "")
        + ") ORDER BY project_name, project_id"
    )
    return _store()._fetch_all(sql, [SYSTEM_PROJECT, workspace_id])


def project_counts() -> dict[Optional[str], int]:
    rows = _store()._fetch_all(
        "SELECT workspace_id, COUNT(*) AS cnt FROM projects WHERE project_id <> ? GROUP BY workspace_id",
        [SYSTEM_PROJECT],
    )
    return {row["workspace_id"]: int(row["cnt"]) for row in rows}


def set_project_workspace(project_id: str, workspace_id: str) -> None:
    from flowgate.infra.db import meta_cache

    _store()._execute(
        "UPDATE projects SET workspace_id = ?, updated_at = ? WHERE project_id = ?",
        [workspace_id, now_iso(), project_id],
    )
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
        marks = ", ".join("?" for _ in chunk)
        for row in _store()._fetch_all(
            "SELECT user_id, username, email, is_active, is_admin, last_login_at, invited_at "
            f"FROM users WHERE user_id IN ({marks})", chunk,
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
        "SELECT * FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
        [workspace_id, user_id],
    )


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
        "SELECT wt.workspace_id, COUNT(*) AS cnt FROM workspace_teams wt "
        "JOIN teams t ON t.team_id = wt.team_id GROUP BY wt.workspace_id"
    ):
        counts.setdefault(row["workspace_id"], {"members": 0, "teams": 0})["teams"] = int(row["cnt"])
    return counts


def owners() -> dict[str, dict]:
    rows = _store()._fetch_all(
        "SELECT m.workspace_id, m.user_id, u.username, u.email FROM workspace_members m "
        "JOIN users u ON u.user_id = m.user_id WHERE m.role = 'owner'"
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
    _store()._execute(
        "INSERT INTO workspace_members (workspace_id, user_id, role, added_by, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [workspace_id, user_id, role, added_by, now, now],
    )


def set_member_role(workspace_id: str, user_id: str, role: str) -> None:
    _store()._execute(
        "UPDATE workspace_members SET role = ?, updated_at = ? WHERE workspace_id = ? AND user_id = ?",
        [role, now_iso(), workspace_id, user_id],
    )


def remove_member(workspace_id: str, user_id: str) -> None:
    _store()._execute(
        "DELETE FROM workspace_members WHERE workspace_id = ? AND user_id = ?", [workspace_id, user_id]
    )


# ── teams added to a workspace (migration 217) ───────────────────────────────

def list_workspace_teams(workspace_id: str) -> list[dict]:
    return _store()._fetch_all(
        "SELECT t.team_id, t.name, t.is_active, wt.role, wt.created_at AS added_at "
        "FROM workspace_teams wt JOIN teams t ON t.team_id = wt.team_id "
        "WHERE wt.workspace_id = ? ORDER BY t.name, t.team_id",
        [workspace_id],
    )


def get_workspace_team(workspace_id: str, team_id: str) -> Optional[dict]:
    return _store()._fetch_one(
        "SELECT * FROM workspace_teams WHERE workspace_id = ? AND team_id = ?", [workspace_id, team_id]
    )


def workspaces_of_team(team_id: str) -> list[dict]:
    return _store()._fetch_all(
        "SELECT w.workspace_id, w.name, w.status, w.is_default, wt.role FROM workspace_teams wt "
        "JOIN workspaces w ON w.workspace_id = wt.workspace_id WHERE wt.team_id = ? "
        "ORDER BY w.is_default DESC, w.name",
        [team_id],
    )


def set_workspace_team(workspace_id: str, team_id: str, role: str, added_by: Optional[str]) -> None:
    now = now_iso()
    if get_workspace_team(workspace_id, team_id):
        _store()._execute(
            "UPDATE workspace_teams SET role = ?, updated_at = ? WHERE workspace_id = ? AND team_id = ?",
            [role, now, workspace_id, team_id],
        )
    else:
        _store()._execute(
            "INSERT INTO workspace_teams (workspace_id, team_id, role, added_by, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [workspace_id, team_id, role, added_by, now, now],
        )


def remove_workspace_team(workspace_id: str, team_id: str) -> None:
    _store()._execute(
        "DELETE FROM workspace_teams WHERE workspace_id = ? AND team_id = ?", [workspace_id, team_id]
    )


# ── per-person project access exceptions ─────────────────────────────────────

def list_exceptions(workspace_id: str) -> list[dict]:
    return _store()._fetch_all(
        "SELECT project_id, user_id, access FROM workspace_project_access WHERE workspace_id = ?",
        [workspace_id],
    )


def get_exception(project_id: str, user_id: str) -> Optional[dict]:
    return _store()._fetch_one(
        "SELECT * FROM workspace_project_access WHERE project_id = ? AND user_id = ?",
        [project_id, user_id],
    )


def set_exception(workspace_id: str, project_id: str, user_id: str, access: str,
                  updated_by: Optional[str]) -> None:
    now = now_iso()
    if get_exception(project_id, user_id):
        _store()._execute(
            "UPDATE workspace_project_access SET access = ?, workspace_id = ?, updated_by = ?, updated_at = ? "
            "WHERE project_id = ? AND user_id = ?",
            [access, workspace_id, updated_by, now, project_id, user_id],
        )
    else:
        _store()._execute(
            "INSERT INTO workspace_project_access (project_id, user_id, workspace_id, access, updated_by, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [project_id, user_id, workspace_id, access, updated_by, now],
        )


def clear_exception(project_id: str, user_id: str) -> None:
    _store()._execute(
        "DELETE FROM workspace_project_access WHERE project_id = ? AND user_id = ?", [project_id, user_id]
    )


def clear_member_exceptions(workspace_id: str, user_id: str) -> None:
    _store()._execute(
        "DELETE FROM workspace_project_access WHERE workspace_id = ? AND user_id = ?", [workspace_id, user_id]
    )


def clear_project_exceptions(project_id: str) -> None:
    _store()._execute("DELETE FROM workspace_project_access WHERE project_id = ?", [project_id])


# ── AI allowlist ─────────────────────────────────────────────────────────────

def list_allowlist(workspace_id: str) -> list[dict]:
    return _store()._fetch_all(
        "SELECT * FROM workspace_ai_allowlist WHERE workspace_id = ? ORDER BY resource_type, created_at, resource_id",
        [workspace_id],
    )


def get_allow_entry(workspace_id: str, resource_type: str, resource_id: str) -> Optional[dict]:
    return _store()._fetch_one(
        "SELECT * FROM workspace_ai_allowlist WHERE workspace_id = ? AND resource_type = ? AND resource_id = ?",
        [workspace_id, resource_type, resource_id],
    )


def upsert_allow_entry(workspace_id: str, resource_type: str, resource_id: str, status: str,
                       source: str, actor: Optional[str]) -> None:
    now = now_iso()
    if get_allow_entry(workspace_id, resource_type, resource_id):
        _store()._execute(
            "UPDATE workspace_ai_allowlist SET status = ?, decided_by = ?, updated_at = ? "
            "WHERE workspace_id = ? AND resource_type = ? AND resource_id = ?",
            [status, actor, now, workspace_id, resource_type, resource_id],
        )
    else:
        _store()._execute(
            "INSERT INTO workspace_ai_allowlist (workspace_id, resource_type, resource_id, status, source, "
            "requested_by, decided_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [workspace_id, resource_type, resource_id, status, source, actor, actor, now, now],
        )
