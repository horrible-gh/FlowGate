"""Document search, the document type list and the single Flow lookup of the outbound API."""
import pytest

from testkit import seed
from testkit.seed import delivery_gate, flow_workflow, workspace_project


def test_search_routes_refuse_a_caller_without_credentials(api_client):
    guest_client = api_client()

    titles = guest_client.get("/api/v1/search/documents", params={"q": "budget"})
    content = guest_client.get("/api/v1/search/documents/content", params={"q": "budget"})

    assert [titles.status_code, content.status_code] == [401, 401]


def test_search_finds_a_document_by_a_word_of_its_title(client, admin_user, flow):
    document = seed.documents.create_document(flow, admin_user, type_code="T", title="Quarterly budget review")
    seed.documents.create_document(flow, admin_user, type_code="T", title="Unrelated onboarding notes")

    response = client.get("/api/v1/search/documents", params={"q": "budget"})

    assert response.status_code == 200
    assert [item["doc_id"] for item in response.json()["items"]] == [document["doc_id"]]
    item = response.json()["items"][0]
    assert item["group_id"] == flow["group_id"] and item["group_title"] == flow["title"]
    assert response.json()["total"] == 1 and response.json()["query"] == "budget"


def test_search_filters_by_project_and_type(client, admin_user, project, flow):
    other_flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    seed.documents.create_document(flow, admin_user, type_code="T", title="Budget instruction")
    seed.documents.create_document(flow, admin_user, type_code="R", title="Budget request")
    seed.documents.create_document(other_flow, admin_user, type_code="T", title="Budget elsewhere")

    in_project = client.get("/api/v1/search/documents", params={"q": "budget", "project": project["project_id"]})
    only_requests = client.get("/api/v1/search/documents", params={"q": "budget", "type": "R"})

    assert in_project.json()["total"] == 2
    assert {item["project_id"] for item in in_project.json()["items"]} == {project["project_id"]}
    assert {item["type"] for item in only_requests.json()["items"]} == {"R"}


def test_search_only_returns_documents_of_readable_projects(api_client, admin_user, outsider, flow):
    seed.documents.create_document(flow, admin_user, type_code="T", title="Confidential budget")

    response = api_client(outsider).get("/api/v1/search/documents", params={"q": "budget"})

    assert response.status_code == 200 and response.json()["items"] == []


@pytest.mark.parametrize("params", [{"q": ""}, {"q": "   "}, {"q": "x", "limit": 0}, {"q": "x", "offset": -1}])
def test_search_with_invalid_input_is_refused(client, params):
    response = client.get("/api/v1/search/documents", params=params)

    assert response.status_code == 400


