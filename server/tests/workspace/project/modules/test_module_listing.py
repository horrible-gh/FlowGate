"""Reading modules, their Flows, the documents of a Flow and document predecessors."""
import pytest

from testkit import seed
from testkit.seed import delivery_gate, flow_workflow, workspace_document_requests
from testkit.seed import workspace_project as workflows


def add_module(client, project_id, name="core", title=None):
    response = client.post(f"/api/v1/projects/{project_id}/modules", json={"name": name, "title": title})
    assert response.status_code == 201, response.text
    return response.json()


def test_list_modules_of_a_project_always_starts_with_the_all_bucket(client, project):
    add_module(client, project["project_id"], name="core", title="Core team")

    response = client.get("/api/v1/modules", params={"project_id": project["project_id"]})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1 and body["limit"] == 100
    assert [item["name"] for item in body["items"]] == ["none", "core"]
    assert body["items"][1]["title"] == "Core team"


def test_list_modules_without_a_project_shows_only_readable_projects(api_client, client, outsider, project):
    add_module(client, project["project_id"], name="core")

    admin_view = client.get("/api/v1/modules")
    outsider_view = api_client(outsider).get("/api/v1/modules")

    assert "core" in [item["name"] for item in admin_view.json()["items"]]
    assert [item["name"] for item in outsider_view.json()["items"]] == ["none"]


@pytest.mark.parametrize("limit", [0, 201])
def test_list_modules_with_an_out_of_range_limit_is_refused(client, limit):
    response = client.get("/api/v1/modules", params={"limit": limit})

    assert response.status_code == 400


def test_list_modules_of_an_unreadable_project_is_refused(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.get("/api/v1/modules", params={"project_id": project["project_id"]})

    assert response.status_code == 403


def test_list_groups_of_a_module_returns_its_flows_with_the_module_title(client, project):
    add_module(client, project["project_id"], name="core", title="Core team")
    flow = seed.flows.create_flow(project, module="core")
    seed.flows.create_flow(project, module="other")

    response = client.get("/api/v1/modules/core/groups", params={"project_id": project["project_id"]})

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["group_id"] for item in items] == [flow["group_id"]]
    assert items[0]["module_title"] == "Core team" and items[0]["project"] == project["project_id"]


@pytest.mark.parametrize("status", ["OPEN", ""])
def test_list_groups_of_a_module_with_a_status_is_refused(client, project, status):
    response = client.get("/api/v1/modules/core/groups", params={"project_id": project["project_id"],
                                                                 "status": status})

    assert response.status_code == 400


def test_list_groups_of_a_module_shows_the_state_of_each_flow(client, admin_user, project):
    from flowgate.workspace.project.repository import groups
    plain, archived, approved, discarded = [seed.flows.create_flow(project, module="core") for _ in range(4)]
    groups.set_archive(archived["group_id"], True, "seed")
    delivery_gate.root_document(approved, admin_user, review_status="wf_done")
    flow_workflow.dispose(discarded)

    response = client.get("/api/v1/modules/core/groups", params={"project_id": project["project_id"]})

    items = {item["group_id"]: item for item in response.json()["items"]}
    assert all("status" not in item for item in items.values())
    assert {group_id: (item["archived"], item["final_approved"], item["discarded"])
            for group_id, item in items.items()} == {
        plain["group_id"]: (False, False, False), archived["group_id"]: (True, False, False),
        approved["group_id"]: (False, True, False), discarded["group_id"]: (False, False, True)}


def test_list_groups_of_a_module_archived_in_one_project_only(client, admin_user, project):
    from flowgate.workspace.project.repository import module_archive
    archived = seed.flows.create_flow(project, module="core")
    active = seed.flows.create_flow(seed.projects.create_project(admin_user), module="core")
    assert module_archive.set_archive(project["project_id"], "core", True, "seed") is None

    response = client.get("/api/v1/modules/core/groups")

    assert {item["group_id"]: item["archived"] for item in response.json()["items"]} == {
        archived["group_id"]: True, active["group_id"]: False}


def test_list_groups_of_a_module_leaves_out_deleted_flows(client, project):
    kept, deleted = [seed.flows.create_flow(project, module="core") for _ in range(2)]
    workspace_document_requests.close_flow(deleted, "deleted")

    response = client.get("/api/v1/modules/core/groups", params={"project_id": project["project_id"]})

    assert [item["group_id"] for item in response.json()["items"]] == [kept["group_id"]]
    assert response.json()["total"] == 1


@pytest.mark.parametrize("module, params, status", [
    ("Bad Name", {}, 422),
    ("core", {"limit": 0}, 400),
])
def test_list_groups_of_a_module_with_invalid_input_is_refused(client, module, params, status):
    response = client.get(f"/api/v1/modules/{module}/groups", params=params)

    assert response.status_code == status


