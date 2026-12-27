"""Project role calculator and permission lookup.

The final permission of a person on a project:

* a disabled account holds nothing;
* a system administrator (``users.is_admin``) holds every registered permission;
* anyone else holds the ``project.*`` permissions of exactly one role on that project: the
  highest of their direct role (``user_project_roles``), their teams' roles
  (``team_project_roles`` through ``team_members``) and the workspace value (the member's
  per-project exception, else the default of their workspace role; nothing in a disabled
  workspace). A workspace member is someone added directly or through an active team added
  to the workspace (``workspace_memberships``). Order: role_admin > role_developer > role_reviewer > role_viewer.
  No role means not a member: nothing on that project. A ``__SYSTEM__`` row is never added to
  any project, and ``system.*`` belongs to system administrators only.

The four roles are fixed (deploy SQL 214 holds their permissions). ``role_manager`` and
``role_worker`` are read as ``role_admin`` and ``role_developer``. Any other role id is not a
project role and gives nothing.

Until the one-time grant migration (rbac/migration_0090.py) has recorded ``completed``, the
stored rows are still in the old shape, so nobody but a system administrator is allowed
anything (design 7.1). A fresh install is recorded as completed by the deploy SQL.

Cache: one entry per person holding their role per project, keyed by the person's
``users.authz_version``, the install's ``rbac_state.global_version`` and the store. Both
versions are read from the database on every judgment, so a change committed by another
process applies from the next judgment. There is no TTL. Every change that alters what a
person may do raises their version in the same transaction (``bump_user_versions``); a change
of the role -> permission mapping raises the global version (``bump_global_version``).
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import connection as _connection, tables

_u = tables.users.c
_p = tables.projects.c
_perms = tables.permissions.c
_rp = tables.role_permissions.c
_upr = tables.user_project_roles.c
_rs = tables.rbac_state.c
_rm = tables.rbac_migrations.c
_w = tables.workspaces.c
_wpa = tables.workspace_project_access.c
_t = tables.teams.c
_tm = tables.team_members.c
_tpr = tables.team_project_roles.c

SYSTEM_PROJECT = "__SYSTEM__"
MIGRATION_ID = "rbac_0090"

ROLE_ADMIN = "role_admin"
ROLE_DEVELOPER = "role_developer"
ROLE_REVIEWER = "role_reviewer"
ROLE_VIEWER = "role_viewer"
FIXED_ROLES = (ROLE_ADMIN, ROLE_DEVELOPER, ROLE_REVIEWER, ROLE_VIEWER)
ROLE_RANK = {ROLE_ADMIN: 4, ROLE_DEVELOPER: 3, ROLE_REVIEWER: 2, ROLE_VIEWER: 1}
# Old role ids that are read as a fixed role.
ROLE_ALIASES = {"role_manager": ROLE_ADMIN, "role_worker": ROLE_DEVELOPER}
# Workspace access value <-> project role. The viewer role has no access value.
ACCESS_TO_ROLE = {"admin": ROLE_ADMIN, "dev": ROLE_DEVELOPER, "review": ROLE_REVIEWER}
ROLE_TO_ACCESS = {ROLE_ADMIN: "admin", ROLE_DEVELOPER: "dev", ROLE_REVIEWER: "review"}

SOURCE_DIRECT = "direct"
SOURCE_TEAM = "team"
SOURCE_WORKSPACE = "workspace"

# No TTL: an entry is valid exactly as long as the versions it was computed under.
CACHE_TTL = None
CACHE_SIZE = 4096

_lock = threading.Lock()
# user_id -> ((store_key, user_version, global_version), {project_id: {source: role}})
_cache: "OrderedDict[str, tuple[tuple, dict]]" = OrderedDict()
# (store_key, global_version) -> {role_id: frozenset(project permissions)}
_role_permission_cache: dict[tuple, dict] = {}
# (store_key, global_version) -> frozenset(every registered permission id)
_registered_cache: dict[tuple, frozenset] = {}
# store_key -> {"teams": bool, "workspaces": bool, "versions": bool, "migrations": bool}
_capabilities: dict[int, dict] = {}
# store keys whose migration record says completed (terminal, so it is remembered)
_migration_completed: set[int] = set()


def get_store():
    """The store, looked up at call time (a test may swap it after import)."""
    return _connection.get_store()


def _store_key(store) -> int:
    try:
        db = store._db
    except AttributeError:
        db = None
    return id(db or store)


def fixed_role(role_id: Optional[str]) -> Optional[str]:
    """The fixed role a stored role id reads as, or None for anything else."""
    if role_id in ROLE_RANK:
        return role_id
    return ROLE_ALIASES.get(role_id or "")


def higher_role(a: Optional[str], b: Optional[str]) -> Optional[str]:
    if a is None:
        return b
    if b is None:
        return a
    return a if ROLE_RANK[a] >= ROLE_RANK[b] else b


# ── schema capabilities (a hand-built test schema may predate deploy SQL 214) ──

def _table_exists(store, name: str) -> bool:
    try:
        probe = store.table_exists
    except AttributeError:
        probe = None
    if callable(probe):
        return bool(probe(name))
    # a minimal store double (tests) without the helper: they are all SQLite
    try:
        return store._fetch_one(
            "SELECT 1 AS ok FROM sqlite_master WHERE type = 'table' AND name = ?", [name]
        ) is not None
    except Exception:  # noqa: BLE001 -- unknown store: treat the optional table as absent
        return False


def _caps(store) -> dict:
    key = _store_key(store)
    caps = _capabilities.get(key)
    if caps is None:
        caps = {
            "teams": _table_exists(store, "team_project_roles"),
            "team_status": _table_exists(store, "rbac_change_audit"),
            "workspaces": _table_exists(store, "workspace_members"),
            "workspace_teams": _table_exists(store, "workspace_teams"),
            "versions": _table_exists(store, "rbac_state"),
            "migrations": _table_exists(store, "rbac_migrations"),
        }
        _capabilities[key] = caps
    return caps


# ── migration gate (design 7.1) ───────────────────────────────────────────────

def migration_status(store=None) -> Optional[str]:
    """The stored status of the grant migration ('running' / 'completed' / 'failed'), or None."""
    store = store or get_store()
    if not _caps(store)["migrations"]:
        return "completed"
    row = store._fetch_one(sa.select(_rm.status).where(_rm.migration_id == MIGRATION_ID))
    return (row or {}).get("status")


def migration_ready(store=None) -> bool:
    """True once the grant migration has completed. Before that only administrators pass."""
    store = store or get_store()
    key = _store_key(store)
    if key in _migration_completed:
        return True
    ready = migration_status(store) == "completed"
    if ready:
        _migration_completed.add(key)
    return ready


def reset_migration_gate() -> None:
    _migration_completed.clear()


# ── versions ──────────────────────────────────────────────────────────────────

def _user_state(store, user_id: str) -> Optional[dict]:
    """is_admin, is_active and both versions of one person, in one query."""
    if _caps(store)["versions"]:
        row = store._fetch_one(
            sa.select(_u.is_admin, _u.is_active, _u.authz_version, _rs.global_version).select_from(tables.users)
            .outerjoin(tables.rbac_state, _rs.state_key == "global").where(_u.user_id == user_id))
    else:
        row = store._fetch_one(sa.select(_u.is_admin, _u.is_active).where(_u.user_id == user_id))
    if row is None:
        return None
    return {
        "is_admin": bool(row.get("is_admin")),
        "is_active": bool(row.get("is_active")),
        "user_version": int(row.get("authz_version") or 0),
        "global_version": int(row.get("global_version") or 0),
    }


def _chunks(values: list, size: int = 500):
    for start in range(0, len(values), size):
        yield values[start:start + size]


def bump_user_versions(user_ids: Iterable[Optional[str]], store=None) -> None:
    """Raise the permission version of these people.

    Runs on the caller's open transaction when there is one, so the change and the version
    commit (or roll back) together. The local cache entries are dropped as well; other
    processes see the new version on their next judgment.
    """
    ids = sorted({uid for uid in user_ids if uid})
    if not ids:
        return
    store = store or get_store()
    with _lock:
        for uid in ids:
            _cache.pop(uid, None)
    if not _caps(store)["versions"]:
        return
    for chunk in _chunks(ids):
        store._execute(sa.update(tables.users).where(_u.user_id.in_(chunk))
                       .values(authz_version=_u.authz_version + 1))


def bump_global_version(store=None) -> None:
    """Raise the install-wide version: every cached role and mapping is recomputed."""
    store = store or get_store()
    with _lock:
        _cache.clear()
        _role_permission_cache.clear()
        _registered_cache.clear()
    if not _caps(store)["versions"]:
        return
    store._execute(sa.update(tables.rbac_state).where(_rs.state_key == "global")
                   .values(global_version=_rs.global_version + 1, updated_at=_connection.now_iso()))


# ── role calculator (design 2.2-C) ───────────────────────────────────────────

def _offer(grants: dict, project_id: Optional[str], role_id: Optional[str], source: str) -> None:
    role = fixed_role(role_id)
    if not role or not project_id or project_id == SYSTEM_PROJECT:
        return
    per_project = grants.setdefault(project_id, {})
    per_project[source] = higher_role(per_project.get(source), role)


WORKSPACE_ROLE_RANK = {"owner": 3, "admin": 2, "member": 1}


def workspace_memberships(store=None, workspace_id: Optional[str] = None,
                          user_id: Optional[str] = None) -> dict[tuple[str, str], dict]:
    """The one workspace membership rule, keyed by ``(workspace_id, user_id)``.

    A person is a member when they were added directly (``workspace_members``) or belong to an
    active team that was added to the workspace (``workspace_teams``). ``role`` is the highest
    of those; a team only carries admin/member, so owner comes from a direct row alone.
    ``direct_role`` is None for someone who is a member through teams only, and ``teams`` lists
    every active team that brings them in.
    """
    store = store or get_store()
    caps = _caps(store)
    if not caps["workspaces"]:
        return {}

    def where(workspace_column: str, user_column: str) -> tuple[str, list]:
        parts, params = [], []
        if workspace_id is not None:
            parts.append(f"{workspace_column} = ?")
            params.append(workspace_id)
        if user_id is not None:
            parts.append(f"{user_column} = ?")
            params.append(user_id)
        return "".join(f" AND {part}" for part in parts), params

    result: dict[tuple[str, str], dict] = {}
    cond, params = where("m.workspace_id", "m.user_id")
    for row in store._fetch_all(
        "SELECT m.workspace_id, m.user_id, m.role, m.created_at FROM workspace_members m WHERE 1 = 1" + cond,
        params,
    ):
        result[(row["workspace_id"], row["user_id"])] = {
            "workspace_id": row["workspace_id"], "user_id": row["user_id"], "role": row["role"],
            "direct_role": row["role"], "teams": [], "joined_at": row.get("created_at"),
        }
    if caps["workspace_teams"]:
        cond, params = where("wt.workspace_id", "tm.user_id")
        for row in store._fetch_all(
            "SELECT wt.workspace_id, tm.user_id, wt.role, tm.created_at, t.team_id, t.name"
            " FROM workspace_teams wt JOIN teams t ON t.team_id = wt.team_id"
            " JOIN team_members tm ON tm.team_id = wt.team_id WHERE t.is_active = 1" + cond
            + " ORDER BY t.name, t.team_id",
            params,
        ):
            entry = result.setdefault((row["workspace_id"], row["user_id"]), {
                "workspace_id": row["workspace_id"], "user_id": row["user_id"], "role": None,
                "direct_role": None, "teams": [], "joined_at": row.get("created_at"),
            })
            entry["teams"].append({"team_id": row["team_id"], "name": row["name"], "role": row["role"]})
            if WORKSPACE_ROLE_RANK.get(row["role"], 0) > WORKSPACE_ROLE_RANK.get(entry["role"], 0):
                entry["role"] = row["role"]
    return result


def workspace_member_role(workspace_id: Optional[str], user_id: Optional[str], store=None) -> Optional[str]:
    """The person's final role in the workspace (direct or through a team), None for a non-member."""
    if not workspace_id or not user_id:
        return None
    entry = workspace_memberships(store, workspace_id, user_id).get((workspace_id, user_id))
    return entry["role"] if entry else None