def test_search_in_an_unreadable_project_is_forbidden(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.get("/api/v1/search/documents", params={"q": "x", "project": project["project_id"]})

    assert response.status_code == 403


def test_content_search_answers_with_the_content_scope(client, flow):
    response = client.get("/api/v1/search/documents/content", params={"q": "nothing stored yet"})

    assert response.status_code == 200
    body = response.json()
    assert body["scope"] == "content" and body["items"] == [] and body["next_cursor"] is None


@pytest.mark.parametrize("params", [
    {"q": ""},
    {"q": "x", "limit": 0},
    {"q": "x", "offset": -1},
    {"q": "x", "doc_id": " "},
    {"q": "x", "group_id": " "},
    {"q": "x", "sort": "sideways"},
    {"q": "x", "cursor": "abc"},
])
def test_content_search_with_invalid_input_is_refused(client, params):
    response = client.get("/api/v1/search/documents/content", params=params)

    assert response.status_code == 400


def test_content_search_in_an_unreadable_project_is_forbidden(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.get("/api/v1/search/documents/content",
                                   params={"q": "x", "project": project["project_id"]})

    assert response.status_code == 403


def test_doc_types_lists_the_active_types_with_their_prefix(client):
    response = client.get("/api/v1/list/doc-types")

    assert response.status_code == 200
    assert response.json()["total"] > 0
    assert {"prefix", "name", "category", "is_active"} <= set(response.json()["items"][0])


def test_doc_types_with_an_out_of_range_limit_is_refused(client):
    response = client.get("/api/v1/list/doc-types", params={"limit": 201})

    assert response.status_code == 400


def test_group_lookup_returns_the_flow_and_its_document_count(client, admin_user, flow):
    seed.documents.create_document(flow, admin_user, type_code="T")

    response = client.get(f"/api/v1/list/groups/{flow['group_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["group_id"] == flow["group_id"] and body["title"] == flow["title"]
    assert body["document_count"] == 1 and body["flow_ref"] and body["flow_name"]
    assert "requested_id" not in body
    assert "status" not in body and {"parent_id", "closed_at"} <= set(body)
    assert (body["archived"], body["final_approved"], body["discarded"]) == (False, False, False)


def test_group_lookup_shows_the_state_of_the_flow(client, admin_user, flow):
    from flowgate.workspace.project.repository import groups
    url = f"/api/v1/list/groups/{flow['group_id']}"

    groups.set_archive(flow["group_id"], True, "seed")
    archived = client.get(url).json()
    groups.set_archive(flow["group_id"], False, "seed")
    delivery_gate.root_document(flow, admin_user, review_status="wf_done")
    approved = client.get(url).json()
    flow_workflow.dispose(flow)
    discarded = client.get(url).json()

    assert [(body["archived"], body["final_approved"], body["discarded"]) for body in (archived, approved, discarded)] == [
        (True, False, False), (False, True, False), (False, True, True)]


def test_group_lookup_of_an_unreadable_group_is_forbidden_and_a_missing_one_not_found(api_client, outsider, flow):
    outsider_client = api_client(outsider)

    unreadable = outsider_client.get(f"/api/v1/list/groups/{flow['group_id']}")
    missing = outsider_client.get("/api/v1/list/groups/no.such.group")

    assert [unreadable.status_code, missing.status_code] == [403, 404]


def test_content_search_with_both_a_document_and_a_group_scope_is_refused(client, admin_user, flow):
    document = seed.documents.create_document(flow, admin_user, type_code="T")

    response = client.get("/api/v1/search/documents/content",
                          params={"q": "x", "doc_id": document["doc_id"], "group_id": flow["group_id"]})

    assert response.status_code == 400


@pytest.mark.parametrize("sort", ["asc", "desc"])
def test_content_search_pages_the_turns_of_one_conversation_with_a_cursor(client, admin_user, flow, sort):
    chat = seed.conversations.create_conversation(flow, admin_user)
    numbers = workspace_project.add_searchable_turns(chat["doc_id"], 20, marker="cursormarker")
    url = "/api/v1/search/documents/content"
    params = {"q": "cursormarker", "doc_id": chat["doc_id"], "sort": sort, "limit": 7, "include_matches": "false"}

    pages, cursor = [], None
    while len(pages) < 5:
        response = client.get(url, params={**params, **({"cursor": cursor} if cursor else {})})
        assert response.status_code == 200, response.text
        pages.append(response.json())
        cursor = response.json()["next_cursor"]
        if cursor is None:
            break

    expected = sorted(numbers, reverse=sort == "desc")
    assert [[item["seq"] for item in page["items"]] for page in pages] == [expected[:7], expected[7:14], expected[14:]]
    assert [page["next_cursor"] is not None for page in pages] == [True, True, False]
    assert all(page["doc_id"] == chat["doc_id"] and page["turn_total"] == len(page["items"]) for page in pages)
    assert all(item["snippet"].startswith("cursormarker number") for page in pages for item in page["items"])


def test_content_search_cursor_of_another_search_is_refused(client, admin_user, flow):
    chat = seed.conversations.create_conversation(flow, admin_user)
    workspace_project.add_searchable_turns(chat["doc_id"], 3, marker="cursormarker")
    url = "/api/v1/search/documents/content"
    params = {"q": "cursormarker", "doc_id": chat["doc_id"], "limit": 1, "include_matches": "false"}
    cursor = client.get(url, params=params).json()["next_cursor"]
    assert cursor

    other_query = client.get(url, params={**params, "q": "othermarker", "cursor": cursor})
    other_order = client.get(url, params={**params, "sort": "asc", "cursor": cursor})

    assert [other_query.status_code, other_order.status_code] == [400, 400]
