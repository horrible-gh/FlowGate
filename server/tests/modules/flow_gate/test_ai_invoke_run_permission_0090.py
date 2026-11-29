"""AI invoke mutation authorization, using deployed role grants and real RBAC lookup."""
import os
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("TESTING", "1")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
os.environ.setdefault("ALLOWED_ORIGIN", "http://localhost")
os.environ.setdefault("CONTEXT", "/flowgate")
os.environ.setdefault("DB_TYPE", "sqlite")

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from modules.flow_gate.api.v1 import ai_invoke_routes as routes
from modules.flow_gate.rbac import permission_service as ps

GROUP = "flowgate.v02test.0090"
DOC = GROUP + ".0001-R"
PREFIX = "/api/v1/ai-invoke"
MUTATIONS = [
    ("POST", "/start", {"project": "flowgate", "module": "v02test", "group": "0090", "doc_ref": DOC, "action_scope": "chat"}, "start_run"),
    ("POST", "/start/cancel", {"doc_ref": DOC, "client_request_id": "request-0090"}, "cancel_press"),
    ("POST", "/run-0090/cancel", None, "cancel_run"),
    ("POST", "/run-0090/pause", None, "pause_run"),
    ("POST", "/resume", {"group_id": GROUP}, "resume_chain"),
    ("POST", f"/leases/{GROUP}/release", None, "force_release_group_lease"),
    ("DELETE", f"/paused/{GROUP}", None, "release_paused_chain"),
    ("DELETE", "/runs/run-0090/card", None, "dismiss_review_loop_card"),
]