def _workspace_grants(store, user_id: str, grants: dict) -> None:
    mine = {wid: entry["role"] for (wid, _uid), entry in workspace_memberships(store, user_id=user_id).items()}
    if not mine:
        return
    memberships = [
        {**row, "role": mine[row["workspace_id"]]}
        for row in store._fetch_all(
            sa.select(_w.workspace_id, _w.status, _w.is_default, _w.default_access_owner, _w.default_access_admin,
                      _w.default_access_member).where(_w.workspace_id.in_(sorted(mine))))
    ]
    active = {m["workspace_id"]: m for m in memberships if (m.get("status") or "active") == "active"}
    if not active:
        return
    default_member = next((wid for wid, m in active.items() if m.get("is_default")), None)
    in_active = _p.workspace_id.in_(sorted(active))
    projects = store._fetch_all(
        sa.select(_p.project_id, _p.workspace_id)
        .where(_p.project_id != SYSTEM_PROJECT,
               sa.or_(in_active, _p.workspace_id.is_(None)) if default_member else in_active))
    exceptions = {
        row["project_id"]: row["access"]
        for row in store._fetch_all(sa.select(_wpa.project_id, _wpa.access).where(_wpa.user_id == user_id))
    }
    for project in projects:
        workspace_id = project.get("workspace_id") or default_member
        member = active.get(workspace_id)
        if not member:
            continue
        value = exceptions.get(project["project_id"]) or member.get(f"default_access_{member['role']}") or "none"
        _offer(grants, project["project_id"], ACCESS_TO_ROLE.get(value), SOURCE_WORKSPACE)


