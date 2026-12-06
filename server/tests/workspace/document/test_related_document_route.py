"""Creating a related document of a document (``POST /api/v1/documents/related``)."""
import pytest

from testkit import seed



def body(flow, target, **changes):
    request = {"project_id": flow["project_id"], "group_id": flow["group_id"], "type_code": "N",
               "title": "Related note", "target_id": target["doc_id"]}
    request.update(changes)
    return request


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


@pytest.fixture
def member_client(api_client, flow):
    member = seed.users.create_user(project_roles=[{"project_id": flow["project_id"], "role_id": "role_developer"}])
    return api_client(member)


def test_related_document_is_created_pending_review_under_its_flow(client, flow, document):
    response = client.post("/api/v1/documents/related", json=body(flow, document))

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["doc_id"].startswith(f"{flow['group_id']}.")
    assert created["data"]["doc_review_status"] == "pending_review"


def test_related_document_by_a_member_of_the_project_is_created(member_client, flow, document):
    response = member_client.post("/api/v1/documents/related", json=body(flow, document))

    assert response.status_code == 201, response.text


@pytest.mark.parametrize("changes,detail", [
    ({"title": "   "}, "Title is required."),
    ({"title": "x" * 101}, "Title must be 100 characters or fewer."),
    ({"group_id": ""}, "group_id is required."),
    ({"target_id": ""}, "target_id is required."),
])
def test_related_document_with_a_missing_title_or_id_is_refused(client, flow, document, changes, detail):
    response = client.post("/api/v1/documents/related", json=body(flow, document, **changes))

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == detail


def test_related_document_of_a_type_outside_the_allowed_set_is_refused(client, flow, document):
    response = client.post("/api/v1/documents/related", json=body(flow, document, type_code="AC"))

    assert response.status_code == 422, response.text
    assert response.json()["detail"].startswith("Disallowed document type: AC")


def test_related_document_into_an_unknown_group_is_not_found(client, flow, document):
    response = client.post("/api/v1/documents/related", json=body(flow, document, group_id="missing-group-0001"))

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Resource not found"


def test_related_document_while_an_ai_run_owns_the_flow_is_locked(client, flow, document, ai_running):
    ai_running()

    response = client.post("/api/v1/documents/related", json=body(flow, document))

    assert response.status_code == 423, response.text
    assert response.json()["error"]["code"] == "GROUP_AI_RUN_LOCKED"


def test_related_document_without_a_session_is_unauthorized(api_client, flow, document):
    assert api_client().post("/api/v1/documents/related", json=body(flow, document)).status_code == 401


def test_related_document_by_a_user_with_no_role_on_the_project_is_forbidden(outsider_client, flow, document):
    assert outsider_client.post("/api/v1/documents/related", json=body(flow, document)).status_code == 403


def test_related_document_naming_a_target_of_another_project_is_refused(member_client, flow, admin_user):
    foreign_flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    foreign = seed.documents.create_document(foreign_flow, admin_user, type_code="T")

    response = member_client.post("/api/v1/documents/related", json=body(flow, foreign))

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "project_id does not match the target document."


def test_related_document_naming_a_target_of_another_flow_is_refused(client, flow, admin_user):
    other_flow = seed.flows.create_flow({"project_id": flow["project_id"]})
    other = seed.documents.create_document(other_flow, admin_user, type_code="T")

    response = client.post("/api/v1/documents/related", json=body(flow, other))

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "group_id does not match the target document."


def test_related_document_naming_a_missing_target_is_not_found(client, flow):
    missing = {"doc_id": f"{flow['group_id']}.T9999"}

    response = client.post("/api/v1/documents/related", json=body(flow, missing))

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == f"Target document not found: {missing['doc_id']}"
