"""POST /groups through the access boundary and real workflow RBAC.

Requires the access-boundary branch to be integrated; missing middleware is
an import failure, never a skipped or passing authorization check.
"""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests" / "modules" / "flow_gate"))
from test_rbac_roles_migration_v02test_0090 import (
    fresh, P_ADMIN, VIEWER, DEVELOPER,
)


@pytest.mark.parametrize(
    "person,project_id,expected_status",
    [
        pytest.param(P_ADMIN, "pr1", 201, id="admin-own"),
        pytest.param(VIEWER, "pr1", 403, id="viewer-own"),
        pytest.param(DEVELOPER, "pr1", 403, id="developer-own"),
        pytest.param(P_ADMIN, "pr2", 403, id="admin-other"),
    ],
)
def test_create_boundary_matches_capabilities(fresh, monkeypatch, person, project_id, expected_status):
    from flowgate.account.identity.auth import access_boundary as boundary
    from flowgate.account.identity.auth.middleware import get_current_user
    from flowgate.account.identity.rbac import capabilities
    from flowgate.flow.workflow.pipeline import routes as workflow
    from flowgate.workspace.project.repository import groups

    app = FastAPI()
    app.include_router(workflow.router)
    boundary.annotate_access_routes(app, "")
    app.add_middleware(boundary.AccessBoundaryMiddleware, routes=app.routes, context="")
    identities = []

    def authenticate(raw, **kwargs):
        identities.append(raw)
        return {"user": person}

    # Replace identity acquisition only. Keep middleware, target resolution,
    # access.require/can, capabilities, workflow and group persistence real.
    monkeypatch.setattr(boundary, "authenticate", authenticate)
    app.dependency_overrides[get_current_user] = lambda: person
    allowed = capabilities.project(person, {"project_id": project_id})["actions"][
        "project.group.manage"]["allowed"]
    assert allowed is (expected_status == 201)
    checked = []
    original_require = boundary.access.require

    def observed_require(user, target, permission):
        checked.append((user["user_id"], target, permission))
        return original_require(user, target, permission)

    monkeypatch.setattr(boundary.access, "require", observed_require)
    with TestClient(app) as client:
        response = client.post("/api/v1/groups", json={
            "project_id": project_id, "module": "none", "title": "Boundary group management",
        })
    assert identities == [None]
    assert checked == [(person["user_id"], project_id, boundary.access.READ_PERMISSION)]
    assert response.status_code == expected_status, response.text
    assert (response.status_code == 201) is allowed
    if allowed:
        assert groups.get_by_id(response.json()["group_id"])["project_id"] == project_id
