"""Short OS-login contract checks; host credentials and production DBs are never used."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import sqlite3

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from flowgate.account.identity.auth import routes as auth, os_auth
from flowgate.account.settings.repository import system_settings
from flowgate.account.identity.repository import users
from flowgate.account.identity.users import system_users as svc, admin as old
from flowgate.account.identity.users.system_users_routes import UserCreate


@pytest.fixture
def login_env(monkeypatch):
    row = dict(user_id="os1", username="alice", email="a@example.org", auth_source="os", is_active=1)
    monkeypatch.setattr(users, "get_by_username", lambda name: row if name == "alice" else None)
    monkeypatch.setattr(users, "get_by_email", lambda name: None)
    update = Mock()
    monkeypatch.setattr(users, "update", update)
    monkeypatch.setattr(os_auth, "available", lambda: True)
    monkeypatch.setattr(os_auth, "normalize_username", lambda name: name)
    backend = Mock(return_value=True)
    monkeypatch.setattr(os_auth, "authenticate", backend)
    monkeypatch.setattr(auth._security, "tfa_enrollment_due", lambda row: False)
    monkeypatch.setattr(auth._security, "lock_rule", lambda: (3, 5))
    monkeypatch.setattr(auth, "_tokens", lambda row, request: {"access_token": "session"})
    monkeypatch.setattr(auth, "create_temp_token", lambda uid: ("pending", None))
    audit = Mock()
    monkeypatch.setattr(auth, "_os_audit", audit)
    app = FastAPI()
    app.include_router(auth.router, prefix="/auth")
    return SimpleNamespace(row=row, update=update, backend=backend, audit=audit, client=TestClient(app))


def test_login_options_and_unavailable(login_env, monkeypatch):
    monkeypatch.setattr(os_auth, "available", lambda: False)
    assert login_env.client.get("/auth/login-options").json() == {"os_login": False, "admin_setup_failed": False}
    r = login_env.client.post("/auth/os-login", json={"username": "alice", "password": "secret"})
    assert (r.status_code, r.json()["detail"]) == (503, "os_login_unavailable")
    login_env.backend.assert_not_called()
    login_env.update.assert_not_called()


@pytest.mark.parametrize("kind,status,detail", [
    ("unknown", 400, "invalid_credentials"), ("local", 400, "invalid_credentials"),
    ("wrong", 400, "invalid_credentials"), ("inactive", 403, "account_inactive"),
    ("locked", 423, "account_locked"), ("provider", 503, "os_login_unavailable"),
])
def test_os_refusals(login_env, kind, status, detail):
    e = login_env
    if kind == "local": e.row["auth_source"] = "local"
    if kind == "wrong": e.backend.return_value = False
    if kind == "inactive": e.row["is_active"] = 0
    if kind == "locked": e.row["login_locked_until"] = "2999-01-01T00:00:00+00:00"
    if kind == "provider": e.backend.side_effect = os_auth.Unavailable()
    r = e.client.post("/auth/os-login", json={"username": "missing" if kind == "unknown" else "alice", "password": "secret"})
    assert r.status_code == status
    value = r.json()["detail"]
    assert (value.get("code") if isinstance(value, dict) else value) == detail
    if kind == "locked": e.backend.assert_not_called()
    else: e.backend.assert_called_once()
    if kind == "wrong": assert e.update.call_args.args[1]["login_failed_count"] == 1
    if kind == "provider": e.update.assert_not_called()
    assert "secret" not in str(e.audit.call_args)


@pytest.mark.parametrize("kind,key", [("normal", "access_token"), ("totp", "totp_required"), ("enroll", "totp_setup_required")])
def test_os_success_branches(login_env, monkeypatch, kind, key):
    if kind == "totp": login_env.row["totp_secret"] = "encrypted"
    if kind == "enroll": monkeypatch.setattr(auth._security, "tfa_enrollment_due", lambda row: True)
    r = login_env.client.post("/auth/os-login", json={"username": "alice", "password": "secret"})
    assert r.status_code == 200 and key in r.json()
    assert login_env.update.call_args.args[1] == {"login_failed_count": 0, "login_locked_until": None}


def test_local_login_rejects_os_even_with_valid_hash(login_env, monkeypatch):
    verify = Mock(return_value=True)
    monkeypatch.setattr(auth, "verify_password", verify)
    r = login_env.client.post("/auth/login", json={"username": "alice", "password": "secret"})
    assert r.status_code == 400
    verify.assert_not_called()
    login_env.row["auth_source"] = "local"
    assert login_env.client.post("/auth/login", json={"username": "alice", "password": "secret"}).status_code == 200


def test_pending_token_cannot_reactivate_disabled_user(monkeypatch):
    monkeypatch.setattr(auth, "decode_token", lambda token: {"type": "temp", "totp_pending": True, "sub": "os1"})
    monkeypatch.setattr(users, "get_by_id", lambda uid: {"user_id": uid, "is_active": 0})
    with pytest.raises(HTTPException) as exc: auth._temp_payload("pending")
    assert exc.value.status_code == 403


def test_password_and_invite_guards(monkeypatch):
    row = {"user_id": "os1", "auth_source": "os"}
    monkeypatch.setattr(users, "get_by_id", lambda uid: row)
    write = Mock()
    monkeypatch.setattr(users, "update", write)
    for call in [lambda: svc.reset_password({}, "os1"), lambda: svc.resend_invite({}, "os1"),
                 lambda: old.reset_password("os1", "secret"), lambda: old.update_user("os1", {"password": "hash"})]:
        with pytest.raises(svc.SystemUserError) as exc: call()
        assert (exc.value.status, exc.value.code) == (409, "os_user_no_password")
    with pytest.raises(HTTPException) as exc:
        auth.password_change(None, auth.PasswordChangeRequest(new_password="secret"), row, {})
    assert exc.value.status_code == 409 and exc.value.detail == "os_user_no_password"
    write.assert_not_called()


def test_create_contract():
    assert UserCreate(name="Alice", username="alice", auth_source="os").email is None
    assert UserCreate(name="Alice", email="a@example.org").auth_source == "local"
    for extra in ({"start": "invite"}, {"start": None}, {"password": "secret"}, {"username": None}):
        with pytest.raises(ValidationError):
            UserCreate.model_validate({"name": "Alice", "username": "alice", "auth_source": "os", **extra})
    with pytest.raises(ValidationError): UserCreate(name="Local")


def test_create_os_without_password_and_with_normal_grants(monkeypatch):
    from flowgate.account.identity.auth import os_auth
    monkeypatch.setattr(os_auth, "normalize_username", lambda name: name.lower())
    monkeypatch.setattr(users, "get_by_username", lambda name: None)
    monkeypatch.setattr(users, "get_by_email", lambda email: None)
    monkeypatch.setattr(svc, "_store", lambda: SimpleNamespace(transaction=nullcontext))
    monkeypatch.setattr(svc, "_lock_access", lambda: None)
    monkeypatch.setattr(svc, "_audit", Mock())
    monkeypatch.setattr(svc._ws_db, "get", lambda wid: {"status": "active"})
    created = []
    monkeypatch.setattr(users, "create", lambda row: created.append(row))
    monkeypatch.setattr(svc, "get_user_view", lambda uid: svc._view(created[-1], []))
    role, member = Mock(), Mock()
    monkeypatch.setattr(svc.role_service, "assign_role", role)
    monkeypatch.setattr(svc.workspace_service, "add_user_to_workspace", member)
    password_hash = Mock(side_effect=AssertionError("OS users must not hash a password"))
    monkeypatch.setattr(svc, "hash_password", password_hash)
    result = svc.create_user({"user_id": "admin"}, "Alice Smith", None, None, False, "ws1", auth_source="os", username="ALICE")
    assert set(result) == {"user"}
    assert result["user"]["email"] is None
    assert result["user"]["name"] == "Alice Smith"
    assert result["user"]["username"] == "alice" and result["user"]["auth_source"] == "os"
    assert created[0]["password"] == "!os" and created[0]["first_login_required"] == 0
    assert role.call_args.args[2] == "role_viewer"
    assert member.call_args.args[0] == "ws1"


def test_backend_absence_and_policy(monkeypatch):
    monkeypatch.setattr(system_settings, "get_value", lambda *a: "true")
    monkeypatch.setattr(os_auth.platform, "system", lambda: "Unsupported")
    assert not os_auth.available()
    monkeypatch.setattr(os_auth.platform, "system", lambda: "Windows")
    monkeypatch.setattr(os_auth.importlib, "import_module", Mock(side_effect=ImportError()))
    assert not os_auth.available()
    monkeypatch.setattr(system_settings, "get_value", lambda *a: "false")
    monkeypatch.setattr(os_auth, "_backend", Mock(side_effect=AssertionError()))
    assert not os_auth.available()


def test_windows_normalization_network_and_close(monkeypatch):
    monkeypatch.setattr(os_auth.platform, "system", lambda: "Windows")
    monkeypatch.setattr(os_auth.socket, "gethostname", lambda: "HOST")
    assert os_auth.normalize_username("Alice") == os_auth.normalize_username(".\\ALICE") == "host\\alice"
    assert os_auth.normalize_username("DOMAIN\\Alice") == "domain\\alice"
    token = Mock()
    backend = SimpleNamespace(LogonUser=Mock(return_value=token))
    monkeypatch.setattr(os_auth, "available", lambda: True)
    monkeypatch.setattr(os_auth, "_backend", lambda: backend)
    assert os_auth.authenticate("DOMAIN\\Alice", "secret")
    backend.LogonUser.assert_called_once_with("alice", "domain", "secret", 3, 0)
    token.Close.assert_called_once()
    assert not os_auth.authenticate("Alice", "")


def test_pam_account_check_contract(monkeypatch):
    monkeypatch.setattr(os_auth.platform, "system", lambda: "Linux")
    monkeypatch.setattr(os_auth, "available", lambda: True)
    backend = SimpleNamespace(authenticate=Mock(return_value=False), code=13)
    monkeypatch.setattr(os_auth, "_backend", lambda: backend)
    assert not os_auth.authenticate("alice", "secret")
    backend.authenticate.assert_called_once_with("alice", "secret", service="login", resetcreds=False)
    backend.code = 4
    with pytest.raises(os_auth.Unavailable): os_auth.authenticate("alice", "secret")


def test_additive_migration_keeps_existing_rows():
    schema = Path(__file__).resolve().parents[3] / "sql/migrations/sqlite"
    db = sqlite3.connect(":memory:")
    db.executescript((schema / "001_flowgate_schema.sql").read_text(encoding="utf-8").split("CREATE TABLE IF NOT EXISTS roles")[0])
    db.execute("INSERT INTO users(user_id,username,email,password,created_at,updated_at) VALUES('old','old','old@example.org','hash','now','now')")
    before = db.execute("SELECT * FROM users").fetchone()
    db.executescript((schema / "216_os_users.sql").read_text(encoding="utf-8"))
    after = db.execute("SELECT * FROM users").fetchone()
    assert after[:len(before)] == before and after[-2:] == ("local", None)
    db.close()


# Reuse the existing deploy-SQL SQLite harness for one complete OS session.
from test_auth import api_client, test_db_path


def test_os_create_login_session_and_views(api_client, monkeypatch):
    from flowgate.infra.db.connection import get_store
    from flowgate.account.identity.auth import cache as auth_cache
    auth_cache.invalidate_all_sessions()
    monkeypatch.setattr(os_auth, "available", lambda: True)
    monkeypatch.setattr(os_auth, "authenticate", lambda name, password: password == "os-secret")
    result = svc.create_user({"user_id": "usr_test01"}, "OS Example", None, None, False,
                             auth_source="os", username="os-example")
    row = result["user"]
    uid, name = row["user_id"], row["username"]
    assert row["auth_source"] == "os" and row["email"] is None
    assert users.get_by_id(uid)["password"] == "!os"
    assert get_store()._fetch_one("SELECT role_id FROM user_project_roles WHERE user_id=?", [uid])["role_id"] == "role_viewer"
    denied = api_client.post("/auth/os-login", json={"username": name, "password": "wrong"})
    assert denied.status_code == 400
    logged = api_client.post("/auth/os-login", json={"username": name, "password": "os-secret"})
    assert logged.status_code == 200, logged.text
    token = logged.json()["access_token"]
    headers = {"Authorization": "Bearer " + token}
    me = api_client.get("/auth/me", headers=headers)
    assert me.status_code == 200 and me.json()["auth_source"] == "os"
    assert me.json()["email"] is None
    assert api_client.get("/auth/sessions", headers=headers).json()["sessions"]
    audit = get_store()._fetch_all("SELECT operation FROM rbac_change_audit WHERE target_id=?", [uid])
    assert {r["operation"] for r in audit} >= {"user.create", "auth.os_login.failed", "auth.os_login.success"}
    assert old.get_user(uid)["auth_source"] == "os"
    with pytest.raises(svc.SystemUserError): svc.reset_password({}, uid)
    users.update(uid, {"is_active": 0})
    assert api_client.get("/auth/me", headers=headers).status_code == 401


@pytest.mark.parametrize("kind", ["unknown", "local", "wrong"])
def test_os_invalid_credentials_share_backend_delay(login_env, kind):
    import time
    e = login_env
    if kind == "local": e.row["auth_source"] = "local"
    def delayed(name, password):
        time.sleep(0.02)
        return kind != "wrong"  # Host success still cannot admit an unregistered user.
    e.backend.side_effect = delayed
    started = time.monotonic()
    response = e.client.post("/auth/os-login", json={"username": "missing" if kind == "unknown" else "alice", "password": "secret"})
    assert time.monotonic() - started >= 0.02
    assert response.status_code == 400 and response.json()["detail"] == "invalid_credentials"
    e.backend.assert_called_once_with("missing" if kind == "unknown" else "alice", "secret")
    if kind != "wrong": e.update.assert_not_called()


def test_os_anonymous_failures_do_not_insert_audit(monkeypatch):
    from flowgate.account.identity.rbac import mutation
    write = Mock()
    monkeypatch.setattr(mutation, "audit", write)
    for _ in range(20):
        auth._os_audit(None, "failed")
        auth._os_audit(None, "unavailable")
        auth._os_audit({"user_id": "local1", "auth_source": "local"}, "failed")
    write.assert_not_called()


@pytest.mark.parametrize("kind,status", [("wrong", 400), ("locked", 423), ("provider", 503), ("inactive", 403), ("totp", 200)])
def test_os_audit_failure_preserves_response(login_env, monkeypatch, kind, status):
    from flowgate.infra.db import connection
    from flowgate.account.identity.rbac import mutation
    # The fixture replaces _os_audit; restore the real function captured below.
    monkeypatch.setattr(auth, "_os_audit", _real_os_audit)
    monkeypatch.setattr(connection, "get_store", lambda: object())
    write = Mock(side_effect=RuntimeError("storage unavailable"))
    monkeypatch.setattr(mutation, "audit", write)
    e = login_env
    if kind == "wrong": e.backend.return_value = False
    if kind == "locked": e.row["login_locked_until"] = "2999-01-01T00:00:00+00:00"
    if kind == "provider": e.backend.side_effect = os_auth.Unavailable()
    if kind == "inactive": e.row["is_active"] = 0
    if kind == "totp": e.row["totp_secret"] = "encrypted"
    response = e.client.post("/auth/os-login", json={"username": "alice", "password": "secret"})
    assert response.status_code == status
    write.assert_called_once()
    assert "secret" not in str(write.call_args)


_real_os_audit = auth._os_audit


@pytest.fixture
def create_client():
    from flowgate.account.identity.users import system_users_routes as system_users
    app = FastAPI()
    app.include_router(system_users.router)
    route = next(r for r in app.routes if r.path == "/system/users" and "POST" in r.methods)
    app.dependency_overrides[route.dependant.dependencies[0].call] = lambda: {"user_id": "admin"}
    return TestClient(app)


@pytest.mark.parametrize("email", ["", "   ", "invalid"])
def test_local_email_service_error_shape(create_client, email):
    r = create_client.post("/system/users", json={"name": "Local", "email": email})
    assert r.status_code == 422 and r.json() == {"detail": {"code": "email_invalid"}}


@pytest.mark.parametrize("fields,error_type", [({}, "missing"), ({"email": None}, "string_type")])
def test_local_email_still_required(create_client, fields, error_type):
    r = create_client.post("/system/users", json={"name": "Local", **fields})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "email"]
    assert r.json()["detail"][0]["type"] == error_type


@pytest.mark.parametrize("fields,expected", [({}, "invite"), ({"start": None}, "invite"), ({"start": "invite"}, "invite"), ({"start": "password"}, "password")])
def test_local_start_compatibility(create_client, monkeypatch, fields, expected):
    create = Mock(return_value={"user": {"user_id": "new"}})
    monkeypatch.setattr(svc, "create_user", create)
    r = create_client.post("/system/users", json={"name": "Local", "email": "l@example.org", **fields})
    assert r.status_code == 201
    assert create.call_args.args[3] == expected


@pytest.mark.parametrize("value,expected", [(None, None), ("os-no-email:usr_123", None), ("real@example.org", "real@example.org")])
def test_public_email_marker(value, expected):
    assert users.public_email(value) == expected


def test_workspace_email_marker_views_and_search(api_client):
    from flowgate.account.identity.workspaces import service as ws
    from flowgate.account.identity.repository import workspaces
    from flowgate.account.identity.rbac import role as role_service
    actor = {"user_id": "usr_test01", "is_admin": True}
    owner = svc.create_user(actor, "Owner", None, None, False,
                            auth_source="os", username="marker-owner")["user"]
    candidate = svc.create_user(actor, "Candidate", None, None, False,
                                auth_source="os", username="marker-candidate")["user"]
    real = svc.create_user(actor, "Real", "real-marker@example.org", None, False,
                           auth_source="os", username="marker-real")["user"]
    detail = ws.create_workspace(actor, "Marker workspace", owner["user_id"])
    wid = detail["workspace_id"]
    assert detail["owner"]["email"] is None
    assert next(m for m in detail["members"] if m["user_id"] == owner["user_id"])["email"] is None
    assert workspaces.owners()[wid]["email"] is None
    summary = next(w for w in ws.list_workspaces(actor)["workspaces"] if w["workspace_id"] == wid)
    assert summary["owner"]["email"] is None
    results = ws.list_member_candidates(actor, wid)
    assert next(u for u in results if u["user_id"] == candidate["user_id"])["email"] is None
    assert next(u for u in results if u["user_id"] == real["user_id"])["email"] == "real-marker@example.org"
    assert ws.list_member_candidates(actor, wid, "os-no-email:") == []
    assert ws.list_member_candidates(actor, wid, candidate["user_id"]) == []
    assert [u["user_id"] for u in ws.list_member_candidates(actor, wid, "marker-candidate")] == [candidate["user_id"]]
    assert [u["user_id"] for u in ws.list_member_candidates(actor, wid, "real-marker@example.org")] == [real["user_id"]]
    # Role-member responses also select users.email directly.
    roles = role_service.list_user_roles(candidate["user_id"])
    assert roles
    for role in roles:
        members = role_service.list_project_members(role["project_id"])
        assert next(m for m in members if m["user_id"] == candidate["user_id"])["email"] is None
