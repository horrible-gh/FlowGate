"""Flow (group) routes: `GET`/`POST /api/v1/groups`, `PUT /api/v1/groups/{group_id}`, `PUT .../archive` and
`GET .../timeline` (user JWT; `document.read` reads, `project.group.manage` changes). The work base routes are in
test_group_work_base_routes.py."""
import pytest


def callers(api_client, outsider, viewer):
    return {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}


# ── list ──

def test_list_shows_the_flows_of_the_project_with_their_work_base(client, project, flow):
    response = client.get(f"/api/v1/groups?project_id={project['project_id']}")

    assert response.status_code == 200, response.text
    body = response.json()
    row = next(g for g in body["groups"] if g["group_id"] == flow["group_id"])
    assert body["total"] == len(body["groups"]) >= 1
    assert row["work_base_locked"] is False and "effective_work_base_ref" in row


def test_list_filters_by_module(client, project, flow):
    response = client.get(f"/api/v1/groups?project_id={project['project_id']}&module=nowhere")

    assert response.status_code == 200 and response.json() == {"groups": [], "total": 0}


def test_list_needs_the_project(client):
    assert client.get("/api/v1/groups").status_code == 422


def test_list_is_open_to_a_viewer(api_client, viewer, project, flow):
    response = api_client(viewer).get(f"/api/v1/groups?project_id={project['project_id']}")

    assert response.status_code == 200 and flow["group_id"] in [g["group_id"] for g in response.json()["groups"]]


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403)])
def test_list_refuses_who_may_not_read(api_client, outsider, project, who, status):
    caller = api_client() if who == "anonymous" else api_client(outsider)

    response = caller.get(f"/api/v1/groups?project_id={project['project_id']}")

    assert response.status_code == status


# ── create ──

def test_create_makes_a_flow_the_list_shows(client, project):
    created = client.post("/api/v1/groups", json={"project_id": project["project_id"], "title": "Billing rework"})
    listed = client.get(f"/api/v1/groups?project_id={project['project_id']}")

    assert created.status_code == 201, created.text
    assert created.json()["created_at"]
    titles = {g["group_id"]: g["title"] for g in listed.json()["groups"]}
    assert titles[created.json()["group_id"]] == "Billing rework"


def test_create_without_a_title_is_an_input_error(client, project):
    assert client.post("/api/v1/groups", json={"project_id": project["project_id"]}).status_code == 422


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_create_refuses_who_may_not_manage_flows(api_client, outsider, viewer, project, who, status):
    caller = callers(api_client, outsider, viewer)[who]

    response = caller.post("/api/v1/groups", json={"project_id": project["project_id"], "title": "Not made"})

    assert response.status_code == status


# ── update ──

def test_update_changes_title_and_priority(client, project, flow):
    updated = client.put(f"/api/v1/groups/{flow['group_id']}", json={"title": "Renamed", "priority": "high"})
    listed = client.get(f"/api/v1/groups?project_id={project['project_id']}")

    assert updated.status_code == 200, updated.text
    assert updated.json()["group_id"] == flow["group_id"] and updated.json()["updated_at"]
    row = next(g for g in listed.json()["groups"] if g["group_id"] == flow["group_id"])
    assert (row["title"], row["priority"]) == ("Renamed", "high")


def test_update_sets_the_graph_execution_limit(client, flow):
    response = client.put(f"/api/v1/groups/{flow['group_id']}", json={"graph_execution_limit": 3})

    assert response.status_code == 200, response.text
    assert response.json()["graph_execution_limit"] == 3


@pytest.mark.parametrize("limit", [0, -1, "3", 2.5, True], ids=["zero", "negative", "text", "fraction", "bool"])
def test_update_refuses_a_graph_execution_limit_that_is_not_a_positive_integer(client, flow, limit):
    response = client.put(f"/api/v1/groups/{flow['group_id']}", json={"graph_execution_limit": limit})

    assert response.status_code == 422, response.text


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_update_refuses_who_may_not_manage_flows(api_client, outsider, viewer, flow, who, status):
    caller = callers(api_client, outsider, viewer)[who]

    assert caller.put(f"/api/v1/groups/{flow['group_id']}", json={"title": "Taken over"}).status_code == status


def test_update_changes_the_module_the_list_filters_by(client, project, flow):
    updated = client.put(f"/api/v1/groups/{flow['group_id']}", json={"module": "billing"})
    listed = client.get(f"/api/v1/groups?project_id={project['project_id']}&module=billing")

    assert updated.status_code == 200, updated.text
    assert [g["group_id"] for g in listed.json()["groups"]] == [flow["group_id"]]


def test_update_with_a_blank_title_is_refused_and_keeps_the_title(client, project, flow):
    response = client.put(f"/api/v1/groups/{flow['group_id']}", json={"title": "   "})
    listed = client.get(f"/api/v1/groups?project_id={project['project_id']}")

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "title cannot be blank."
    assert next(g for g in listed.json()["groups"] if g["group_id"] == flow["group_id"])["title"] == flow["title"]


def test_update_of_a_flow_that_does_not_exist_is_404(client, project):
    response = client.put(f"/api/v1/groups/{project['project_id']}.none.9999", json={"title": "Nobody"})

    assert response.status_code == 404, response.text
    assert "not found" in response.json()["detail"]


# ── archive ──

def test_archive_marks_the_flow_deleted_once(client, flow):
    first = client.put(f"/api/v1/groups/{flow['group_id']}/archive")
    second = client.put(f"/api/v1/groups/{flow['group_id']}/archive")

    assert first.status_code == 200, first.text
    assert first.json()["group_id"] == flow["group_id"] and first.json()["deleted_at"]
    assert second.status_code == 409 and second.json()["detail"] == "Group already deleted."


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_archive_refuses_who_may_not_manage_flows(api_client, outsider, viewer, project, flow, who, status):
    caller = callers(api_client, outsider, viewer)[who]

    response = caller.put(f"/api/v1/groups/{flow['group_id']}/archive")

    assert response.status_code == status


# ── timeline ──

def test_timeline_lists_the_events_of_the_flow(client, flow):
    response = client.get(f"/api/v1/groups/{flow['group_id']}/timeline")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["group_id"] == flow["group_id"] and body["total"] == len(body["events"])


@pytest.mark.parametrize("limit", [0, 201])
def test_timeline_limit_is_between_1_and_200(client, flow, limit):
    assert client.get(f"/api/v1/groups/{flow['group_id']}/timeline?limit={limit}").status_code == 422


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403)])
def test_timeline_refuses_who_may_not_read(api_client, outsider, flow, who, status):
    caller = api_client() if who == "anonymous" else api_client(outsider)

    assert caller.get(f"/api/v1/groups/{flow['group_id']}/timeline").status_code == status


def test_archive_of_a_flow_that_does_not_exist_is_404(client, project):
    response = client.put(f"/api/v1/groups/{project['project_id']}.none.9999/archive")

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Resource not found"


def test_timeline_of_a_flow_that_does_not_exist_is_404(client, project):
    response = client.get(f"/api/v1/groups/{project['project_id']}.none.9999/timeline")

    assert response.status_code == 404, response.text
    assert "not found" in response.json()["detail"]
