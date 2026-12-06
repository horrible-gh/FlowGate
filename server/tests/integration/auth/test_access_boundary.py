"""Exercise the registered HTTP surface before handlers and validation run."""
from datetime import timedelta
import json
import re

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from flowgate.account.identity.auth import access_boundary as boundary

pytestmark = pytest.mark.area("platform.auth")


@pytest.fixture
def security_env(migrated_sqlite_db, monkeypatch):
    from sqloader.sqlite3 import SQLiteWrapper
    from flowgate.infra.db import connection
    from flowgate.workspace.project.repository import groups
    from flowgate.workspace.document.repository import documents
    from flowgate.account.identity.auth import cache as auth_cache, jwt_service
    from flowgate.account.identity.rbac import permission as ps, role as role_service
    import os
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER_ID", os.environ.get("FLOWGATE_AGENT_PEPPER_ID", "primary"))
    from app import app
    store = object.__new__(connection.FlowGateStore)
    store._db = SQLiteWrapper(migrated_sqlite_db("access_boundary.db"))
    store._sq = None
    monkeypatch.setattr(connection, "STORE", store)
    auth_cache.invalidate_everything()
    ps.clear_all_cache()
    now = connection.now_iso()
    for pid in ("access-own", "access-other"):
        store._execute("INSERT INTO projects(project_id,project_name,is_active,created_at,updated_at) VALUES(?,?,1,?,?)", [pid,pid,now,now])
    for uid, admin in (("access-viewer", 0), ("access-admin", 1)):
        store._execute("INSERT INTO users(user_id,username,email,password,is_active,is_admin,created_at,updated_at) VALUES(?,?,?,?,1,?,?,?)", [uid,uid,uid+"@example.test","unused",admin,now,now])
    store._execute("INSERT OR REPLACE INTO rbac_migrations(migration_id,status,attempt,started_at,updated_at) VALUES(?,'completed',1,?,?)", [ps.MIGRATION_ID,now,now])
    role_service.assign_role("access-viewer", "access-own", "role_viewer")
    ps.clear_all_cache()
    monkeypatch.setattr(groups, "get_by_id", lambda gid: {"group_id": gid, "project_id": "access-other"} if gid == "access-group" else None)
    monkeypatch.setattr(documents, "get_by_id", lambda did: {"doc_id": did, "group_id": "access-group", "project_id": "access-other"} if did == "access-document" else None)
    tokens = {uid: jwt_service.create_access_token(uid,uid,[])[0] for uid in ("access-viewer","access-admin")}
    tokens["expired"] = jwt_service.create_access_token("access-viewer","access-viewer",[],expires_delta=timedelta(seconds=-1))[0]
    yield app, TestClient(app), tokens
    auth_cache.invalidate_everything()
    ps.clear_all_cache()


def route_url(route):
    def replace(match):
        name = match.group(1)
        kind = boundary.TARGETS.get(name)
        return {"project":"access-other", "group":"access-group", "document":"access-document"}.get(kind, "1")
    return re.sub(r"\{([^}]+)\}", replace, route.path_format)


def test_entire_registered_surface_rejects_anonymous_and_bad_tokens(security_env):
    app, client, tokens = security_env
    failures = []
    checked = 0
    public = 0
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method, policy in route.access_policies.items():
            if policy == "public":
                public += 1
                continue
            checked += 1
            for label, raw in (("anonymous", None), ("invalid", "invalid.jwt.signature"), ("expired", tokens["expired"])):
                headers = {"Authorization":"Bearer "+raw} if raw else {}
                response = client.request(method, route_url(route), headers=headers, json={})
                if response.status_code != 401:
                    failures.append((method, route.path_format, label, response.status_code))
    print(f"ACCESS-SWEEP protected={checked} public={public} anonymous_or_invalid_open={len(failures)}")
    assert checked > 600
    assert not failures, failures


def test_every_direct_project_route_rejects_other_project_viewer(security_env):
    app, client, tokens = security_env
    checked = 0
    failures = []
    headers = {"Authorization":"Bearer "+tokens["access-viewer"]}
    # Prove the caller actually has a role in its own project.
    assert boundary.access.can({"user_id":"access-viewer"}, "access-own", "project.document.read")
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method, policy in route.access_policies.items():
            if not policy.startswith("project:"):
                continue
            checked += 1
            response = client.request(method, route_url(route), headers=headers, json={})
            if response.status_code != 403:
                failures.append((method, route.path_format, response.status_code, response.text[:100]))
    print(f"ACCESS-SWEEP project_routes={checked} cross_project_open={len(failures)}")
    assert checked > 300
    assert not failures, failures


def test_unknown_method_or_route_prevents_startup():
    app = FastAPI()
    app.add_api_route("/new-unclassified", lambda: {}, methods=["GET"])
    with pytest.raises(RuntimeError, match="Unclassified access routes"):
        boundary.annotate_access_routes(app, "/flowgate")


def test_source_reads_and_writes_require_permission_before_file_access(security_env):
    _, client, tokens = security_env
    base = "/flowgate/api/v1/projects/access-own/files/src-content?path=missing.txt"
    headers = {"Authorization":"Bearer "+tokens["access-viewer"]}
    # Viewer has read access but cannot save source; neither response depends on file existence.
    assert client.patch(base, headers=headers, json={"content":"bad"}).status_code == 403
    for method in ("GET", "HEAD", "PATCH"):
        assert client.request(method, base, json={"content":"bad"}).status_code == 401
    assert client.get("/api/files/content?path=secret").status_code == 404


