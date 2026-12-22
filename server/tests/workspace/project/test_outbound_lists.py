"""The paged project, module, Flow and document lists the outbound API serves to AI workers and scripts."""
import pytest

from testkit import seed
from testkit.seed import delivery_gate, flow_workflow, workspace_document_requests


def project_ids(response):
    return [item["project_id"] for item in response.json()["items"]]


def listed_state(client, flow):
    """``(archived, final_approved, discarded)`` of ``flow``, the same in the offset and in the cursor listing."""
    states = []
    for params in ({"offset": 0}, {"before": flow["group_id"]}):
        response = client.get(f"/api/v1/list/projects/{flow['project_id']}/groups", params=params)
        item = next(item for item in response.json()["items"] if item["group_id"] == flow["group_id"])
        assert "status" not in item
        states.append((item["archived"], item["final_approved"], item["discarded"]))
    assert states[0] == states[1]
    return states[0]


def test_every_list_route_refuses_a_caller_without_credentials(api_client, flow):
    guest_client = api_client()
    pid, gid = flow["project_id"], flow["group_id"]

    projects = guest_client.get("/api/v1/list/projects")
    modules = guest_client.get(f"/api/v1/list/projects/{pid}/modules")
    groups = guest_client.get(f"/api/v1/list/projects/{pid}/groups")
    documents = guest_client.get(f"/api/v1/list/groups/{gid}/documents")
    one = guest_client.get(f"/api/v1/list/groups/{gid}")
    types = guest_client.get("/api/v1/list/doc-types")

    assert [r.status_code for r in (projects, modules, groups, documents, one, types)] == [401] * 6


def test_list_projects_returns_readable_active_projects(client, project):
    response = client.get("/api/v1/list/projects")

    assert response.status_code == 200
    item = next(item for item in response.json()["items"] if item["project_id"] == project["project_id"])
    assert item["title"] == project["project_name"] and item["status"] == "active"
    assert response.json()["limit"] == 50 and response.json()["offset"] == 0


def test_list_projects_status_filter_separates_active_from_archived(client, project):
    client.post(f"/api/v1/projects/{project['project_id']}/archive")

    active = client.get("/api/v1/list/projects")
    inactive = client.get("/api/v1/list/projects", params={"status": "inactive"})
    everything = client.get("/api/v1/list/projects", params={"is_active": "all"})

    assert project["project_id"] not in project_ids(active)
    assert project_ids(inactive) == [project["project_id"]]
    assert project["project_id"] in project_ids(everything)


def test_list_projects_hides_projects_the_caller_cannot_read(api_client, outsider, project):
    response = api_client(outsider).get("/api/v1/list/projects")

    assert response.status_code == 200 and response.json()["items"] == []


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}, {"status": "sometimes"}])
def test_list_projects_with_invalid_paging_or_status_is_refused(client, params):
    response = client.get("/api/v1/list/projects", params=params)

    assert response.status_code == 400


def test_list_modules_of_a_project_names_the_modules_of_its_flows(client, project):
    seed.flows.create_flow(project, module="core")
    seed.flows.create_flow(project, module="core")

    response = client.get(f"/api/v1/list/projects/{project['project_id']}/modules")

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert [item["module_id"] for item in response.json()["items"]] == ["core"]


def test_list_modules_of_an_unreadable_project_is_forbidden_and_a_missing_one_not_found(api_client, outsider, project):
    outsider_client = api_client(outsider)

    unreadable = outsider_client.get(f"/api/v1/list/projects/{project['project_id']}/modules")
    missing = outsider_client.get("/api/v1/list/projects/ghost-project/modules")

    assert [unreadable.status_code, missing.status_code] == [403, 404]


def test_list_modules_with_an_out_of_range_limit_is_refused(client, project):
    response = client.get(f"/api/v1/list/projects/{project['project_id']}/modules", params={"limit": 0})

    assert response.status_code == 400


def test_list_groups_of_a_project_pages_by_offset_and_filters(client, project):
    first = seed.flows.create_flow(project, module="core")
    second = seed.flows.create_flow(project, module="other")

    everything = client.get(f"/api/v1/list/projects/{project['project_id']}/groups")
    paged = client.get(f"/api/v1/list/projects/{project['project_id']}/groups", params={"limit": 1, "offset": 1})
    only_core = client.get(f"/api/v1/list/projects/{project['project_id']}/groups", params={"module": "core"})

    assert everything.json()["total"] == 2
    assert {item["group_id"] for item in everything.json()["items"]} == {first["group_id"], second["group_id"]}
    assert len(paged.json()["items"]) == 1 and paged.json()["offset"] == 1
    assert [item["group_id"] for item in only_core.json()["items"]] == [first["group_id"]]