def compute_grants(user_id: str, store=None) -> dict[str, dict[str, str]]:
    """``{project_id: {source: role}}`` from the three sources, without the cache."""
    store = store or get_store()
    grants: dict[str, dict[str, str]] = {}
    for row in store._fetch_all(
        sa.select(_upr.project_id, _upr.role_id).where(_upr.user_id == user_id, _upr.project_id != SYSTEM_PROJECT)
    ):
        _offer(grants, row["project_id"], row["role_id"], SOURCE_DIRECT)
    caps = _caps(store)
    if caps["teams"]:
        team_roles = (sa.select(_tpr.project_id, _tpr.role_id).select_from(tables.team_project_roles)
                      .join(tables.team_members, _tm.team_id == _tpr.team_id)
                      .join(tables.teams, _t.team_id == _tpr.team_id).where(_tm.user_id == user_id))
        if caps["team_status"]:
            team_roles = team_roles.where(_t.is_active == 1)
        for row in store._fetch_all(team_roles):
            _offer(grants, row["project_id"], row["role_id"], SOURCE_TEAM)
    if caps["workspaces"]:
        _workspace_grants(store, user_id, grants)
    return grants


def _grants(store, user_id: str, state: dict) -> dict[str, dict[str, str]]:
    stamp = (_store_key(store), state["user_version"], state["global_version"])
    with _lock:
        entry = _cache.get(user_id)
        if entry is not None and entry[0] == stamp:
            _cache.move_to_end(user_id)
            return entry[1]
    grants = compute_grants(user_id, store)
    with _lock:
        _cache[user_id] = (stamp, grants)
        _cache.move_to_end(user_id)
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return grants