class Store:
    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE users (user_id TEXT, is_admin INTEGER, is_active INTEGER);
            CREATE TABLE user_project_roles (user_id TEXT, project_id TEXT, role_id TEXT);
            CREATE TABLE role_permissions (role_id TEXT, permission_id TEXT);
            CREATE TABLE permissions (permission_id TEXT);
        """)
        sql = (Path(__file__).resolve().parents[3] / "sql/migrations/sqlite/214_rbac_fixed_roles_grants_versions.sql").read_text()
        grants = re.findall(r"\('(role_[a-z]+)', '(project\.[a-z_.]+)'\)", sql)
        assert grants
        self.db.executemany("INSERT INTO role_permissions VALUES (?, ?)", grants)
        self.db.executemany("INSERT INTO permissions VALUES (?)", [(p,) for p in {p for _, p in grants}])
        for role in ("viewer", "reviewer", "developer", "admin", "outsider", "system"):
            self.db.execute("INSERT INTO users VALUES (?, ?, 1)", (role, int(role == "system")))
            self.db.execute("INSERT INTO user_project_roles VALUES (?, ?, ?)",
                            (role, "elsewhere" if role == "outsider" else "flowgate",
                             "role_admin" if role == "outsider" else "role_" + role))

    def table_exists(self, name):
        return self.db.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None

    def _fetch_one(self, sql, params=()):
        row = self.db.execute(sql, params).fetchone()
        return dict(row) if row else None

    def _fetch_all(self, sql, params=()):
        return [dict(row) for row in self.db.execute(sql, params)]


@pytest.fixture
def env(monkeypatch):
    store = Store()
    ps.clear_all_cache()
    monkeypatch.setattr(ps, "get_store", lambda: store)
    actor = {"_is_user_jwt": True, "issued_to": "viewer", "is_admin": False}
    monkeypatch.setattr(routes, "verify_bearer", lambda request: actor.copy())
    monkeypatch.setattr(routes.db_projects, "get_by_id", lambda pid: {"project_id": pid})
    monkeypatch.setattr(routes, "_operator_facing_api_base", lambda request: "http://test/api/v1")
    monkeypatch.setattr(routes.ai_invoke_service, "restart_max_attempts_choices", lambda *a: [0, 1, 2])
    monkeypatch.setattr(routes.ai_invoke_service, "get_run_detail", lambda rid: {"project_id": "flowgate", "run_id": rid})
    monkeypatch.setattr(routes.ai_invoke_service, "get_active_status", lambda gid: {"group_id": gid})
    monkeypatch.setattr(routes.ai_invoke_service, "list_runs", lambda **kw: {"items": []})
    monkeypatch.setattr(routes.ai_invoke_service, "previous_timeout_handoff", lambda *a: None)
    # These route tests stop at start_run. Chat without client_request_id
    # must not acquire a project cleanup lease, reserve a press, or build a
    # prompt. Fail before any real DB/service side effect if that changes.
    def unexpected_dependency(*args, **kwargs):
        pytest.fail("route authorization test reached an unisolated dependency")

    for name in ("get_active", "acquire", "activate", "release"):
        monkeypatch.setattr(routes.db_project_ai_leases, name, unexpected_dependency)
    for name in ("claim", "complete", "release"):
        monkeypatch.setattr(routes.chat_start_requests, name, unexpected_dependency)
    monkeypatch.setattr(routes.prompt_copy_service, "build_prompt", unexpected_dependency)
    monkeypatch.setattr(routes.token_service, "inspect_for_replay", unexpected_dependency)
    monkeypatch.setattr(routes.invoke_mention_service, "build_conversation_mention", unexpected_dependency)
    from modules.flow_gate.api import token_routes
    monkeypatch.setattr(token_routes, "_build_mention_for_token", unexpected_dependency)
    calls = []
    for name in {entry[3] for entry in MUTATIONS} - {"cancel_press"}:
        def invoke(*args, _name=name, **kwargs):
            calls.append(_name)
            return {"ok": True, "run_id": "run-0090", "status": "cancelling"}
        monkeypatch.setattr(routes.ai_invoke_service, name, invoke)
    def cancel_press(*args):
        calls.append("cancel_press")
        return SimpleNamespace(state=routes.chat_start_requests.CANCELLED, run_id=None)
    monkeypatch.setattr(routes.chat_start_requests, "cancel", cancel_press)
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        yield client, actor, calls
    ps.clear_all_cache()
    store.db.close()


@pytest.mark.parametrize("entry", MUTATIONS, ids=[x[1] for x in MUTATIONS])
@pytest.mark.parametrize("role,allowed", [("viewer", False), ("reviewer", False), ("outsider", False), ("developer", True), ("admin", True), ("system", True)])
def test_mutations_require_execution_permission(env, entry, role, allowed):
    client, actor, calls = env
    actor.update(issued_to=role, is_admin=role == "system")
    method, path, body, operation = entry
    response = client.request(method, PREFIX + path, json=body)
    assert response.status_code == (200 if allowed else 403), response.text
    if allowed:
        assert calls == [operation]
    else:
        assert response.json() == {"code": "permission_denied", "message": "project.run required"}
        assert calls == []


@pytest.mark.parametrize("entry", MUTATIONS, ids=[x[1] for x in MUTATIONS])
def test_worker_token_remains_session_rejected(env, entry):
    client, actor, calls = env
    actor["_is_user_jwt"] = False
    method, path, body, _ = entry
    response = client.request(method, PREFIX + path, json=body)
    assert response.status_code == 403
    assert response.json()["code"] == "user_session_required"
    assert calls == []


@pytest.mark.parametrize("path", ["/run-0090", f"/active?group_id={GROUP}", f"/runs?group_id={GROUP}", f"/rework-hint?group_id={GROUP}&doc_ref={DOC}"])
@pytest.mark.parametrize("role,expected", [("viewer", 200), ("outsider", 403)])
def test_read_routes_keep_document_permission(env, path, role, expected):
    client, actor, calls = env
    actor["issued_to"] = role
    response = client.get(PREFIX + path)
    assert response.status_code == expected, response.text
    if expected == 200 and path.startswith("/rework-hint?"):
        assert response.json() == {"ok": True, "timeout_kind": None}
    assert calls == []


@pytest.mark.parametrize("path", ["/run-0090/cancel", "/run-0090/pause", "/runs/run-0090/card"])
def test_run_controls_use_stored_target(env, monkeypatch, path):
    client, actor, calls = env
    actor["issued_to"] = "developer"
    monkeypatch.setattr(routes.ai_invoke_service, "get_run_detail", lambda rid: {"group_id": "elsewhere.v02test.0090"})
    response = client.request("DELETE" if path.endswith("card") else "POST", PREFIX + path + "?project=flowgate")
    assert response.status_code == 403
    assert calls == []


@pytest.mark.parametrize("path", ["/run-0090/cancel", "/run-0090/pause", "/runs/run-0090/card"])
def test_unknown_run_preserves_404(env, monkeypatch, path):
    client, actor, calls = env
    def missing(rid):
        raise HTTPException(404, {"code": "run_not_found", "message": "Unknown or expired run id."})
    monkeypatch.setattr(routes.ai_invoke_service, "get_run_detail", missing)
    response = client.request("DELETE" if path.endswith("card") else "POST", PREFIX + path)
    assert response.status_code == 404
    assert response.json()["code"] == "run_not_found"
    assert calls == []


@pytest.mark.parametrize("state", ["PENDING", "STARTED"])
@pytest.mark.parametrize("role,expected", [("viewer", 403), ("developer", 200)])
def test_cancel_press_checks_before_registry_and_existing_run(env, monkeypatch, state, role, expected):
    client, actor, calls = env
    actor["issued_to"] = role
    def cancel_press(*args):
        calls.append("cancel_press")
        return SimpleNamespace(state=getattr(routes.chat_start_requests, state), run_id="run-0090")
    monkeypatch.setattr(routes.chat_start_requests, "cancel", cancel_press)
    response = client.post(PREFIX + "/start/cancel", json={"doc_ref": DOC, "client_request_id": "request-0090"})
    assert response.status_code == expected
    assert calls == ([] if expected == 403 else ["cancel_press"] + (["cancel_run"] if state == "STARTED" else []))


def test_base_dirty_start_denied_before_git_inspection(env, monkeypatch):
    client, actor, calls = env
    def inspect(*args):
        pytest.fail("unauthorized start must not inspect Git")
    monkeypatch.setattr(routes.git_service, "project_git_status", inspect)
    response = client.post(PREFIX + "/start", json={"project": "flowgate", "action_scope": "resolve_base_dirty"})
    assert response.status_code == 403
    assert response.json()["code"] == "permission_denied"
    assert calls == []
