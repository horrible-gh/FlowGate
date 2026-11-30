"""Migration 217 (SQLite): teams leave their workspace and workspaces add teams.

The migration checks use the standard library only, so this file also runs as a plain script
(`python tests/modules/flow_gate/test_workspace_teams_migration_217.py`) where pytest is absent.
"""
from __future__ import annotations

import random
import re
import sqlite3
import sys
from pathlib import Path

_SERVER_DIR = Path(__file__).resolve().parents[3]
_SCHEMA_DIR = _SERVER_DIR / "sql" / "migrations" / "sqlite"
_TARGET = "217_workspace_teams.sql"
NOW = "2026-11-30T00:00:00+09:00"


def _number(path: Path) -> int:
    match = re.match(r"(\d+)", path.name)
    return int(match.group(1)) if match else -1


_BASE: list = []


def _before_217() -> sqlite3.Connection:
    """A fresh copy of a database carrying every deploy file below 217."""
    if not _BASE:
        _BASE.append(_replay_below_217())
    conn = sqlite3.connect(":memory:")
    _BASE[0].backup(conn)
    conn.row_factory = sqlite3.Row
    return conn


def _replay_below_217() -> sqlite3.Connection:
    """Older files may not replay on a bare connection; the ones this test depends on are
    asserted below."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    errors = {}
    for sql_file in sorted(_SCHEMA_DIR.glob("*.sql")):
        if _number(sql_file) >= 217:
            continue
        try:
            conn.executescript(sql_file.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            errors[sql_file.name] = str(exc)
    conn.commit()
    assert not {name: err for name, err in errors.items() if _number(Path(name)) >= 214}, errors
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(teams)")}
    assert {"workspace_id", "is_active"} <= columns, columns
    return conn


def _seed_base(conn: sqlite3.Connection) -> None:
    run = conn.execute
    for user_id in ("u1", "u2"):
        run("INSERT INTO users (user_id, username, email, password, is_admin, is_active, created_at, updated_at)"
            " VALUES (?,?,?,?,0,1,?,?)", [user_id, f"n_{user_id}", f"{user_id}@example.test", "x", NOW, NOW])
    for workspace_id, name in (("ws_a", "Alpha"), ("ws_b", "Beta")):
        run("INSERT INTO workspaces (workspace_id, name, name_key, status, is_default, ai_policy_mode,"
            " project_create_policy, default_access_owner, default_access_admin, default_access_member,"
            " created_by, created_at, updated_at) VALUES (?,?,?,'active',0,'off','owner_admin','admin','dev','none',NULL,?,?)",
            [workspace_id, name, name.lower(), NOW, NOW])
    run("INSERT INTO projects (project_id, project_name, is_active, created_at, updated_at) VALUES ('p1','P1',1,?,?)",
        [NOW, NOW])
    run("UPDATE projects SET workspace_id = 'ws_a' WHERE project_id = 'p1'")
    conn.commit()


_TEAMS = [
    ("t_a_core", "ws_a", "Core", 1),        # same name in two workspaces
    ("t_b_core", "ws_b", "Core", 1),
    ("t_a_clash", "ws_a", "Core (Beta)", 1),  # already holds the name t_b_core would get
    ("t_a_solo", "ws_a", "Solo", 0),        # unique name, turned off
    # already hold the names the id fallback would produce, one after the other
    ("t_a_trap", "ws_a", "Core (Beta) #t_b_core", 1),
    ("t_b_trap", "ws_b", "Core (Beta) #t_b_core #t_a_trap", 1),
]


def _seed_teams(conn: sqlite3.Connection, teams) -> None:
    for team_id, workspace_id, name, active in teams:
        conn.execute(
            "INSERT INTO teams (team_id, workspace_id, name, created_by, created_at, updated_at, is_active)"
            " VALUES (?,?,?,'u1',?,?,?)", [team_id, workspace_id, name, NOW, NOW, active])
    conn.commit()


def _apply_217(conn: sqlite3.Connection) -> None:
    conn.executescript((_SCHEMA_DIR / _TARGET).read_text(encoding="utf-8"))
    conn.commit()


def _seed(conn: sqlite3.Connection) -> None:
    _seed_base(conn)
    _seed_teams(conn, _TEAMS)
    run = conn.execute
    run("INSERT INTO team_members (team_id, user_id, added_by, created_at) VALUES ('t_a_core','u1',NULL,?)", [NOW])
    run("INSERT INTO team_members (team_id, user_id, added_by, created_at) VALUES ('t_b_core','u2',NULL,?)", [NOW])
    run("INSERT INTO team_project_roles (team_id, project_id, role_id, granted_by, granted_at)"
        " VALUES ('t_a_core','p1','role_developer',NULL,?)", [NOW])
    conn.commit()


def _migrated() -> sqlite3.Connection:
    conn = _before_217()
    _seed(conn)
    _apply_217(conn)
    return conn


def test_existing_teams_stay_added_to_their_workspace():
    conn = _migrated()
    links = {(row["team_id"], row["workspace_id"], row["role"])
             for row in conn.execute("SELECT team_id, workspace_id, role FROM workspace_teams")}
    assert links == {(team_id, workspace_id, "member") for team_id, workspace_id, _name, _active in _TEAMS}
    assert "workspace_id" not in {row["name"] for row in conn.execute("PRAGMA table_info(teams)")}
    members = {(row["team_id"], row["user_id"]) for row in conn.execute("SELECT team_id, user_id FROM team_members")}
    assert members == {("t_a_core", "u1"), ("t_b_core", "u2")}
    grants = [tuple(row) for row in conn.execute("SELECT team_id, project_id, role_id FROM team_project_roles")]
    assert grants == [("t_a_core", "p1", "role_developer")]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_team_names_become_unique_across_the_install():
    conn = _migrated()
    names = {row["team_id"]: row["name"] for row in conn.execute("SELECT team_id, name FROM teams")}
    assert names["t_a_core"] == "Core (Alpha)"
    assert names["t_a_solo"] == "Solo"
    # 'Core (Beta)' was taken, so both holders of that name carry their id
    assert names["t_b_core"] == "Core (Beta) #t_b_core"
    assert names["t_a_clash"] == "Core (Beta) #t_a_clash"
    # a name that already ends with another team's id is moved out of the way as well, so the
    # appended ids cannot land on it
    assert names["t_a_trap"] == "Core (Beta) #t_b_core #t_a_trap"
    assert names["t_b_trap"] == "Core (Beta) #t_b_core #t_a_trap #t_b_trap"
    assert len(set(names.values())) == len(names) == len(_TEAMS)
    active = {row["team_id"]: row["is_active"] for row in conn.execute("SELECT team_id, is_active FROM teams")}
    assert active == {team_id: flag for team_id, _workspace_id, _name, flag in _TEAMS}
    try:
        conn.execute("INSERT INTO teams (team_id, name, created_at, updated_at) VALUES ('t_new','Solo',?,?)", [NOW, NOW])
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("a second team named 'Solo' was accepted")


def test_names_without_a_clash_are_left_alone():
    conn = _before_217()
    _seed_base(conn)
    teams = [("t1", "ws_a", "Core", 1), ("t2", "ws_b", "Core", 1),      # only ' (workspace)' needed
             ("t3", "ws_a", "Ops #t1", 1), ("t4", "ws_b", "Solo", 1)]   # ends with an id, no clash anywhere
    _seed_teams(conn, teams)
    _apply_217(conn)
    names = {row["team_id"]: row["name"] for row in conn.execute("SELECT team_id, name FROM teams")}
    assert names == {"t1": "Core (Alpha)", "t2": "Core (Beta)", "t3": "Ops #t1", "t4": "Solo"}


def test_names_end_unique_for_any_old_names():
    """Old names built from the very pieces the migration appends: 217 must always finish with
    one name per team, whatever was there before."""
    rng = random.Random(217)
    ids = ["t1", "t2", "t3", "t4", "t5", "t6"]
    pieces = [" (Alpha)", " (Beta)"] + [f" #{team_id}" for team_id in ids]
    for trial in range(300):
        conn = _before_217()
        _seed_base(conn)
        teams, taken = [], set()
        for team_id in ids:
            workspace_id = rng.choice(["ws_a", "ws_b"])
            name = rng.choice(["Core", "Ops"]) + "".join(rng.choice(pieces) for _ in range(rng.randint(0, 3)))
            if (workspace_id, name) in taken:  # the old schema allowed a name once per workspace
                continue
            taken.add((workspace_id, name))
            teams.append((team_id, workspace_id, name, 1))
        _seed_teams(conn, teams)
        try:
            _apply_217(conn)
        except sqlite3.Error as exc:
            raise AssertionError(f"trial {trial}: {exc}: {teams}") from exc
        names = {row["team_id"]: row["name"] for row in conn.execute("SELECT team_id, name FROM teams")}
        assert len(set(names.values())) == len(names) == len(teams), (trial, teams, names)
        for team_id, _workspace_id, old, _active in teams:
            assert names[team_id].startswith(old), (trial, old, names[team_id])
        linked = conn.execute("SELECT COUNT(*) FROM workspace_teams").fetchone()[0]
        assert linked == len(teams), (trial, linked)
        conn.close()


def test_one_team_in_two_workspaces_and_role_values():
    conn = _migrated()
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO workspace_teams (workspace_id, team_id, role, added_by, created_at, updated_at)"
                 " VALUES ('ws_b','t_a_core','admin',NULL,?,?)", [NOW, NOW])
    rows = conn.execute("SELECT workspace_id, role FROM workspace_teams WHERE team_id = 't_a_core'"
                        " ORDER BY workspace_id").fetchall()
    assert [tuple(row) for row in rows] == [("ws_a", "member"), ("ws_b", "admin")]
    try:
        conn.execute("INSERT INTO workspace_teams (workspace_id, team_id, role, added_by, created_at, updated_at)"
                     " VALUES ('ws_b','t_a_solo','owner',NULL,?,?)", [NOW, NOW])
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("a team was given the owner role")
    # deleting a team removes its links, members and project roles
    conn.execute("DELETE FROM teams WHERE team_id = 't_a_core'")
    for table in ("workspace_teams", "team_members", "team_project_roles"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE team_id = 't_a_core'").fetchone()[0] == 0, table


class _Store:
    """The slice of the store interface the membership rule reads."""

    def __init__(self, conn):
        self._conn = conn

    def _fetch_all(self, sql, params=()):
        return [dict(row) for row in self._conn.execute(sql, list(params)).fetchall()]

    def _fetch_one(self, sql, params=()):
        row = self._conn.execute(sql, list(params)).fetchone()
        return dict(row) if row else None


def test_membership_rule_follows_direct_rows_and_active_teams():
    sys.path.insert(0, str(_SERVER_DIR))
    from flowgate.account.identity.rbac import permission

    conn = _migrated()
    run = conn.execute
    run("INSERT INTO workspace_teams (workspace_id, team_id, role, added_by, created_at, updated_at)"
        " VALUES ('ws_b','t_a_core','admin',NULL,?,?)", [NOW, NOW])
    run("INSERT INTO workspace_members (workspace_id, user_id, role, added_by, created_at, updated_at)"
        " VALUES ('ws_b','u1','owner',NULL,?,?)", [NOW, NOW])
    run("INSERT INTO team_members (team_id, user_id, added_by, created_at) VALUES ('t_a_solo','u2',NULL,?)", [NOW])
    store = _Store(conn)
    found = permission.workspace_memberships(store)
    # u1: through the team in ws_a; owner (direct) outranks the team's admin in ws_b
    assert found[("ws_a", "u1")]["role"] == "member" and found[("ws_a", "u1")]["direct_role"] is None
    assert found[("ws_b", "u1")]["role"] == "owner"
    assert [team["team_id"] for team in found[("ws_b", "u1")]["teams"]] == ["t_a_core"]
    # u2: through t_b_core in ws_b only; the turned-off team t_a_solo gives nothing in ws_a
    assert found[("ws_b", "u2")]["role"] == "member"
    assert ("ws_a", "u2") not in found
    # a member change of the team moves both workspaces at once
    run("INSERT INTO team_members (team_id, user_id, added_by, created_at) VALUES ('t_a_core','u2',NULL,?)", [NOW])
    assert permission.workspace_member_role("ws_a", "u2", store) == "member"
    assert permission.workspace_member_role("ws_b", "u2", store) == "admin"
    run("DELETE FROM team_members WHERE team_id = 't_a_core' AND user_id = 'u2'")
    assert permission.workspace_member_role("ws_a", "u2", store) is None
    assert permission.workspace_member_role("ws_b", "u2", store) == "member"


def _load_rule_without_server_packages() -> None:
    """Script mode on an interpreter without the server's dependencies: load rbac/permission.py
    alone. It needs only the store module, which the rule test replaces with its own store."""
    import importlib.util
    import types

    for name in [key for key in sys.modules if key == "flowgate" or key.startswith("flowgate.")]:
        del sys.modules[name]
    names = ("flowgate", "flowgate.infra", "flowgate.infra.db", "flowgate.infra.db.connection",
             "flowgate.account", "flowgate.account.identity", "flowgate.account.identity.rbac")
    for name in names:
        sys.modules[name] = types.ModuleType(name)
        parent, _, child = name.rpartition(".")
        if parent:
            setattr(sys.modules[parent], child, sys.modules[name])
    target = "flowgate.account.identity.rbac.permission"
    spec = importlib.util.spec_from_file_location(
        target, _SERVER_DIR / "flowgate" / "account" / "identity" / "rbac" / "permission.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[target] = module
    spec.loader.exec_module(module)
    sys.modules["flowgate.account.identity.rbac"].permission = module


if __name__ == "__main__":
    sys.path.insert(0, str(_SERVER_DIR))
    try:
        from flowgate.account.identity.rbac import permission as _unused  # noqa: F401
    except ImportError:
        _load_rule_without_server_packages()
    failed = 0
    for name, check in sorted(globals().items()):
        if not name.startswith("test_") or not callable(check):
            continue
        try:
            check()
        except ImportError as exc:  # the server packages are not installed for this interpreter
            print(f"SKIP {name}: {exc}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
        else:
            print(f"PASS {name}")
    sys.exit(1 if failed else 0)