def _best(per_project: Optional[dict]) -> Optional[str]:
    best = None
    for role in (per_project or {}).values():
        best = higher_role(best, role)
    return best


def _role_permissions(store, global_version: int) -> dict[str, frozenset]:
    key = (_store_key(store), global_version)
    cached = _role_permission_cache.get(key)
    if cached is not None:
        return cached
    mapping: dict[str, set] = {role: set() for role in FIXED_ROLES}
    for row in store._fetch_all(
        sa.select(_rp.role_id, _rp.permission_id).where(_rp.role_id.in_(list(FIXED_ROLES)))
    ):
        if str(row["permission_id"]).startswith("project."):
            mapping[row["role_id"]].add(row["permission_id"])
    frozen = {role: frozenset(perms) for role, perms in mapping.items()}
    with _lock:
        _role_permission_cache[key] = frozen
    return frozen


def role_permissions(role_id: str, store=None) -> frozenset:
    """The project permissions of one fixed role (aliases resolved)."""
    store = store or get_store()
    role = fixed_role(role_id)
    if not role:
        return frozenset()
    state_version = 0
    if _caps(store)["versions"]:
        row = store._fetch_one(sa.select(_rs.global_version).where(_rs.state_key == "global"))
        state_version = int((row or {}).get("global_version") or 0)
    return _role_permissions(store, state_version).get(role, frozenset())


