"""Renaming, archiving, restoring and deleting modules."""
import pytest

from testkit import seed


def add_module(client, project_id, name="core", title=None):
    response = client.post(f"/api/v1/projects/{project_id}/modules", json={"name": name, "title": title})
    assert response.status_code == 201, response.text
    return response.json()


def test_patch_module_changes_the_title(client, project):
    pid = project["project_id"]
    add_module(client, pid, name="core")

    response = client.patch(f"/api/v1/projects/{pid}/modules/core", json={"title": " Core team "})

    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Core team" and body["title_changed"] is True and body["identifier_changed"] is False
    assert client.get("/api/v1/modules", params={"project_id": pid}).json()["items"][1]["title"] == "Core team"


def test_patch_module_renames_the_identifier_of_an_empty_module(client, project):
    pid = project["project_id"]
    add_module(client, pid, name="old")

    response = client.patch(f"/api/v1/projects/{pid}/modules/old", json={"name": "fresh"})

    assert response.status_code == 200
    assert response.json()["name"] == "fresh" and response.json()["previous_name"] == "old"
    names = [item["name"] for item in client.get("/api/v1/modules", params={"project_id": pid}).json()["items"]]
    assert "fresh" in names and "old" not in names


@pytest.mark.parametrize("payload, status, code", [
    ({}, 400, "module_patch_empty"),
    ({"title": "   "}, 400, "module_title_required"),
    ({"title": "t" * 101}, 422, "module_title_too_long"),
])
def test_patch_module_with_invalid_input_is_refused(client, project, payload, status, code):
    pid = project["project_id"]
    add_module(client, pid, name="core")

    response = client.patch(f"/api/v1/projects/{pid}/modules/core", json=payload)

    assert response.status_code == status and response.json()["code"] == code


def test_patch_module_with_an_invalid_identifier_is_refused(client, project):
    pid = project["project_id"]
    add_module(client, pid, name="core")

    response = client.patch(f"/api/v1/projects/{pid}/modules/core", json={"name": "Bad Name"})

    assert response.status_code in (400, 422) and response.json()["ok"] is False


@pytest.mark.parametrize("module", ["ghost", "none"])
def test_patch_module_of_an_unknown_module_is_not_found(client, project, module):
    response = client.patch(f"/api/v1/projects/{project['project_id']}/modules/{module}", json={"title": "x"})

    assert response.status_code == 404 and response.json()["code"] == "module_not_found"


def test_archive_and_restore_follow_the_archive_state(client, project):
    pid = project["project_id"]
    add_module(client, pid, name="core")

    archived = client.post(f"/api/v1/projects/{pid}/modules/core/archive")
    again = client.post(f"/api/v1/projects/{pid}/modules/core/archive")
    restored = client.post(f"/api/v1/projects/{pid}/modules/core/restore")
    restored_again = client.post(f"/api/v1/projects/{pid}/modules/core/restore")

    assert archived.status_code == 200 and archived.json()["archived"] is True and archived.json()["archived_at"]
    assert again.status_code == 409 and again.json()["code"] == "already_archived"
    assert restored.status_code == 200 and restored.json()["archived"] is False
    assert restored_again.status_code == 409 and restored_again.json()["code"] == "not_archived"


@pytest.mark.parametrize("module", ["ghost", "none"])
def test_archive_of_an_unknown_module_is_not_found(client, project, module):
    response = client.post(f"/api/v1/projects/{project['project_id']}/modules/{module}/archive")

    assert response.status_code == 404 and response.json()["code"] == "module_not_found"


def test_archive_of_a_module_known_only_through_its_flows_creates_its_row(client, project):
    seed.flows.create_flow(project, module="legacy")
    pid = project["project_id"]

    archived = client.post(f"/api/v1/projects/{pid}/modules/legacy/archive")
    restore_first = client.post(f"/api/v1/projects/{pid}/modules/legacy/restore")

    assert archived.status_code == 200 and archived.json()["archived"] is True
    assert restore_first.status_code == 200 and restore_first.json()["archived"] is False


def test_archive_with_an_invalid_module_name_is_refused(client, project):
    response = client.post(f"/api/v1/projects/{project['project_id']}/modules/Bad Name/archive")

    assert response.status_code == 422


def test_delete_module_removes_an_empty_module(client, project):
    pid = project["project_id"]
    add_module(client, pid, name="core")

    response = client.delete(f"/api/v1/projects/{pid}/modules/core")

    assert response.status_code == 200 and response.json()["deleted"] is True
    assert [i["name"] for i in client.get("/api/v1/modules", params={"project_id": pid}).json()["items"]] == ["none"]


def test_delete_module_with_flows_reports_how_many_remain(client, project):
    pid = project["project_id"]
    add_module(client, pid, name="core")
    seed.flows.create_flow(project, module="core")

    response = client.delete(f"/api/v1/projects/{pid}/modules/core")

    assert response.status_code == 409
    assert response.json()["code"] == "module_not_empty" and response.json()["flow_count"] == 1


@pytest.mark.parametrize("module", ["ghost", "none"])
def test_delete_of_an_unknown_module_is_not_found(client, project, module):
    response = client.delete(f"/api/v1/projects/{project['project_id']}/modules/{module}")

    assert response.status_code == 404 and response.json()["code"] == "module_not_found"


def module_names(client, project_id):
    return [item["name"] for item in client.get("/api/v1/modules", params={"project_id": project_id}).json()["items"]]


