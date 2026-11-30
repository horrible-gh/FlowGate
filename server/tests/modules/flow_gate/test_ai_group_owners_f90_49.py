"""F90-49: an AI group has an owner (an administrator's group or a user's own group).

Real migrated SQLite, the group routes over HTTP, the card-creation role group choice and migration 218 on
existing rows (SQLite always, PostgreSQL when FLOWGATE_PG_TEST_DSN is set).
"""
import os
import sqlite3
import sys
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

os.environ["TESTING"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
SERVER = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SERVER))
MIGRATION = "218_ai_group_owners.sql"

# provider_id -> (owner_user_id or None for a system AI)
PROVIDERS = {"sys1": None, "sys2": None, "alice_own": "alice", "bob_own": "bob", "admin_own": "admin"}


@pytest.fixture
def world(migrated_sqlite_db, monkeypatch):
    from flowgate.infra.db import _SqliteDbAdapter, connection
    from flowgate.ai.groups.repository import ai_groups, ai_group_role_profiles
    from flowgate.ai.groups import service as groups, role_profile as profiles
    from flowgate.ai.groups import routes as ai_group_routes
    from flowgate.account.identity.auth.middleware import get_current_user
    from flowgate.account.identity.rbac import decorators
    path = migrated_sqlite_db("ai-group-owners.db")
    store = connection.FlowGateStore()
    store._db = _SqliteDbAdapter(path)
    monkeypatch.setattr(connection, "STORE", store)
    for pid, owner in PROVIDERS.items():
        store._execute("INSERT INTO ai_providers (provider_id,name,exec_type,kind,enabled,owner_scope,owner_user_id,"
                       "created_at,updated_at) VALUES (?,?,'cli','codex',1,?,?,'t','t')",
                       [pid, "name-" + pid, "user" if owner else "system", owner])

    def available(user_id=None):
        user_id = user_id or groups._viewer.get()
        return {pid: {"id": pid, "name": "name-" + pid} for pid, owner in PROVIDERS.items()
                if owner is None or owner == user_id}
    monkeypatch.setattr(groups, "_available", available)
    monkeypatch.setattr(decorators._permission_service, "has_permission", lambda *a: False)
    app = FastAPI()
    app.include_router(ai_group_routes.router, prefix="/api/v1")

    def current(request: Request):
        user = request.headers.get("X-User")
        if not user:
            raise HTTPException(401)
        return {"user_id": user, "is_admin": user == "admin"}
    app.dependency_overrides[get_current_user] = current
    client = TestClient(app, raise_server_exceptions=False)
    return dict(path=path, store=store, groups=groups, profiles=profiles, repo=ai_group_role_profiles,
                groups_repo=ai_groups, client=client)


def call(w, user, method, path, body=None):
    return w["client"].request(method, "/api/v1/ai-groups" + path, headers={"X-User": user}, json=body)