def test_mismatched_group_cannot_be_hidden_by_project_parameter(security_env):
    _, client, tokens = security_env
    url = "/flowgate/api/v1/projects/access-own/files/src-content?path=missing&group_id=access-group"
    assert client.get(url, headers={"Authorization":"Bearer "+tokens["access-admin"]}).status_code == 403


def test_worker_replay_is_limited_to_turn_submission(monkeypatch):
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.ai.source import auth_outbound
    calls = []
    token = {"issued_to":"owner", "project":"access-own"}
    monkeypatch.setattr(token_service, "verify", lambda raw: calls.append("verify") or token)
    monkeypatch.setattr(token_service, "inspect_for_replay", lambda raw: calls.append("replay") or token)
    monkeypatch.setattr(auth_outbound, "_load_active_user", lambda uid: {"user_id":uid,"is_active":1,"is_admin":1})
    boundary.authenticate("worker", replay=False)
    boundary.authenticate("worker", replay=True)
    assert calls == ["verify", "replay"]

def test_signed_in_viewer_can_read_own_source_and_profile(security_env, monkeypatch, tmp_path):
    _, client, tokens = security_env
    from flowgate.infra.storage import paths
    monkeypatch.setattr(paths, "src_root", lambda *args: tmp_path)
    (tmp_path / "visible.txt").write_text("visible", encoding="utf-8")
    headers = {"Authorization": "Bearer " + tokens["access-viewer"]}
    response = client.get("/flowgate/api/v1/projects/access-own/files/src-content?path=visible.txt", headers=headers)
    assert response.status_code == 200, response.text
    assert response.text == "visible"
    assert client.head("/flowgate/api/v1/projects/access-own/files/src-content?path=visible.txt", headers=headers).status_code == 200
    assert client.get("/flowgate/auth/me", headers=headers).status_code == 200


def test_query_and_json_targets_cannot_bypass_project_access(security_env):
    _, client, tokens = security_env
    headers = {"Authorization": "Bearer " + tokens["access-viewer"]}
    assert client.get("/flowgate/api/v1/documents/content?doc_id=access-document", headers=headers).status_code == 403
    assert client.patch("/flowgate/api/v1/documents/content", json={"doc_id":"access-document","content":"bad"}, headers=headers).status_code == 403


def test_body_target_cannot_hide_behind_content_type(security_env):
    # FastAPI parses a body as JSON without Content-Type and for application/*+json;
    # the boundary must read the same bodies, or a body doc_id skips project access.
    _, client, tokens = security_env
    body = json.dumps({"doc_id": "access-document", "doc_class": "B", "items": []}).encode()
    failures = []
    for method, path in (("POST", "/flowgate/api/v1/workflow/decide"),
                         ("POST", "/flowgate/api/v1/workflow/advance"),
                         ("PATCH", "/flowgate/api/v1/workflow/sequence")):
        for content_type in (None, "application/merge-patch+json", "Application/JSON", "application/json ; charset=utf-8"):
            headers = {"Authorization": "Bearer " + tokens["access-viewer"]}
            if content_type:
                headers["Content-Type"] = content_type
            response = client.request(method, path, content=body, headers=headers)
            if response.status_code != 403:
                failures.append((method, path, content_type, response.status_code, response.text[:100]))
    assert not failures, failures


def test_boundary_reads_the_bodies_fastapi_parses_as_json():
    for value in (None, "", "application/json", "application/json; charset=utf-8", "APPLICATION/JSON",
                  "application/merge-patch+json", "application/vnd.api+json"):
        assert boundary.fastapi_reads_json(value), value
    for value in ("multipart/form-data; boundary=x", "application/x-www-form-urlencoded",
                  "text/plain", "text/json", "application/octet-stream"):
        assert not boundary.fastapi_reads_json(value), value

def test_snapshot_list_filters_in_sql_and_detail_checks_stored_owner(security_env):
    _, client, tokens = security_env
    from flowgate.ai.source.repository import snapshot_requests as snapshots
    from flowgate.infra.db.connection import get_store
    for pid in ("access-own", "access-other"):
        sid = pid + "-snapshot"
        snapshots.create({"snapshot_id":sid,"project_id":pid,"group_id":"access-group",
                          "run_id":"run","token_id":"token","provider_id":"provider",
                          "reason":"test","scope":"single_file","requested_paths":["x"],
                          "purpose":"test","source_kind":"current_worktree"})
        get_store()._execute("UPDATE snapshot_requests SET status='created' WHERE snapshot_id=?", [sid])
    headers = {"Authorization":"Bearer " + tokens["access-viewer"]}
    response = client.get("/flowgate/api/v1/snapshots/active", headers=headers)
    assert response.status_code == 200, response.text
    assert [r["snapshot_id"] for r in response.json()["requests"]] == ["access-own-snapshot"]
    for method, suffix in (("GET",""),("POST","/cleanup")):
        response = client.request(method, "/flowgate/api/v1/snapshots/access-other-snapshot" + suffix, headers=headers)
        assert response.status_code == 403, response.text