def test_list_groups_of_a_project_pages_by_cursor_newest_first(client, project):
    older = seed.flows.create_flow(project)
    newer = seed.flows.create_flow(project)

    response = client.get(f"/api/v1/list/projects/{project['project_id']}/groups",
                          params={"before": newer["group_id"]})

    assert response.status_code == 200
    assert [item["group_id"] for item in response.json()["items"]] == [newer["group_id"], older["group_id"]]
    assert response.json()["count"] == 2 and response.json()["before"] == newer["group_id"]


def test_list_groups_shows_a_flow_as_archived_until_it_is_restored(client, flow):
    from flowgate.workspace.project.repository import groups

    before = listed_state(client, flow)
    groups.set_archive(flow["group_id"], True, "seed")
    archived = listed_state(client, flow)
    groups.set_archive(flow["group_id"], False, "seed")

    assert [before, archived, listed_state(client, flow)] == [
        (False, False, False), (True, False, False), (False, False, False)]


@pytest.mark.parametrize("stored_module, archived_module", [("core", "core"), ("", "none")])
def test_list_groups_shows_the_flows_of_an_archived_module_as_archived(client, project, stored_module, archived_module):
    from flowgate.workspace.project.repository import groups, module_archive
    flow = seed.flows.create_flow(project, module=archived_module)
    seed.flows.create_flow(project, module=archived_module)
    other = seed.flows.create_flow(project, module="other")
    groups.update(flow["group_id"], {"module": stored_module})

    assert module_archive.set_archive(project["project_id"], archived_module, True, "seed") is None
    archived = [listed_state(client, flow), listed_state(client, other)]
    assert module_archive.set_archive(project["project_id"], archived_module, False, "seed") is None

    assert archived == [(True, False, False), (False, False, False)]
    assert listed_state(client, flow) == (False, False, False)


def test_list_groups_shows_final_approval_and_discard_independently(client, admin_user, project):
    from flowgate.workspace.project.repository import groups
    approved, discarded, everything = [seed.flows.create_flow(project) for _ in range(3)]
    for flow in (approved, everything):
        delivery_gate.root_document(flow, admin_user, review_status="wf_done")
    for flow in (discarded, everything):
        flow_workflow.dispose(flow)
    groups.set_archive(everything["group_id"], True, "seed")

    assert listed_state(client, approved) == (False, True, False)
    assert listed_state(client, discarded) == (False, False, True)
    assert listed_state(client, everything) == (True, True, True)


def test_list_groups_ignores_the_approval_of_a_root_that_is_no_longer_live(client, admin_user, project):
    succeeded, cancelled = seed.flows.create_flow(project), seed.flows.create_flow(project)
    old_root = delivery_gate.root_document(succeeded, admin_user, review_status="wf_done")
    flow_workflow.succeed_root(old_root, delivery_gate.root_document(succeeded, admin_user))
    cancelled_root = delivery_gate.root_document(cancelled, admin_user, review_status="wf_done")
    flow_workflow.set_document_status(cancelled_root, "cancelled")

    assert listed_state(client, succeeded) == (False, False, False)
    assert listed_state(client, cancelled) == (False, False, False)


@pytest.mark.parametrize("status", ["OPEN", "draft", ""])
def test_list_groups_with_a_status_is_refused(client, flow, status):
    url = f"/api/v1/list/projects/{flow['project_id']}/groups"

    by_offset = client.get(url, params={"status": status})
    by_cursor = client.get(url, params={"status": status, "before": flow["group_id"]})

    assert [by_offset.status_code, by_cursor.status_code] == [400, 400]


def test_list_groups_leaves_out_deleted_flows(client, project):
    kept, deleted = seed.flows.create_flow(project), seed.flows.create_flow(project)
    workspace_document_requests.close_flow(deleted, "deleted")
    url = f"/api/v1/list/projects/{project['project_id']}/groups"

    by_offset = client.get(url).json()
    by_cursor = client.get(url, params={"before": deleted["group_id"]}).json()

    assert [item["group_id"] for item in by_offset["items"]] == [kept["group_id"]] and by_offset["total"] == 1
    assert [item["group_id"] for item in by_cursor["items"]] == [kept["group_id"]] and by_cursor["count"] == 1