def test_patch_module_onto_the_identifier_of_another_module_is_refused(client, project):
    pid = project["project_id"]
    add_module(client, pid, name="alpha")
    add_module(client, pid, name="beta")

    response = client.patch(f"/api/v1/projects/{pid}/modules/alpha", json={"name": "beta"})

    body = response.json()
    assert response.status_code == 409 and body["ok"] is False and body["code"] == "module_identifier_taken"
    assert body["details"]["holder"]["kind"] == "module" and body["details"]["holder"]["module"] == "beta"
    assert body["details"]["holder"]["archived"] is False
    assert {"alpha", "beta"} <= set(module_names(client, pid))


def test_patch_module_onto_the_identifier_of_a_flow_names_that_flow(client, project):
    pid = project["project_id"]
    add_module(client, pid, name="alpha")
    holder = seed.flows.create_flow(project, module="gamma")

    response = client.patch(f"/api/v1/projects/{pid}/modules/alpha", json={"name": "gamma"})

    assert response.status_code == 409 and response.json()["code"] == "module_identifier_taken"
    assert response.json()["details"]["holder"]["kind"] == "group"
    assert response.json()["details"]["holder"]["group_id"] == holder["group_id"]


def test_patch_module_onto_the_identifier_of_an_archived_module_says_so(client, project):
    pid = project["project_id"]
    add_module(client, pid, name="alpha")
    add_module(client, pid, name="beta")
    assert client.post(f"/api/v1/projects/{pid}/modules/beta/archive").status_code == 200

    response = client.patch(f"/api/v1/projects/{pid}/modules/alpha", json={"name": "beta"})

    assert response.status_code == 409 and response.json()["code"] == "module_identifier_taken"
    assert response.json()["details"]["holder"]["archived"] is True
    assert "archived" in response.json()["error_message"]


def test_refused_identifier_change_still_reports_that_the_title_was_saved(client, project):
    pid = project["project_id"]
    add_module(client, pid, name="alpha")
    add_module(client, pid, name="beta")

    response = client.patch(f"/api/v1/projects/{pid}/modules/alpha", json={"title": "Alpha team", "name": "beta"})

    assert response.status_code == 409 and response.json()["code"] == "module_identifier_taken"
    assert response.json()["title_changed"] is True and response.json()["title"] == "Alpha team"
    titles = {item["name"]: item["title"] for item in
              client.get("/api/v1/modules", params={"project_id": pid}).json()["items"]}
    assert titles["alpha"] == "Alpha team"


def test_patch_module_while_work_runs_in_its_flow_is_refused_and_changes_nothing(client, project, busy_module_rename):
    pid = project["project_id"]
    running = seed.flows.create_flow(project, module="live")
    busy = busy_module_rename(running["group_id"])

    response = client.patch(f"/api/v1/projects/{pid}/modules/live", json={"name": "renamed"})

    body = response.json()
    assert response.status_code == 409 and body["ok"] is False and body["code"] == "module_rename_busy"
    assert body["details"] == {"busy": busy}
    assert "live" in module_names(client, pid) and "renamed" not in module_names(client, pid)


@pytest.mark.parametrize("name, code", [
    ("GUI", "module_identifier_uppercase"),
    ("gui.2", "module_identifier_invalid"),
    ("g" * 41, "module_identifier_too_long"),
    ("none", "module_identifier_reserved"),
])
def test_patch_module_with_a_malformed_identifier_names_the_broken_rule(client, project, name, code):
    pid = project["project_id"]
    add_module(client, pid, name="alpha")

    response = client.patch(f"/api/v1/projects/{pid}/modules/alpha", json={"name": name})

    assert response.status_code == 422 and response.json()["ok"] is False and response.json()["code"] == code
    assert "alpha" in module_names(client, pid)


def test_patch_module_with_more_documents_than_the_limit_is_refused(client, admin_user, project, monkeypatch):
    monkeypatch.setenv("FLOWGATE_MODULE_RENAME_MAX_DOCUMENTS", "1")
    pid = project["project_id"]
    big = seed.flows.create_flow(project, module="big")
    seed.documents.create_document(big, admin_user, type_code="T")
    seed.documents.create_document(big, admin_user, type_code="T")

    response = client.patch(f"/api/v1/projects/{pid}/modules/big", json={"name": "bigger"})

    body = response.json()
    assert response.status_code == 409 and body["code"] == "module_rename_too_large"
    assert body["details"] == {"documents": 2, "groups": 1, "limit": 1}
    assert "big" in module_names(client, pid) and "bigger" not in module_names(client, pid)


@pytest.mark.parametrize("module", ["ghost", "none"])
def test_restore_of_an_unknown_module_is_not_found(client, project, module):
    response = client.post(f"/api/v1/projects/{project['project_id']}/modules/{module}/restore")

    assert response.status_code == 404 and response.json()["code"] == "module_not_found"


@pytest.mark.parametrize("method, suffix", [("patch", ""), ("delete", ""), ("post", "/restore")])
def test_module_routes_refuse_a_module_name_that_breaks_the_format(client, project, method, suffix):
    extra = {"json": {"title": "x"}} if method == "patch" else {}

    response = getattr(client, method)(f"/api/v1/projects/{project['project_id']}/modules/Bad Name{suffix}", **extra)

    assert response.status_code == 422
    assert response.json()["ok"] is False and response.json()["http_status"] == 422