def create(w, user, name, **extra):
    response = call(w, user, "POST", "", {"name": name, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def code(response):
    return response.status_code, response.json()["error"]["code"]


def test_a_user_builds_edits_and_deletes_their_own_group_and_role_group(world):
    group = create(world, "alice", "Mine")
    gid = group["ai_group_id"]
    assert (group["owner_scope"], group["can_edit"]) == ("user", True)
    assert world["groups_repo"].get(gid)["owner_user_id"] == "alice"
    for pid in ("alice_own", "sys1"):
        assert call(world, "alice", "POST", f"/{gid}/members", {"provider_id": pid}).status_code == 201
    shown = call(world, "alice", "GET", f"/{gid}").json()
    assert {m["provider_id"]: m["status"] for m in shown["members"]} == {"alice_own": "available", "sys1": "available"}
    assert call(world, "alice", "PUT", f"/{gid}/runtime-binding",
                {"work_executor_provider_id": "alice_own", "reviewer_provider_id": "sys1"}).status_code == 200
    role = call(world, "alice", "POST", f"/{gid}/roles", {"name": "Writer"}).json()["roles"][0]["role_id"]
    member = shown["members"][0]["member_id"]
    assert call(world, "alice", "PUT", f"/{gid}/members/{member}/roles", {"role_ids": [role]}).status_code == 200
    assert call(world, "alice", "PUT", f"/{gid}", {"name": "Mine 2"}).json()["name"] == "Mine 2"
    state = call(world, "alice", "PUT", f"/{gid}/state", {"enabled": True, "is_default": True}).json()
    assert state["is_default"] is True
    # Another user's own AI is not available to alice's group.
    assert code(call(world, "alice", "POST", f"/{gid}/members", {"provider_id": "bob_own"})) == (
        422, "ai_group_provider_unavailable")

    rid = create(world, "alice", "My roles", group_type="role")["ai_group_id"]
    base = f"/{rid}/role-profiles"
    options = call(world, "alice", "GET", f"/{rid}/role-profile-options").json()
    assert {p["provider_id"] for p in options["providers"]} == {"sys1", "sys2", "alice_own"}
    assert call(world, "alice", "PUT", base + "/T").status_code == 200
    cell = call(world, "alice", "PUT", base + "/common/roles/execution", {"kind": "assigned", "provider_id": "alice_own"})
    assert cell.status_code == 200, cell.text
    assert (cell.json()["owner_scope"], cell.json()["can_edit"]) == ("user", True)
    assert call(world, "alice", "PUT", base + "/T/roles/review",
                {"kind": "assigned", "provider_id": "sys2"}).status_code == 200
    assert call(world, "alice", "DELETE", base + "/T").status_code == 200
    assert call(world, "alice", "DELETE", f"/{rid}").status_code == 204
    assert call(world, "alice", "DELETE", f"/{gid}").status_code == 204
    assert world["groups_repo"].get(gid) is None


def test_another_users_own_group_does_not_exist_for_others_and_administrators(world):
    from flowgate.ai.groups import service as groups
    gid = create(world, "alice", "Secret")["ai_group_id"]
    rid = create(world, "alice", "Secret roles", group_type="role")["ai_group_id"]
    for viewer in ("bob", "admin"):
        listed = [g["ai_group_id"] for g in call(world, viewer, "GET", "").json()["items"]]
        assert gid not in listed and rid not in listed
        for method, path, body in [
                ("GET", f"/{gid}", None), ("PUT", f"/{gid}", {"name": "x"}),
                ("PUT", f"/{gid}/state", {"enabled": False}), ("DELETE", f"/{gid}", None),
                ("POST", f"/{gid}/members", {"provider_id": "sys1"}), ("POST", f"/{gid}/roles", {"name": "r"}),
                ("PUT", f"/{gid}/runtime-binding", {}),
                ("GET", f"/{rid}/role-profiles", None), ("GET", f"/{rid}/role-profile-options", None),
                ("PUT", f"/{rid}/role-profiles/T", None),
                ("PUT", f"/{rid}/role-profiles/common/roles/review", {"kind": "not_used"}),
                ("PUT", f"/{rid}/role-profiles/common/review-count", {"review_count": None}),
                ("DELETE", f"/{rid}/role-profiles/T", None)]:
            assert code(call(world, viewer, method, path, body)) == (404, "ai_group_not_found"), (viewer, method, path)
    # Starting a run with it: 404 for anyone but alice; alice may.
    for viewer in ("bob", "admin"):
        with pytest.raises(groups.AIGroupError) as refused:
            groups.validate_start(gid, viewer)
        assert (refused.value.code, refused.value.status) == ("ai_group_not_found", 404)
    groups.validate_start(gid, "alice")
    assert world["groups_repo"].get(gid) is not None


def test_a_user_cannot_edit_an_administrators_group_which_takes_system_ai_only(world):
    group = create(world, "admin", "Shared")
    gid = group["ai_group_id"]
    assert (group["owner_scope"], group["can_edit"]) == ("system", True)
    seen = call(world, "alice", "GET", f"/{gid}").json()
    assert (seen["owner_scope"], seen["can_edit"]) == ("system", False)
    for method, path, body in [("PUT", f"/{gid}", {"name": "x"}), ("PUT", f"/{gid}/state", {"enabled": False}),
                               ("POST", f"/{gid}/members", {"provider_id": "sys1"}),
                               ("POST", f"/{gid}/roles", {"name": "r"}), ("DELETE", f"/{gid}", None)]:
        assert code(call(world, "alice", method, path, body)) == (403, "ai_group_edit_forbidden")
    assert code(call(world, "alice", "POST", "", {"name": "Try", "owner_scope": "system"})) == (
        403, "ai_group_edit_forbidden")
    # The administrator cannot put a user's own AI (theirs or anyone's) into it.
    for pid in ("admin_own", "alice_own"):
        assert code(call(world, "admin", "POST", f"/{gid}/members", {"provider_id": pid})) == (
            422, "ai_group_system_ai_only")
    assert call(world, "admin", "POST", f"/{gid}/members", {"provider_id": "sys1"}).status_code == 201
    # A runtime slot names the rule too, though such AI never became a member of this group.
    for pid in ("admin_own", "alice_own"):
        assert code(call(world, "admin", "PUT", f"/{gid}/runtime-binding", {"work_executor_provider_id": pid})) == (
            422, "ai_group_system_ai_only")
    assert code(call(world, "admin", "PUT", f"/{gid}/runtime-binding", {"work_executor_provider_id": "sys2"})) == (
        422, "ai_group_binding_not_member")
    rid = create(world, "admin", "Shared roles", group_type="role")["ai_group_id"]
    assert code(call(world, "admin", "PUT", f"/{rid}/role-profiles/common/roles/review",
                     {"kind": "assigned", "provider_id": "admin_own"})) == (422, "ai_group_system_ai_only")
    options = call(world, "admin", "GET", f"/{rid}/role-profile-options").json()
    assert {p["provider_id"] for p in options["providers"]} == {"sys1", "sys2"}
    assert code(call(world, "alice", "PUT", f"/{rid}/role-profiles/T")) == (403, "ai_group_edit_forbidden")
    # An administrator may still make their own group with their own AI.
    mine = create(world, "admin", "Admin own", owner_scope="user")
    assert mine["owner_scope"] == "user"
    assert call(world, "admin", "POST", f"/{mine['ai_group_id']}/members",
                {"provider_id": "admin_own"}).status_code == 201


def test_a_legacy_user_ai_in_an_administrators_slot_is_refused_and_kept(world):
    groups, store = world["groups"], world["store"]
    gid = groups.create_group({"name": "Legacy"})["ai_group_id"]
    store._execute("INSERT INTO ai_group_members (member_id, ai_group_id, provider_id, created_at) "
                   "VALUES ('m_old', ?, 'alice_own', 't')", [gid])
    with pytest.raises(groups.AIGroupError, match="ai_group_system_ai_only"):
        groups.set_runtime_binding(gid, {"work_executor_provider_id": "alice_own"})
    assert [m["provider_id"] for m in groups.get_group(gid)["members"]] == ["alice_own"]


def test_names_role_groups_and_default_teams_are_unique_per_owner(world):
    a = create(world, "alice", "Same")
    b = create(world, "bob", "Same")
    s = create(world, "admin", "Same")
    assert len({a["ai_group_id"], b["ai_group_id"], s["ai_group_id"]}) == 3
    assert code(call(world, "alice", "POST", "", {"name": "same"})) == (409, "ai_group_name_conflict")
    assert code(call(world, "alice", "PUT", f"/{create(world, 'alice', 'Other')['ai_group_id']}",
                     {"name": "SAME"})) == (409, "ai_group_name_conflict")
    for user in ("alice", "bob", "admin"):
        create(world, user, "Roles " + user, group_type="role")
        assert code(call(world, user, "POST", "", {"name": "Roles 2", "group_type": "role"})) == (
            409, "ai_role_group_exists")
    # The default team: one per owner, and per viewer the own default wins over the administrator's.
    assert call(world, "admin", "PUT", f"/{s['ai_group_id']}/state", {"is_default": True}).status_code == 200
    assert call(world, "bob", "PUT", f"/{b['ai_group_id']}/state", {"is_default": True}).status_code == 200

    def defaults(user):
        return [g["ai_group_id"] for g in call(world, user, "GET", "").json()["items"] if g["is_default"]]
    assert defaults("alice") == [s["ai_group_id"]]
    assert defaults("bob") == [b["ai_group_id"]]
    assert defaults("admin") == [s["ai_group_id"]]
    assert world["groups_repo"].get(s["ai_group_id"])["default_key"] == "default"
    assert world["groups_repo"].get(b["ai_group_id"])["default_key"] == "default"
    assert call(world, "alice", "PUT", f"/{a['ai_group_id']}/state", {"is_default": True}).status_code == 200
    assert defaults("alice") == [a["ai_group_id"]]
    assert world["groups_repo"].get(b["ai_group_id"])["default_key"] == "default"
    # owner_scope is fixed: an update cannot carry it.
    assert call(world, "alice", "PUT", f"/{a['ai_group_id']}", {"name": "Same", "owner_scope": "system"}
                ).status_code == 422


def test_a_new_card_copies_the_creators_own_role_group_else_the_administrators(world, monkeypatch):
    from flowgate.ai.roles import card_init, role_reads
    from flowgate.flow.card.settings import repository
    groups, profiles_repo = world["groups"], world["repo"]
    admin_roles = groups.create_group({"name": "Admin roles", "group_type": "role"})["ai_group_id"]
    with groups.viewer("alice", False):
        alice_roles = groups.create_group({"name": "Alice roles", "group_type": "role"})["ai_group_id"]
    profiles_repo.set_cell(admin_roles, "common", "execution", "assigned", "sys1", "name-sys1")
    profiles_repo.set_cell(alice_roles, "common", "execution", "assigned", "alice_own", "name-alice_own")
    profiles_repo.set_review_count(admin_roles, "common", 1)
    profiles_repo.set_review_count(alice_roles, "common", 2)
    assert role_reads.creation_role_group("alice")["ai_group_id"] == alice_roles
    assert role_reads.creation_role_group("bob")["ai_group_id"] == admin_roles
    assert role_reads.creation_role_group(None)["ai_group_id"] == admin_roles

    monkeypatch.setattr(repository, "card_node", lambda flow_id, node_key: {"doc_type": "T"})
    monkeypatch.setattr(card_init.availability, "display_name", lambda pid: "name-" + str(pid))
    assert card_init._read_group("f", "n", "alice")["execution"].provider_id == "alice_own"
    assert card_init._read_group("f", "n", "bob")["execution"].provider_id == "sys1"
    assert card_init._read_group("f", "n")["execution"].provider_id == "sys1"

    written = {}
    monkeypatch.setattr(card_init.fields, "field_of", lambda kind, name: object())
    monkeypatch.setattr(repository, "available", lambda: True)
    monkeypatch.setattr(repository, "stored", lambda flow_id, node_key, name: repository.ABSENT)
    monkeypatch.setattr(repository, "put", lambda flow_id, node_key, name, value, actor: written.update({actor: value}))
    monkeypatch.setattr(card_init, "card_review_count_choices", lambda: (-1, 0, 1, 2, 3))
    assert card_init.copy_review_count("f", "n", "task", "alice")
    assert card_init.copy_review_count("f", "n", "task", "bob")
    assert written == {"alice": 2, "bob": 1}


def test_chat_and_settings_readers_see_only_visible_groups(world):
    from flowgate.flow.card.settings.runtime import flow_access
    from flowgate.flow.graph.engine.errors import GraphApiError
    from flowgate.interaction.chat.control import placement_roles
    groups, profiles_repo = world["groups"], world["repo"]
    shared = groups.create_group({"name": "Shared", "group_type": "role"})["ai_group_id"]
    with groups.viewer("alice", False):
        own = groups.create_group({"name": "Own", "group_type": "role"})["ai_group_id"]
    for gid, pid in ((shared, "sys1"), (own, "alice_own")):
        profiles_repo.set_cell(gid, "common", "execution", "assigned", pid, pid)
    assert {g["ai_group_id"] for g in placement_roles._profile_groups("alice")} == {shared, own}
    assert {g["ai_group_id"] for g in placement_roles._profile_groups("bob")} == {shared}
    assert placement_roles.group_values(own, "T", "alice")["execution"]["provider_id"] == "alice_own"
    with pytest.raises(GraphApiError) as hidden:
        placement_roles.group_values(own, "T", "bob")
    assert hidden.value.status == 404
    assert flow_access.team_exists(own, "alice") and not flow_access.team_exists(own, "bob")
    assert not flow_access.team_exists(own) and flow_access.team_exists(shared)


# ── migration 218 on existing rows ───────────────────────────────────────────

GROUPS_AT_217 = [  # ai_group_id, name, default_key, group_type
    ("g_alice", "Alice team", "default", "general"),
    ("g_roles", "Roles", None, "role"),
    ("g_mixed", "Mixed", None, "general"),
    ("g_system", "System", None, "general"),
    ("g_profile", "Profile only", None, "general"),
]


def _seed_at_217(execute):
    for pid, owner in PROVIDERS.items():
        execute("INSERT INTO ai_providers (provider_id,name,exec_type,kind,enabled,owner_scope,owner_user_id,"
                "created_at,updated_at) VALUES (?,?,'cli','codex',1,?,?,'t','t')",
                (pid, "name-" + pid, "user" if owner else "system", owner))
    for gid, name, default_key, group_type in GROUPS_AT_217:
        execute("INSERT INTO ai_groups (ai_group_id,name,name_key,name_key_hash,description,enabled,default_key,"
                "group_type,role_group_key,created_at,updated_at) VALUES (?,?,?,?,NULL,1,?,?,?,'t','t')",
                (gid, name, name.lower(), gid.ljust(64, "0"), default_key, group_type,
                 "role" if group_type == "role" else None))
    for mid, gid, pid in (("m1", "g_alice", "alice_own"), ("m2", "g_alice", "sys1"), ("m3", "g_mixed", "alice_own"),
                          ("m4", "g_mixed", "bob_own"), ("m5", "g_system", "sys1")):
        execute("INSERT INTO ai_group_members (member_id,ai_group_id,provider_id,created_at) VALUES (?,?,?,'t')",
                (mid, gid, pid))
    execute("INSERT INTO ai_group_runtime_bindings (ai_group_id,slot,provider_id,updated_at) "
            "VALUES ('g_roles','work_executor','sys1','t')", ())
    for gid, pid in (("g_roles", "bob_own"), ("g_profile", "alice_own")):
        execute("INSERT INTO ai_group_role_profiles (ai_group_id,type_key,position,instruction_kind,execution_kind,"
                "execution_provider_id,execution_provider_name,review_kind,created_at,updated_at) "
                "VALUES (?,'common',0,'unset','assigned',?,?,'unset','t','t')", (gid, pid, pid))


def _owners(fetch):
    return {row[0]: (row[1], row[2]) for row in fetch("SELECT ai_group_id, owner_user_id, owner_key FROM ai_groups")}


EXPECTED_OWNERS = {"g_alice": ("alice", "user:alice"), "g_roles": ("bob", "user:bob"),
                   "g_mixed": (None, "system"), "g_system": (None, "system"), "g_profile": ("alice", "user:alice")}


def test_sqlite_migration_moves_groups_holding_one_users_own_ai_and_keeps_children(tmp_path):
    from sqlite_db_support import apply_migrations
    folder = SERVER / "sql/migrations/sqlite"
    path = tmp_path / "at-217.db"
    apply_migrations(path, sorted(p for p in folder.glob("*.sql") if p.name < MIGRATION))
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    _seed_at_217(db.execute)
    db.commit()
    children = ["ai_group_members", "ai_group_runtime_bindings", "ai_group_role_profiles"]
    before = {t: sorted(db.execute(f"SELECT * FROM {t}").fetchall()) for t in children}
    db.executescript((folder / MIGRATION).read_text(encoding="utf-8"))
    assert _owners(lambda sql: db.execute(sql).fetchall()) == EXPECTED_OWNERS
    assert {t: sorted(db.execute(f"SELECT * FROM {t}").fetchall()) for t in children} == before
    assert db.execute("SELECT default_key, role_group_key FROM ai_groups WHERE ai_group_id IN ('g_alice','g_roles') "
                      "ORDER BY ai_group_id").fetchall() == [("default", None), (None, "role")]
    # Per-owner uniqueness: the administrator may now have a role group, a default team and the same names.
    db.execute("INSERT INTO ai_groups (ai_group_id,name,name_key,name_key_hash,default_key,group_type,role_group_key,"
               "created_at,updated_at) VALUES ('g_new','Roles','roles',?, 'default','role','role','t','t')",
               ("g_alice".ljust(64, "0"),))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO ai_groups (ai_group_id,name,name_key,name_key_hash,group_type,role_group_key,"
                   "created_at,updated_at) VALUES ('g_dup','D','d',?,'general',NULL,'t','t')", ("g_mixed".ljust(64, "0"),))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE ai_groups SET owner_key = 'user:bob' WHERE ai_group_id = 'g_system'")
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    db.close()


@pytest.mark.postgres
def test_postgres_migration_on_live_engine():
    dsn = os.environ.get("FLOWGATE_PG_TEST_DSN") or os.environ.get("FLOWGATE_POSTGRES_TEST_DSN")
    if not dsn:
        pytest.skip("PostgreSQL test DSN is not configured")
    psycopg = pytest.importorskip("psycopg")
    schema = "fg_ai_group_owners_" + uuid.uuid4().hex[:12]
    with psycopg.connect(dsn, autocommit=True) as conn:
        try:
            conn.execute(f'CREATE SCHEMA "{schema}"')
            conn.execute(f'SET search_path TO "{schema}"')
            # The columns and indexes migration 218 reads or replaces, as they are after migration 217.
            conn.execute("""
                CREATE TABLE ai_providers (provider_id TEXT PRIMARY KEY, name TEXT, exec_type TEXT, kind TEXT,
                    enabled INTEGER, owner_scope TEXT, owner_user_id TEXT, created_at TEXT, updated_at TEXT);
                CREATE TABLE ai_groups (ai_group_id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL,
                    name_key_hash CHAR(64) NOT NULL, description TEXT, enabled INTEGER NOT NULL DEFAULT 1,
                    default_key TEXT, group_type VARCHAR(16) NOT NULL DEFAULT 'general', role_group_key VARCHAR(16),
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE UNIQUE INDEX uq_ai_groups_name_hash ON ai_groups(name_key_hash);
                CREATE UNIQUE INDEX uq_ai_groups_default_key ON ai_groups(default_key);
                CREATE UNIQUE INDEX uq_ai_groups_role_group_key ON ai_groups(role_group_key);
                CREATE TABLE ai_group_members (member_id TEXT PRIMARY KEY, ai_group_id TEXT NOT NULL
                    REFERENCES ai_groups(ai_group_id) ON DELETE CASCADE, provider_id TEXT NOT NULL, created_at TEXT);
                CREATE TABLE ai_group_runtime_bindings (ai_group_id TEXT NOT NULL REFERENCES ai_groups(ai_group_id)
                    ON DELETE CASCADE, slot TEXT NOT NULL, provider_id TEXT NOT NULL, updated_at TEXT);
                CREATE TABLE ai_group_role_profiles (ai_group_id TEXT NOT NULL REFERENCES ai_groups(ai_group_id)
                    ON DELETE CASCADE, type_key VARCHAR(64) NOT NULL, position INTEGER NOT NULL,
                    instruction_kind VARCHAR(16) NOT NULL, instruction_provider_id TEXT,
                    instruction_provider_name TEXT, execution_kind VARCHAR(16) NOT NULL, execution_provider_id TEXT,
                    execution_provider_name TEXT, review_kind VARCHAR(16) NOT NULL, review_provider_id TEXT,
                    review_provider_name TEXT, created_at TEXT, updated_at TEXT);
            """)
            _seed_at_217(lambda sql, params: conn.execute(sql.replace("?", "%s"), params))
            migration = (SERVER / "sql/migrations/postgres" / MIGRATION).read_text(encoding="utf-8")
            conn.execute(migration)
            conn.execute(migration)  # PostgreSQL DDL also supports direct reapplication.
            assert _owners(lambda sql: conn.execute(sql).fetchall()) == EXPECTED_OWNERS
            conn.execute("INSERT INTO ai_groups (ai_group_id,name,name_key,name_key_hash,default_key,group_type,"
                         "role_group_key,created_at,updated_at) VALUES ('g_new','Roles','roles',%s,'default','role',"
                         "'role','t','t')", ("g_alice".ljust(64, "0"),))
            with pytest.raises(psycopg.errors.UniqueViolation):
                conn.execute("INSERT INTO ai_groups (ai_group_id,name,name_key,name_key_hash,created_at,updated_at) "
                             "VALUES ('g_dup','D','d',%s,'t','t')", ("g_mixed".ljust(64, "0"),))
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute("UPDATE ai_groups SET owner_key = 'user:bob' WHERE ai_group_id = 'g_system'")
        finally:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')


def test_every_dialect_ships_migration_218_with_the_same_rules():
    for dialect in ("sqlite", "postgres", "mysql"):
        text = (SERVER / "sql/migrations" / dialect / MIGRATION).read_text(encoding="utf-8")
        for needle in ("owner_user_id", "owner_key", "uq_ai_groups_owner_name_hash", "uq_ai_groups_owner_default_key",
                       "uq_ai_groups_owner_role_group_key", "HAVING COUNT(DISTINCT p.owner_user_id) = 1",
                       "ai_group_role_profiles", "ai_group_runtime_bindings"):
            assert needle in text, (dialect, needle)