def test_list_groups_with_an_unknown_cursor_is_not_found(client, project):
    response = client.get(f"/api/v1/list/projects/{project['project_id']}/groups", params={"before": "no.such.group"})

    assert response.status_code == 404 and response.json()["error"] == "not_found"


def test_list_groups_with_a_cursor_and_an_offset_is_refused(client, flow):
    response = client.get(f"/api/v1/list/projects/{flow['project_id']}/groups",
                          params={"before": flow["group_id"], "offset": 0})

    assert response.status_code == 400 and response.json()["error"] == "invalid_params"


def test_list_groups_of_an_unreadable_project_is_forbidden(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.get(f"/api/v1/list/projects/{project['project_id']}/groups")

    assert response.status_code == 403


def test_list_documents_of_a_group_pages_in_sequence_order(client, admin_user, flow):
    seed.documents.create_document(flow, admin_user, type_code="R", seq=1)
    seed.documents.create_document(flow, admin_user, type_code="T", seq=2)

    ascending = client.get(f"/api/v1/list/groups/{flow['group_id']}/documents")
    descending = client.get(f"/api/v1/list/groups/{flow['group_id']}/documents", params={"sort": "seq_desc"})
    only_t = client.get(f"/api/v1/list/groups/{flow['group_id']}/documents", params={"type": "T"})

    assert [item["type"] for item in ascending.json()["items"]] == ["R", "T"]
    assert [item["type"] for item in descending.json()["items"]] == ["T", "R"]
    assert [item["type"] for item in only_t.json()["items"]] == ["T"]
    assert ascending.json()["total"] == 2


def test_list_documents_of_a_group_pages_by_cursor(client, admin_user, flow):
    first = seed.documents.create_document(flow, admin_user, type_code="R", seq=1)
    second = seed.documents.create_document(flow, admin_user, type_code="T", seq=2)

    response = client.get(f"/api/v1/list/groups/{flow['group_id']}/documents", params={"before": second["doc_id"]})

    assert response.status_code == 200
    assert first["doc_id"] in [item["doc_id"] for item in response.json()["items"]]
    assert response.json()["before"] == second["doc_id"]


def test_list_documents_with_an_unknown_cursor_is_not_found(client, flow):
    response = client.get(f"/api/v1/list/groups/{flow['group_id']}/documents", params={"before": "no.such.doc"})

    assert response.status_code == 404


@pytest.mark.parametrize("params", [{"sort": "sideways"}, {"limit": 0}])
def test_list_documents_with_invalid_input_is_refused(client, flow, params):
    response = client.get(f"/api/v1/list/groups/{flow['group_id']}/documents", params=params)

    assert response.status_code == 400
    assert response.json()["ok"] is False and response.json()["http_status"] == 400


def test_list_documents_with_a_cursor_and_an_offset_is_refused(client, admin_user, flow):
    document = seed.documents.create_document(flow, admin_user, type_code="R", seq=1)

    response = client.get(f"/api/v1/list/groups/{flow['group_id']}/documents",
                          params={"before": document["doc_id"], "offset": 0})

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_params"
    assert "simultaneously" in response.json()["message"]


@pytest.mark.parametrize("limit", [0, 201])
def test_list_groups_with_an_out_of_range_limit_is_refused(client, project, limit):
    response = client.get(f"/api/v1/list/projects/{project['project_id']}/groups", params={"limit": limit})

    assert response.status_code == 400
    assert response.json()["ok"] is False and "between 1 and 200" in response.json()["error_message"]


def test_list_groups_of_a_missing_project_is_not_found(client):
    response = client.get("/api/v1/list/projects/ghost-project/groups")

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_list_documents_of_an_unreadable_group_is_forbidden_and_a_missing_one_not_found(api_client, outsider, flow):
    outsider_client = api_client(outsider)

    unreadable = outsider_client.get(f"/api/v1/list/groups/{flow['group_id']}/documents")
    missing = outsider_client.get("/api/v1/list/groups/no.such.group/documents")

    assert [unreadable.status_code, missing.status_code] == [403, 404]
