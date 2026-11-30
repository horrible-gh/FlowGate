"""Group write authorization agrees with deployed RBAC and capabilities (F90-27)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_rbac_roles_migration_v02test_0090 import (
    fresh, PEOPLE, P_ADMIN, SYSADMIN,
)


@pytest.mark.parametrize("person", PEOPLE, ids=lambda p: p["user_id"])
@pytest.mark.parametrize("project_id", ["pr1", "pr2"])
def test_create_matches_capabilities(fresh, person, project_id):
    from flowgate.account.identity.auth.middleware import get_current_user
    from flowgate.account.identity.rbac import capabilities
    from flowgate.flow.workflow.pipeline import routes as workflow
    from flowgate.workspace.project.repository import groups

    expected = person is SYSADMIN or (person is P_ADMIN and project_id == "pr1")
    assert capabilities.project(person, {"project_id": project_id})["actions"][
        "project.group.manage"]["allowed"] is expected
    app = FastAPI()
    app.include_router(workflow.router)
    app.dependency_overrides[get_current_user] = lambda: person
    with TestClient(app) as client:
        response = client.post("/api/v1/groups", json={
            "project_id": project_id, "module": "none", "title": "Group RBAC regression"})
    assert response.status_code == (201 if expected else 403), response.text
    if expected:
        assert groups.get_by_id(response.json()["group_id"])["project_id"] == project_id


@pytest.mark.parametrize("person", PEOPLE, ids=lambda p: p["user_id"])
@pytest.mark.parametrize("project_id", ["pr1", "pr2"])
def test_existing_group_writes_use_stored_project(fresh, person, project_id):
    from flowgate.account.identity.auth.middleware import get_current_user
    from flowgate.flow.workflow.pipeline import routes as workflow
    from flowgate.workspace.document.workflow import process as process_service
    from flowgate.workspace.project.repository import groups

    created = process_service.create_group(project_id, "Before", module="none")
    gid = created["group_id"]
    expected = person is SYSADMIN or (person is P_ADMIN and project_id == "pr1")
    app = FastAPI()
    app.include_router(workflow.router)
    app.dependency_overrides[get_current_user] = lambda: person
    with TestClient(app) as client:
        response = client.put(f"/api/v1/groups/{gid}", json={"title": "After", "project_id": "pr1"})
        assert response.status_code == (200 if expected else 403), response.text
        assert groups.get_by_id(gid)["title"] == ("After" if expected else "Before")
        response = client.put(f"/api/v1/groups/{gid}/archive")
        assert response.status_code == (200 if expected else 403), response.text
        assert bool(groups.get_by_id(gid).get("deleted_at")) is expected


@pytest.mark.parametrize("person", PEOPLE, ids=lambda p: p["user_id"])
@pytest.mark.parametrize("project_id", ["pr1", "pr2"])
def test_work_base_authorization_matches_capabilities(fresh, monkeypatch, person, project_id):
    from flowgate.account.identity.auth.middleware import get_current_user
    from flowgate.account.identity.rbac import capabilities, access
    from flowgate.flow.workflow.pipeline import routes as workflow
    from flowgate.workspace.document.workflow import process as process_service
    from flowgate.workspace.project.repository import groups

    gid = process_service.create_group(project_id, "Work base RBAC", module="none")["group_id"]
    before = groups.get_by_id(gid).get("work_base_ref")
    expected = person is SYSADMIN or (person is P_ADMIN and project_id == "pr1")
    assert capabilities.project(person, {"project_id": project_id})["actions"][
        "project.group.manage"]["allowed"] is expected
    readable = access.can(person, project_id, "project.document.read")
    calls = []

    # Isolate Git checkout/provisioning; retain real RBAC, stored target and HTTP parsing.
    def view(group_id):
        calls.append(("view", group_id))
        return {"group_id": group_id, "work_base_ref": before}

    def change(group_id, value, *, expected):
        calls.append(("change", group_id, value, expected))
        return {"group_id": group_id, "work_base_ref": value}

    monkeypatch.setattr(workflow.git_service, "group_work_base_view", view)
    monkeypatch.setattr(workflow.git_service, "change_group_work_base_ref", change)
    app = FastAPI()
    app.include_router(workflow.router)
    app.dependency_overrides[get_current_user] = lambda: person
    with TestClient(app) as client:
        response = client.get(f"/api/v1/groups/{gid}/work-base")
        assert response.status_code == (200 if readable else 403), response.text
        if readable:
            assert response.json()["can_edit"] is expected
        assert calls == ([("view", gid)] if readable else [])
        calls.clear()
        response = client.patch(f"/api/v1/groups/{gid}/work-base", json={
            "work_base_ref": "main", "expected_work_base_ref": before, "project_id": "pr1"})
        assert response.status_code == (200 if expected else 403), response.text
        assert calls == ([("change", gid, "main", before)] if expected else [])
        assert groups.get_by_id(gid).get("work_base_ref") == before


@pytest.mark.parametrize("person", PEOPLE, ids=lambda p: p["user_id"])
@pytest.mark.parametrize("project_id", ["pr1", "pr2"])
def test_close_matches_group_management(fresh, person, project_id):
    from flowgate.account.identity.auth.middleware import get_current_user
    from flowgate.account.identity.rbac import capabilities
    from flowgate.flow.workflow.pipeline import routes as workflow
    from flowgate.workspace.document.workflow import process as process_service
    from flowgate.workspace.project.repository import groups

    gid = process_service.create_group(project_id, "Close RBAC", module="none")["group_id"]
    groups.update(gid, {"status": "approved"})
    expected = person is SYSADMIN or (person is P_ADMIN and project_id == "pr1")
    assert capabilities.project(person, {"project_id": project_id})["actions"][
        "project.group.manage"]["allowed"] is expected
    app = FastAPI()
    app.include_router(workflow.router)
    app.dependency_overrides[get_current_user] = lambda: person
    with TestClient(app) as client:
        response = client.post(f"/api/v1/groups/{gid}/transitions/close", json={})
    assert response.status_code == (200 if expected else 403), response.text
    stored = groups.get_by_id(gid)
    assert stored["status"] == ("closed" if expected else "approved")
    assert bool(stored.get("closed_at")) is expected


def test_group_close_does_not_grant_document_approval():
    from flowgate.flow.workflow.pipeline.transition_rules import get_group_rule, get_doc_rule, check_permission
    permissions = {"project.group.manage"}
    assert check_permission(permissions, get_group_rule("approved", "close").required_permissions)
    assert not check_permission(permissions, get_doc_rule("approved", "close").required_permissions)
    assert not check_permission(permissions, get_doc_rule("open", "approve").required_permissions)