def test_list_groups_of_a_module_in_an_unreadable_project_is_refused(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.get("/api/v1/modules/core/groups", params={"project_id": project["project_id"]})

    assert response.status_code == 403


def test_list_documents_of_a_group_returns_identifiers_and_filters(client, admin_user, project):
    flow = seed.flows.create_flow(project, module="core")
    seed.documents.create_document(flow, admin_user, type_code="T", seq=1)
    seed.documents.create_document(flow, admin_user, type_code="R", seq=2)

    everything = client.get(f"/api/v1/modules/core/groups/{flow['group_id']}/documents")
    only_t = client.get(f"/api/v1/modules/core/groups/{flow['group_id']}/documents", params={"type": "T"})

    assert everything.status_code == 200 and everything.json()["total"] == 2
    first = everything.json()["items"][0]
    assert first["seq"] == 1 and first["doc_identifier"].endswith("/1/0001-T")
    assert [item["type_code"] for item in only_t.json()["items"]] == ["T"]


def test_list_documents_of_a_missing_group_is_not_found(client):
    response = client.get("/api/v1/modules/core/groups/no.such.group/documents")

    assert response.status_code == 404


def test_list_documents_of_an_unreadable_group_is_refused(api_client, outsider, flow):
    outsider_client = api_client(outsider)

    response = outsider_client.get(f"/api/v1/modules/none/groups/{flow['group_id']}/documents")

    assert response.status_code == 403


def test_list_documents_with_an_out_of_range_limit_is_refused(client, flow):
    response = client.get(f"/api/v1/modules/none/groups/{flow['group_id']}/documents", params={"limit": 500})

    assert response.status_code == 400


def test_predecessors_of_a_document_without_a_sequence_are_empty(client, admin_user, flow):
    document = seed.documents.create_document(flow, admin_user, type_code="T")

    response = client.get(f"/api/v1/documents/{document['doc_id']}/predecessors")

    assert response.status_code == 200
    assert response.json()["predecessor_doc_ids"] == [] and response.json()["predecessors"] == []


def sequence_with_results(flow, admin_user, steps, approved):
    """A requirement whose sequence has one result document per step type in ``steps``; ``approved`` of them first."""
    requirement = seed.documents.create_document(flow, admin_user, type_code="R")
    workflows.add_workflow_sequence(requirement, steps=steps)
    results = []
    for step, type_code in enumerate(steps):
        result = seed.documents.create_document(flow, admin_user, type_code=type_code, title=f"Result {type_code}")
        workflows.record_step_result(requirement, step, result)
        workflows.set_review_status(result, "approved" if step < approved else "wf_in_progress")
        results.append(result)
    return requirement, results


def test_predecessors_are_the_two_latest_results_before_the_current_step(client, admin_user, flow):
    requirement, (design, instruction, report) = sequence_with_results(flow, admin_user, ("D", "T", "TR"), approved=2)

    response = client.get(f"/api/v1/documents/{requirement['doc_id']}/predecessors")

    assert response.status_code == 200
    body = response.json()
    assert body["predecessor_doc_ids"] == [instruction["doc_id"], design["doc_id"]]
    assert report["doc_id"] not in body["predecessor_doc_ids"]
    assert [(item["doc_id"], item["type_code"], item["title"]) for item in body["predecessors"]] == [
        (instruction["doc_id"], "T", "Result T"), (design["doc_id"], "D", "Result D")]


def test_predecessors_limit_keeps_only_the_latest_result(client, admin_user, flow):
    requirement, (design, instruction, _report) = sequence_with_results(flow, admin_user, ("D", "T", "TR"), approved=2)

    response = client.get(f"/api/v1/documents/{requirement['doc_id']}/predecessors", params={"limit": 1})

    assert response.status_code == 200
    assert response.json()["predecessor_doc_ids"] == [instruction["doc_id"]]


def test_predecessors_of_the_second_step_are_the_first_result_only(client, admin_user, flow):
    requirement, (design, _instruction) = sequence_with_results(flow, admin_user, ("D", "T"), approved=1)

    response = client.get(f"/api/v1/documents/{requirement['doc_id']}/predecessors")

    assert response.json()["predecessor_doc_ids"] == [design["doc_id"]]


def test_predecessors_with_an_out_of_range_limit_is_refused(client, admin_user, flow):
    document = seed.documents.create_document(flow, admin_user, type_code="T")

    response = client.get(f"/api/v1/documents/{document['doc_id']}/predecessors", params={"limit": 11})

    assert response.status_code == 400


def test_predecessors_of_an_unreadable_document_are_refused(api_client, admin_user, outsider, flow):
    document = seed.documents.create_document(flow, admin_user, type_code="T")
    outsider_client = api_client(outsider)

    response = outsider_client.get(f"/api/v1/documents/{document['doc_id']}/predecessors")

    assert response.status_code == 403



def test_list_documents_with_a_module_name_that_breaks_the_format_is_refused(client, flow):
    response = client.get(f"/api/v1/modules/Bad Name/groups/{flow['group_id']}/documents")

    assert response.status_code == 422
    assert response.json()["ok"] is False and response.json()["http_status"] == 422
