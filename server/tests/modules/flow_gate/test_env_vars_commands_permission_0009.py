"""env-vars/commands mutation permission regression tests.

Before this fix, every route in env_vars_commands.py (list/get, create/update/delete,
resolve, and execute) depended only on `_require_settings_read`
(project.settings.read or is_admin). Because Environment Variables and Commands have
no project_id — the whole page lives under Settings > System, not a project — any
user who could merely view the page could also create/update/delete variables and
commands, or run an arbitrary shell command through `execute_command`
(subprocess.run(..., shell=True)).

The fix adds `_require_settings_edit` (system.settings.manage, matching the same
System edit/manage policy already used by ai_settings.py / system.py /
project_settings.py's global-mode routes) and applies it to every mutating route,
while list/get/resolve keep the original read-only dependency.

With the fixed roles both checks are system-scope decisions: a page without a project is for
system administrators (system.* and a project permission without a project are never granted
to anyone else), and a role delegated on __SYSTEM__ grants nothing. The users READER and EDITOR
below keep such delegations and are refused everywhere; the positive cases run as ADMIN.

flowgate.v02test.0114 (F114-2): every route is now `user.is_admin` only (reads included),
there are no per-user variables (a request `kind` is ignored and new rows are always
kind=system; rows carry no `kind` in the response), secret values are hidden in the list,
reserved names are refused with 422, and the system PATH routes follow the same rule.
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

os.environ["TESTING"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")

_SERVER_DIR = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_SERVER_DIR))


@pytest.fixture(scope="module")
def test_db_path(migrated_sqlite_db):
    """Shared migration-replay factory."""
    return migrated_sqlite_db(
        "test_env_vars_commands_permission_0009.db",
        seed_sql="""
        INSERT OR IGNORE INTO roles(role_id,role_name,is_system,created_at,updated_at)
            VALUES('role_editor_0009','Editor',1,datetime('now'),datetime('now')),
                  ('role_reader_0009','Reader',1,datetime('now'),datetime('now'));
        INSERT OR IGNORE INTO permissions(permission_id,permission_name,created_at)
            VALUES
                ('system.settings.manage','System settings management',datetime('now')),
                ('project.settings.read','Project settings read',datetime('now'));
        INSERT OR IGNORE INTO role_permissions(role_id,permission_id)
            VALUES
                ('role_editor_0009','system.settings.manage'),
                ('role_reader_0009','project.settings.read');
        INSERT OR IGNORE INTO projects(project_id,project_name,is_active,created_at,updated_at)
            VALUES('__SYSTEM__','[System]',1,datetime('now'),datetime('now'));
        INSERT OR IGNORE INTO users(user_id,username,email,password,is_active,is_admin,first_login_required,created_at,updated_at)
            VALUES
                ('usr_admin_0009','admin0009','admin0009@test.com','hashed_pw',1,1,0,datetime('now'),datetime('now')),
                ('usr_editor_0009','editor0009','editor0009@test.com','hashed_pw',1,0,0,datetime('now'),datetime('now')),
                ('usr_reader_0009','reader0009','reader0009@test.com','hashed_pw',1,0,0,datetime('now'),datetime('now')),
                ('usr_none_0009','none0009','none0009@test.com','hashed_pw',1,0,0,datetime('now'),datetime('now'));
        INSERT OR IGNORE INTO user_project_roles(user_id,project_id,role_id,granted_at)
            VALUES
                ('usr_editor_0009','__SYSTEM__','role_editor_0009',datetime('now')),
                ('usr_reader_0009','__SYSTEM__','role_reader_0009',datetime('now'));
        """,
    )


@pytest.fixture(autouse=True)
def mock_db(test_db_path):
    """Point every module's bound `get_store` at a real sqlite file (same technique
    as test_settings_api.py's mock_db), plus the two modules this router actually
    reads/writes through: db.env_vars and db.commands."""
    from flowgate.infra.db.connection import FlowGateStore, now_iso  # noqa: F401

    class TestStore:
        """One sqlite connection with a real transaction, so the settings locks
        (env_vars.settings_locked) take the database write lock as they do in production.
        Autocommit outside transaction(); BEGIN ... COMMIT/ROLLBACK inside it."""

        dialect = None  # SQLite branch of the settings lock

        def __init__(self, db_path):
            self._conn = sqlite3.connect(
                db_path, check_same_thread=False, timeout=5, isolation_level=None)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._depth = 0
            self.lock_log = []  # (lock_id, in_transaction) for each settings lock taken

        @contextlib.contextmanager
        def transaction(self):
            if self._depth:
                self._depth += 1
                try:
                    yield self
                finally:
                    self._depth -= 1
                return
            self._conn.execute("BEGIN")
            self._depth = 1
            try:
                yield self
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            finally:
                self._depth = 0

        @property
        def in_transaction(self):
            return self._depth > 0

        def _execute(self, sql, params=None):
            self._conn.execute(sql, params or [])

        def _execute_affected(self, sql, params=None):
            if "system_settings_lock" in sql:
                self.lock_log.append(((params or [None])[0], self.in_transaction))
            return self._conn.execute(sql, params or []).rowcount

        def _fetch_one(self, sql, params=None):
            cur = self._conn.execute(sql, params or [])
            row = cur.fetchone()
            return dict(row) if row else None

        def _fetch_all(self, sql, params=None):
            cur = self._conn.execute(sql, params or [])
            return [dict(r) for r in cur.fetchall()]

    store = TestStore(test_db_path)
    import importlib

    import flowgate.infra.db.connection as _conn
    _real_get_store = _conn.get_store
    _modules = [
        importlib.import_module(_name)
        for _name in (
            "flowgate.infra.db.connection",
            "flowgate.workspace.project.repository.env_vars",
            "flowgate.workspace.project.repository.system_paths",
            "flowgate.flow.workflow.repository.commands",
            "flowgate.account.identity.rbac.decorators",
            "flowgate.account.identity.rbac.permission",
        )
    ]
    for _m in _modules:
        _m.get_store = lambda store=store: store

    from flowgate.account.identity.rbac import permission as _perm_svc
    _perm_svc.invalidate_all()
    try:
        yield store
    finally:
        _perm_svc.invalidate_all()
        for _m in _modules:
            _m.get_store = _real_get_store
        store._conn.close()


def _make_client(user):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from flowgate.workspace.project.settings.env_vars_routes import router
    from flowgate.account.identity.auth.middleware import get_current_user

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


ADMIN = {"user_id": "usr_admin_0009", "is_admin": 1}
EDITOR = {"user_id": "usr_editor_0009", "is_admin": 0}
READER = {"user_id": "usr_reader_0009", "is_admin": 0}
NONE_USER = {"user_id": "usr_none_0009", "is_admin": 0}


class TestEnvVarPermissions:
    def test_delegated_reader_cannot_list(self, mock_db):
        client = _make_client(READER)
        resp = client.get("/api/v1/env-vars")
        assert resp.status_code == 403
        admin = _make_client(ADMIN).get("/api/v1/env-vars")
        assert admin.status_code == 200 and "env_vars" in admin.json()

    def test_no_permission_user_cannot_list(self, mock_db):
        client = _make_client(NONE_USER)
        resp = client.get("/api/v1/env-vars")
        assert resp.status_code == 403

    def test_reader_cannot_create(self, mock_db):
        client = _make_client(READER)
        resp = client.post("/api/v1/env-vars", json={"kind": "user", "name": "FOO", "value": "1"})
        assert resp.status_code == 403

    def test_admin_create_ignores_user_kind(self, mock_db):
        client = _make_client(ADMIN)
        resp = client.post("/api/v1/env-vars", json={"kind": "user", "name": "FOO", "value": "1"})
        assert resp.status_code == 201
        body = resp.json()
        assert body["name"] == "FOO"
        assert "kind" not in body
        assert body["value"] == "1"
        assert body["is_secret"] is False
        stored = mock_db._fetch_one("SELECT kind FROM env_variables WHERE var_id = ?", [body["var_id"]])
        assert stored["kind"] == "system"

    def test_delegated_editor_cannot_create_any_kind(self, mock_db):
        """A role delegated on __SYSTEM__ grants no system permission any more."""
        client = _make_client(EDITOR)
        for kind in ("system", "user"):
            resp = client.post("/api/v1/env-vars", json={"kind": kind, "name": "BAR", "value": "1"})
            assert resp.status_code == 403

    def test_admin_can_create_system_kind(self, mock_db):
        client = _make_client(ADMIN)
        resp = client.post("/api/v1/env-vars", json={"kind": "system", "name": "BAR", "value": "1"})
        assert resp.status_code == 201
        assert "kind" not in resp.json()
        stored = mock_db._fetch_one("SELECT kind FROM env_variables WHERE var_id = ?", [resp.json()["var_id"]])
        assert stored["kind"] == "system"

    def test_reader_cannot_update(self, mock_db):
        editor_client = _make_client(ADMIN)
        created = editor_client.post(
            "/api/v1/env-vars", json={"kind": "user", "name": "UPDATABLE", "value": "orig"}
        ).json()

        reader_client = _make_client(READER)
        resp = reader_client.put(f"/api/v1/env-vars/{created['var_id']}", json={"value": "hacked"})
        assert resp.status_code == 403

        # unchanged despite the rejected attempt
        row = editor_client.get("/api/v1/env-vars").json()["env_vars"]
        assert next(r for r in row if r["var_id"] == created["var_id"])["value"] == "orig"

    def test_admin_can_update_user_kind(self, mock_db):
        editor_client = _make_client(ADMIN)
        created = editor_client.post(
            "/api/v1/env-vars", json={"kind": "user", "name": "UPDATABLE2", "value": "orig"}
        ).json()

        resp = editor_client.put(f"/api/v1/env-vars/{created['var_id']}", json={"value": "changed"})
        assert resp.status_code == 200
        assert resp.json()["value"] == "changed"

    def test_reader_cannot_delete(self, mock_db):
        editor_client = _make_client(ADMIN)
        created = editor_client.post(
            "/api/v1/env-vars", json={"kind": "user", "name": "DELETABLE", "value": "x"}
        ).json()

        reader_client = _make_client(READER)
        resp = reader_client.delete(f"/api/v1/env-vars/{created['var_id']}")
        assert resp.status_code == 403

        rows = editor_client.get("/api/v1/env-vars").json()["env_vars"]
        assert any(r["var_id"] == created["var_id"] for r in rows)

    def test_admin_can_delete_user_kind(self, mock_db):
        editor_client = _make_client(ADMIN)
        created = editor_client.post(
            "/api/v1/env-vars", json={"kind": "user", "name": "DELETABLE2", "value": "x"}
        ).json()

        resp = editor_client.delete(f"/api/v1/env-vars/{created['var_id']}")
        assert resp.status_code == 200
        assert resp.json() == {"detail": "deleted"}

    def test_create_duplicate_name_still_returns_409_for_admin(self, mock_db):
        """Business-error semantics (duplicate name) must not change with the permission fix."""
        client = _make_client(ADMIN)
        client.post("/api/v1/env-vars", json={"kind": "user", "name": "DUPTEST", "value": "1"})
        resp = client.post("/api/v1/env-vars", json={"kind": "user", "name": "DUPTEST", "value": "2"})
        assert resp.status_code == 409

    def test_update_missing_var_still_returns_404_for_admin(self, mock_db):
        client = _make_client(ADMIN)
        resp = client.put("/api/v1/env-vars/does-not-exist", json={"value": "x"})
        assert resp.status_code == 404

    def test_admin_can_update_system_kind(self, mock_db):
        client = _make_client(ADMIN)
        created = client.post(
            "/api/v1/env-vars", json={"kind": "system", "name": "SYS_UPDATABLE", "value": "orig"}
        ).json()

        resp = client.put(f"/api/v1/env-vars/{created['var_id']}", json={"value": "changed"})
        assert resp.status_code == 200
        assert resp.json()["value"] == "changed"

    def test_admin_can_delete_system_kind(self, mock_db):
        client = _make_client(ADMIN)
        created = client.post(
            "/api/v1/env-vars", json={"kind": "system", "name": "SYS_DELETABLE", "value": "x"}
        ).json()

        resp = client.delete(f"/api/v1/env-vars/{created['var_id']}")
        assert resp.status_code == 200
        assert resp.json() == {"detail": "deleted"}


class TestCommandPermissions:
    def test_delegated_reader_cannot_list_or_resolve(self, mock_db):
        editor_client = _make_client(ADMIN)
        created = editor_client.post(
            "/api/v1/commands", json={"kind": "user", "name": "greet", "template": "echo hi"}
        ).json()

        reader_client = _make_client(READER)
        assert reader_client.get("/api/v1/commands").status_code == 403
        assert reader_client.post(f"/api/v1/commands/{created['command_id']}/resolve").status_code == 403

        resolve_resp = editor_client.post(f"/api/v1/commands/{created['command_id']}/resolve")
        assert resolve_resp.status_code == 200
        assert resolve_resp.json()["resolved"] == "echo hi"

    def test_reader_cannot_create(self, mock_db):
        client = _make_client(READER)
        resp = client.post("/api/v1/commands", json={"kind": "user", "name": "blocked", "template": "echo no"})
        assert resp.status_code == 403

    def test_admin_can_create_update_delete_user_kind(self, mock_db):
        client = _make_client(ADMIN)
        created = client.post(
            "/api/v1/commands", json={"kind": "user", "name": "cmdcrud", "template": "echo one"}
        )
        assert created.status_code == 201
        command_id = created.json()["command_id"]

        updated = client.put(f"/api/v1/commands/{command_id}", json={"template": "echo two"})
        assert updated.status_code == 200
        assert updated.json()["template"] == "echo two"

        deleted = client.delete(f"/api/v1/commands/{command_id}")
        assert deleted.status_code == 200
        assert deleted.json() == {"detail": "deleted"}

    def test_delegated_editor_cannot_create_any_kind(self, mock_db):
        client = _make_client(EDITOR)
        for kind in ("system", "user"):
            resp = client.post("/api/v1/commands", json={"kind": kind, "name": "syscmd", "template": "echo sys"})
            assert resp.status_code == 403

    def test_reader_cannot_update(self, mock_db):
        editor_client = _make_client(ADMIN)
        created = editor_client.post(
            "/api/v1/commands", json={"kind": "user", "name": "cmd_updatable", "template": "echo orig"}
        ).json()

        reader_client = _make_client(READER)
        resp = reader_client.put(f"/api/v1/commands/{created['command_id']}", json={"template": "echo hacked"})
        assert resp.status_code == 403

        # unchanged despite the rejected attempt
        rows = editor_client.get("/api/v1/commands").json()["commands"]
        assert next(r for r in rows if r["command_id"] == created["command_id"])["template"] == "echo orig"

    def test_reader_cannot_delete(self, mock_db):
        editor_client = _make_client(ADMIN)
        created = editor_client.post(
            "/api/v1/commands", json={"kind": "user", "name": "cmd_deletable", "template": "echo x"}
        ).json()

        reader_client = _make_client(READER)
        resp = reader_client.delete(f"/api/v1/commands/{created['command_id']}")
        assert resp.status_code == 403

        rows = editor_client.get("/api/v1/commands").json()["commands"]
        assert any(r["command_id"] == created["command_id"] for r in rows)

    def test_admin_can_create_update_delete_system_kind(self, mock_db):
        """prove admin succeeds across the full CRUD surface for a
        kind='system' command, not just a single create — mirrors the env-var
        coverage in test_admin_can_update_system_kind/test_admin_can_delete_system_kind."""
        client = _make_client(ADMIN)
        created = client.post(
            "/api/v1/commands", json={"kind": "system", "name": "syscmd_admin", "template": "echo sys1"}
        )
        assert created.status_code == 201
        assert "kind" not in created.json()
        command_id = created.json()["command_id"]

        updated = client.put(f"/api/v1/commands/{command_id}", json={"template": "echo sys2"})
        assert updated.status_code == 200
        assert updated.json()["template"] == "echo sys2"

        deleted = client.delete(f"/api/v1/commands/{command_id}")
        assert deleted.status_code == 200
        assert deleted.json() == {"detail": "deleted"}

    def test_reader_cannot_execute(self, mock_db):
        """The core regression this fix closes: running a saved command is a mutation
        (subprocess.run with shell=True), not a read — it must not succeed on read
        permission alone."""
        editor_client = _make_client(ADMIN)
        created = editor_client.post(
            "/api/v1/commands", json={"kind": "user", "name": "exec_guard", "template": "echo hi"}
        ).json()

        reader_client = _make_client(READER)
        resp = reader_client.post(f"/api/v1/commands/{created['command_id']}/execute")
        assert resp.status_code == 403

    def test_no_permission_user_cannot_execute(self, mock_db):
        editor_client = _make_client(ADMIN)
        created = editor_client.post(
            "/api/v1/commands", json={"kind": "user", "name": "exec_guard2", "template": "echo hi"}
        ).json()

        none_client = _make_client(NONE_USER)
        resp = none_client.post(f"/api/v1/commands/{created['command_id']}/execute")
        assert resp.status_code == 403

    def test_admin_can_execute_user_kind(self, mock_db):
        client = _make_client(ADMIN)
        created = client.post(
            "/api/v1/commands", json={"kind": "user", "name": "exec_ok", "template": "echo hi"}
        ).json()

        resp = client.post(f"/api/v1/commands/{created['command_id']}/execute")
        assert resp.status_code == 200
        body = resp.json()
        assert body["return_code"] == 0
        assert "hi" in body["stdout"].lower()
        # request/response contract unchanged: same keys as before the permission fix
        assert set(body.keys()) == {
            "command_id", "resolved", "stdout", "stderr", "return_code", "executed_at",
        }

    def test_admin_can_execute(self, mock_db):
        client = _make_client(ADMIN)
        created = client.post(
            "/api/v1/commands", json={"kind": "user", "name": "exec_admin", "template": "echo hi"}
        ).json()

        admin_client = _make_client(ADMIN)
        resp = admin_client.post(f"/api/v1/commands/{created['command_id']}/execute")
        assert resp.status_code == 200

    def test_admin_can_execute_system_kind(self, mock_db):
        """The user-kind case above doesn't prove admin can run a kind='system'
        command — the is_admin gate is re-checked per route, so cover it directly."""
        client = _make_client(ADMIN)
        created = client.post(
            "/api/v1/commands", json={"kind": "system", "name": "syscmd_exec", "template": "echo hi"}
        ).json()

        resp = client.post(f"/api/v1/commands/{created['command_id']}/execute")
        assert resp.status_code == 200
        assert "hi" in resp.json()["stdout"].lower()

    def test_execute_missing_command_still_returns_404_for_admin(self, mock_db):
        client = _make_client(ADMIN)
        resp = client.post("/api/v1/commands/does-not-exist/execute")
        assert resp.status_code == 404

    def test_create_duplicate_name_still_returns_409_for_admin(self, mock_db):
        client = _make_client(ADMIN)
        client.post("/api/v1/commands", json={"kind": "user", "name": "DUPCMD", "template": "echo a"})
        resp = client.post("/api/v1/commands", json={"kind": "user", "name": "DUPCMD", "template": "echo b"})
        assert resp.status_code == 409


class TestSystemContract0114:
    """flowgate.v02test.0114 (F114-2) common contract: admin-only, no per-user rows,
    secret values hidden, reserved names refused, system PATH routes."""

    def test_non_admin_refused_on_every_new_route(self, mock_db):
        for user in (EDITOR, READER, NONE_USER):
            client = _make_client(user)
            assert client.get("/api/v1/env-vars/ev-x/value").status_code == 403
            assert client.get("/api/v1/system-paths").status_code == 403
            assert client.post("/api/v1/system-paths", json={"dir": "/opt/x"}).status_code == 403
            assert client.put("/api/v1/system-paths/order", json={"path_ids": []}).status_code == 403
            assert client.delete("/api/v1/system-paths/sp-x").status_code == 403

    def test_list_shape_hides_secret_and_lists_builtin(self, mock_db):
        client = _make_client(ADMIN)
        created = client.post(
            "/api/v1/env-vars", json={"name": "C0114_SECRET", "value": "s3cr3t", "is_secret": True}
        )
        assert created.status_code == 201
        assert created.json()["value"] is None and created.json()["is_secret"] is True
        body = client.get("/api/v1/env-vars").json()
        assert body["builtin"] == ["AGENT_JOB_ID", "FLOWGATE_SCRATCH", "__now__"]
        row = next(r for r in body["env_vars"] if r["name"] == "C0114_SECRET")
        assert set(row) == {"var_id", "name", "value", "is_secret", "created_at", "updated_at"}
        assert row["value"] is None
        shown = client.get(f"/api/v1/env-vars/{row['var_id']}/value")
        assert shown.status_code == 200 and shown.json() == {"value": "s3cr3t"}
        assert client.get("/api/v1/env-vars/ev-missing/value").status_code == 404

    def test_put_without_value_keeps_value(self, mock_db):
        client = _make_client(ADMIN)
        var_id = client.post(
            "/api/v1/env-vars", json={"name": "C0114_KEEP", "value": "orig", "is_secret": True}
        ).json()["var_id"]
        resp = client.put(f"/api/v1/env-vars/{var_id}", json={"is_secret": False})
        assert resp.status_code == 200
        assert resp.json()["value"] == "orig" and resp.json()["is_secret"] is False

    def test_repository_helpers(self, mock_db):
        from flowgate.workspace.project.repository import env_vars

        mock_db._execute(
            "INSERT INTO env_variables (var_id, kind, name, value, created_at, updated_at) "
            "VALUES ('ev-c0114-u', 'user', 'C0114_BOTH', 'from_user', 'now', 'now')"
        )
        env_vars.create({"kind": "system", "name": "C0114_BOTH", "value": "from_system"})
        env_vars.create({"name": "C0114_SEC2", "value": "hidden", "is_secret": True})
        env_vars.create({"name": "C0114_SEC3", "value": "", "is_secret": True})
        assert env_vars.get_all_as_map()["C0114_BOTH"] == "from_system"
        secrets = env_vars.secret_values()
        assert "hidden" in secrets and "" not in secrets

    def test_duplicate_name_of_any_kind_is_409(self, mock_db):
        mock_db._execute(
            "INSERT INTO env_variables (var_id, kind, name, value, created_at, updated_at) "
            "VALUES ('ev-c0114-dup', 'user', 'C0114_LEGACY', 'x', 'now', 'now')"
        )
        client = _make_client(ADMIN)
        assert client.post("/api/v1/env-vars", json={"name": "C0114_LEGACY", "value": "y"}).status_code == 409
        other = client.post("/api/v1/env-vars", json={"name": "C0114_OTHER", "value": "y"}).json()
        assert client.put(f"/api/v1/env-vars/{other['var_id']}", json={"name": "C0114_LEGACY"}).status_code == 409

    @pytest.mark.parametrize(
        "name",
        ["FLOWGATE_X", "flowgate_token", "DB_HOST", "secret_key", "PATH", "Pathext",
         "AGENT_JOB_ID", "__now__", "__X"],
    )
    def test_reserved_names_refused(self, mock_db, name):
        client = _make_client(ADMIN)
        resp = client.post("/api/v1/env-vars", json={"name": name, "value": "1"})
        assert resp.status_code == 422
        assert resp.json()["detail"] == {"code": "env_var_name_reserved", "name": name}

    def test_rename_to_reserved_name_refused(self, mock_db):
        client = _make_client(ADMIN)
        var_id = client.post("/api/v1/env-vars", json={"name": "C0114_RENAME", "value": "1"}).json()["var_id"]
        resp = client.put(f"/api/v1/env-vars/{var_id}", json={"name": "DB_PASSWORD"})
        assert resp.status_code == 422
        assert resp.json()["detail"] == {"code": "env_var_name_reserved", "name": "DB_PASSWORD"}

    def test_system_paths_crud_and_order(self, mock_db, tmp_path):
        import os

        mock_db._execute("DELETE FROM system_paths")
        client = _make_client(ADMIN)
        first = client.post("/api/v1/system-paths", json={"dir": str(tmp_path)})
        assert first.status_code == 201
        missing = str(tmp_path / "missing")
        second = client.post("/api/v1/system-paths", json={"dir": missing})
        assert second.status_code == 201
        assert first.json()["exists"] is True and second.json()["exists"] is False
        assert second.json()["position"] > first.json()["position"]
        assert client.post("/api/v1/system-paths", json={"dir": str(tmp_path)}).status_code == 409
        for bad in ("relative/dir", "", str(tmp_path) + os.pathsep + missing):
            resp = client.post("/api/v1/system-paths", json={"dir": bad})
            assert resp.status_code == 422
            assert resp.json()["detail"] == {"code": "system_path_invalid"}

        listed = client.get("/api/v1/system-paths").json()
        assert [p["dir"] for p in listed["paths"]] == [str(tmp_path), missing]
        assert set(listed["paths"][0]) == {"path_id", "dir", "position", "exists"}
        assert isinstance(listed["server_path"], list)

        ids = [first.json()["path_id"], second.json()["path_id"]]
        reordered = client.put("/api/v1/system-paths/order", json={"path_ids": ids[::-1]})
        assert reordered.status_code == 200
        assert [p["path_id"] for p in reordered.json()["paths"]] == ids[::-1]
        from flowgate.workspace.project.repository import system_paths
        assert system_paths.list_dirs() == [missing, str(tmp_path)]
        assert client.put("/api/v1/system-paths/order", json={"path_ids": ids[:1]}).status_code == 422

        assert client.delete(f"/api/v1/system-paths/{ids[0]}").json() == {"detail": "deleted"}
        assert client.delete(f"/api/v1/system-paths/{ids[0]}").status_code == 404
        assert [p["path_id"] for p in client.get("/api/v1/system-paths").json()["paths"]] == [ids[1]]

    def test_null_system_value_hides_user_value(self, mock_db):
        """The preferred row is picked per name before NULL values are dropped."""
        from flowgate.workspace.project.repository import env_vars

        mock_db._execute(
            "INSERT INTO env_variables (var_id, kind, name, value, created_at, updated_at) "
            "VALUES ('ev-c0114-nu', 'user', 'C0114_NULLSYS', 'from_user', 'now', 'now')"
        )
        mock_db._execute(
            "INSERT INTO env_variables (var_id, kind, name, value, created_at, updated_at) "
            "VALUES ('ev-c0114-ns', 'system', 'C0114_NULLSYS', NULL, 'now', 'now')"
        )
        mock_db._execute(
            "INSERT INTO env_variables (var_id, kind, name, value, created_at, updated_at) "
            "VALUES ('ev-c0114-nl', 'user', 'C0114_NULLONLY', NULL, 'now', 'now')"
        )
        mapping = env_vars.get_all_as_map()
        assert "C0114_NULLSYS" not in mapping
        assert "C0114_NULLONLY" not in mapping

    def test_locked_name_check_helpers(self, mock_db):
        from flowgate.workspace.project.repository import env_vars

        mock_db._execute(
            "INSERT INTO env_variables (var_id, kind, name, value, created_at, updated_at) "
            "VALUES ('ev-c0114-lk', 'user', 'C0114_LOCKED', 'x', 'now', 'now')"
        )
        with pytest.raises(env_vars.NameTakenError):
            env_vars.create_unique({"name": "C0114_LOCKED", "value": "y"})
        other = env_vars.create_unique({"name": "C0114_LOCKED_OTHER", "value": "y"})
        with pytest.raises(env_vars.NameTakenError):
            env_vars.update_unique(other["var_id"], {"name": "C0114_LOCKED"})
        assert env_vars.get_by_id(other["var_id"])["name"] == "C0114_LOCKED_OTHER"
        assert env_vars.update_unique("ev-missing", {"name": "C0114_NOPE"}) is None
        # Every call took the env_variables lock inside its transaction.
        assert mock_db.lock_log == [("env_variables", True)] * 4

    def test_settings_lock_rows_seeded_and_fail_closed(self, mock_db):
        from flowgate.workspace.project.repository import env_vars

        ids = {r["lock_id"] for r in mock_db._fetch_all("SELECT lock_id FROM system_settings_lock")}
        assert {"env_variables", "commands", "system_paths"} <= ids

        class _LockStore:
            dialect = None  # falls back to the SQLite branch

            def __init__(self, affected):
                self.affected, self.entered, self.sql = affected, 0, []

            def transaction(self):
                @contextlib.contextmanager
                def _tx():
                    self.entered += 1
                    yield self
                return _tx()

            def _execute_affected(self, sql, params=None):
                self.sql.append((sql, params))
                return self.affected

        ok = _LockStore(1)
        with env_vars.settings_locked(ok, env_vars.LOCK_SYSTEM_PATHS):
            pass
        assert ok.entered == 1 and ok.sql[0][1] == ["system_paths"]
        with pytest.raises(RuntimeError):  # lock row missing
            with env_vars.settings_locked(_LockStore(0), env_vars.LOCK_COMMANDS):
                pass

        class _NoTxStore:
            def _execute(self, sql, params=None):
                raise AssertionError("must not run without a transaction")

        with pytest.raises(RuntimeError):  # no transaction: refused, not run unlocked
            with env_vars.settings_locked(_NoTxStore(), env_vars.LOCK_ENV_VARIABLES):
                raise AssertionError("block must not run")

    def test_system_paths_repository_checks_inside_lock(self, mock_db, tmp_path):
        from flowgate.workspace.project.repository import system_paths

        mock_db._execute("DELETE FROM system_paths")
        a = system_paths.add(str(tmp_path / "a"))
        b = system_paths.add(str(tmp_path / "b"))
        assert b["position"] == a["position"] + 1
        with pytest.raises(system_paths.DirTakenError):
            system_paths.add(str(tmp_path / "a"))
        with pytest.raises(system_paths.OrderMismatchError):
            system_paths.reorder([a["path_id"]])
        with pytest.raises(system_paths.OrderMismatchError):
            system_paths.reorder([a["path_id"], a["path_id"]])
        assert [r["path_id"] for r in system_paths.list_paths()] == [a["path_id"], b["path_id"]]
        assert system_paths.delete(a["path_id"]) is True
        assert system_paths.delete(a["path_id"]) is False
        with pytest.raises(system_paths.OrderMismatchError):
            system_paths.reorder([a["path_id"], b["path_id"]])
        # add x3, reorder x3, delete x2: each took the system_paths lock in its transaction.
        assert mock_db.lock_log == [("system_paths", True)] * 8

    def test_system_paths_add_waits_for_lock_holder(self, mock_db, test_db_path, tmp_path, monkeypatch):
        """A second connection's add() blocks while another writer holds the system_paths
        lock, then sees that writer's committed row and appends after it. Without the lock
        the late add() would read MAX(position) before the commit and reuse position 0."""
        from flowgate.workspace.project.repository import env_vars, system_paths

        mock_db._execute("DELETE FROM system_paths")
        other = type(mock_db)(test_db_path)
        monkeypatch.setattr(system_paths, "get_store", lambda: other)
        result, errors = {}, []

        def _late_add():
            try:
                result["row"] = system_paths.add(str(tmp_path / "late"))
            except Exception as exc:  # surfaced by the asserts below
                errors.append(exc)

        worker = threading.Thread(target=_late_add)
        try:
            with env_vars.settings_locked(mock_db, env_vars.LOCK_SYSTEM_PATHS):
                mock_db._execute(
                    "INSERT INTO system_paths (path_id, dir, position, created_at, updated_at) "
                    "VALUES ('sp-c0114-first', ?, 0, 'now', 'now')",
                    [str(tmp_path / "first")],
                )
                worker.start()
                time.sleep(0.3)
                assert worker.is_alive() and "row" not in result and not errors
            worker.join(timeout=5)
        finally:
            other._conn.close()
        assert not worker.is_alive() and not errors
        assert result["row"]["position"] == 1
        assert other.lock_log == [("system_paths", True)]

    def test_command_contract(self, mock_db):
        mock_db._execute(
            "INSERT INTO commands (command_id, kind, name, template, created_at, updated_at) "
            "VALUES ('cmd-c0114-u', 'user', 'c0114-legacy', 'echo l', 'now', 'now')"
        )
        client = _make_client(ADMIN)
        resp = client.post("/api/v1/commands", json={"kind": "user", "name": "c0114-new", "template": "echo n"})
        assert resp.status_code == 201
        assert set(resp.json()) == {"command_id", "name", "template", "created_at", "updated_at"}
        stored = mock_db._fetch_one("SELECT kind FROM commands WHERE command_id = ?", [resp.json()["command_id"]])
        assert stored["kind"] == "system"
        names = [c["name"] for c in client.get("/api/v1/commands").json()["commands"]]
        assert "c0114-legacy" in names and "c0114-new" in names
        assert client.post("/api/v1/commands", json={"name": "c0114-legacy", "template": "echo x"}).status_code == 409
        assert client.post("/api/v1/commands", json={"name": "-bad", "template": "echo x"}).status_code == 422