def _registered(store, global_version: int) -> frozenset:
    key = (_store_key(store), global_version)
    cached = _registered_cache.get(key)
    if cached is not None:
        return cached
    ids = frozenset(row["permission_id"] for row in store._fetch_all(sa.select(_perms.permission_id)))
    with _lock:
        _registered_cache[key] = ids
    return ids


# ── public lookups ────────────────────────────────────────────────────────────

def project_roles(user_id: Optional[str]) -> dict[str, str]:
    """``{project_id: role}`` of a non-administrator (empty when disabled or gated)."""
    if not user_id:
        return {}
    store = get_store()
    state = _user_state(store, user_id)
    if not state or not state["is_active"] or not migration_ready(store):
        return {}
    return {pid: role for pid, per in _grants(store, user_id, state).items() if (role := _best(per))}


def effective_role(user_id: Optional[str], project_id: Optional[str]) -> Optional[str]:
    """The one role a person holds on a project (None: not a member). Administrators are not
    given a role here: ``is_admin`` is judged before any role."""
    if not project_id or project_id == SYSTEM_PROJECT:
        return None
    return project_roles(user_id).get(project_id)


def role_detail(user_id: Optional[str], project_id: Optional[str]) -> dict:
    """The role and the sources that gave it, e.g. for capabilities (card 4).

    ``{"role": "role_developer", "sources": ["team"], "grants": {"direct": "role_reviewer",
    "team": "role_developer"}}``. ``role`` is None for a non-member.
    """
    empty = {"role": None, "sources": [], "grants": {}}
    if not user_id or not project_id or project_id == SYSTEM_PROJECT:
        return empty
    store = get_store()
    state = _user_state(store, user_id)
    if not state or not state["is_active"] or not migration_ready(store):
        return empty
    per = _grants(store, user_id, state).get(project_id) or {}
    role = _best(per)
    if role is None:
        return empty
    return {
        "role": role,
        "sources": sorted(source for source, value in per.items() if value == role),
        "grants": dict(per),
    }


def get_user_permissions(user_id: Optional[str], project_id: Optional[str]) -> set[str]:
    """Every permission the person holds on the project (see the module docstring)."""
    if not user_id:
        return set()
    store = get_store()
    state = _user_state(store, user_id)
    if not state or not state["is_active"]:
        return set()
    if state["is_admin"]:
        return set(_registered(store, state["global_version"]))
    if not project_id or project_id == SYSTEM_PROJECT or not migration_ready(store):
        return set()
    role = _best(_grants(store, user_id, state).get(project_id))
    if role is None:
        return set()
    return set(_role_permissions(store, state["global_version"]).get(role, frozenset()))


def has_permission(user_id: Optional[str], project_id: Optional[str], permission_id: str) -> bool:
    """Whether the person holds one permission on the project."""
    return permission_id in get_user_permissions(user_id, project_id)


def permitted_projects(user_id: Optional[str], permission_id: Optional[str] = None) -> set[str]:
    """Projects on which a non-administrator holds ``permission_id`` (any role when None)."""
    roles = project_roles(user_id)
    if not roles:
        return set()
    if permission_id is None:
        return set(roles)
    store = get_store()
    state = _user_state(store, user_id) or {"global_version": 0}
    mapping = _role_permissions(store, state["global_version"])
    return {pid for pid, role in roles.items() if permission_id in mapping.get(role, frozenset())}


def invalidate_cache(user_id: str, project_id: Optional[str] = None) -> None:
    """Drop this process's entry for one person (the version decides validity anyway)."""
    with _lock:
        _cache.pop(user_id, None)


def invalidate_all() -> None:
    """A role -> permission mapping changed: raise the global version for every process.

    Without a database behind the store (TESTING without a store) only this process forgets."""
    store = get_store()
    try:
        no_database = store._db is None
    except AttributeError:
        no_database = False
    if no_database:
        clear_all_cache()
        return
    bump_global_version(store)


def clear_all_cache() -> None:
    """Forget everything this process remembered (tests, restart)."""
    with _lock:
        _cache.clear()
        _role_permission_cache.clear()
        _registered_cache.clear()
        _capabilities.clear()
    reset_migration_gate()
