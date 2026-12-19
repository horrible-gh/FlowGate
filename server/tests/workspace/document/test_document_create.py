"""Console routes that create and list documents."""
import pytest

from testkit import seed

def create_body(flow, seq=7, type_code="N", **fields):
    return {"doc_id": f"{flow['group_id']}.{seq:04d}-{type_code}", "project_id": flow["project_id"],
            "type_code": type_code, "seq": seq, "title": "Release note", "module": flow.get("module") or "none",
            "group_id": flow["group_id"], **fields}


# ── POST /api/v1/documents ──────────────────────────────────────────────────

def test_create_document_returns_the_new_row(client, flow, admin_user):
    response = client.post("/api/v1/documents", json=create_body(flow))

    assert response.status_code == 201
    body = response.json()
    assert body["doc_id"] == f"{flow['group_id']}.0007-N" and body["owner_id"] == admin_user["user_id"]
    assert client.get(f"/api/v1/documents/{body['doc_id']}").json()["title"] == "Release note"


def test_create_document_without_credentials_is_refused(api_client, flow):
    response = api_client().post("/api/v1/documents", json=create_body(flow))

    assert response.status_code == 401


def test_create_document_without_project_membership_is_refused(api_client, flow, outsider):
    response = api_client(outsider).post("/api/v1/documents", json=create_body(flow))

    assert response.status_code == 403


@pytest.mark.parametrize("missing", ["doc_id", "title", "type_code", "seq"])
def test_create_document_with_a_missing_field_is_refused(client, flow, missing):
    body = create_body(flow)
    del body[missing]

    assert client.post("/api/v1/documents", json=body).status_code == 422


def test_create_work_plan_document_is_retired(client, flow):
    response = client.post("/api/v1/documents", json=create_body(flow, type_code="WP"))

    assert response.status_code == 410
    assert response.json()["detail"]["code"] == "work_plan_retired"


def test_inbox_new_work_plan_document_is_retired(client, flow):
    response = client.post("/api/v1/inbox", json={
        "action": "new", "project": flow["project_id"], "module": flow.get("module") or "none",
        "group_name": flow["group_id"], "prev_doc_id": f"{flow['group_id']}.0001-R", "doc_type": "WP", "content": "{}"})

    assert response.status_code == 410
    assert response.json()["error"]["code"] == "work_plan_retired"


def test_create_document_in_an_archived_flow_is_refused(client, flow, admin_user):
    from flowgate.workspace.project.repository import groups

    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    assert client.post("/api/v1/documents", json=create_body(flow)).status_code == 409


# ── GET /api/v1/documents (list) ────────────────────────────────────────────

def test_list_documents_returns_the_flow_documents(client, flow, document):
    response = client.get("/api/v1/documents", params={"project_id": flow["project_id"],
                                                       "group_id": flow["group_id"]})

    assert response.status_code == 200
    assert [row["doc_id"] for row in response.json()] == [document["doc_id"]]


def test_list_documents_filters_by_type(client, flow, document, admin_user):
    seed.documents.create_document(flow, admin_user, type_code="N", title="Other")

    response = client.get("/api/v1/documents", params={"project_id": flow["project_id"], "type_code": "N"})

    assert [row["type_code"] for row in response.json()] == ["N"]


def test_list_documents_without_credentials_is_refused(api_client, flow):
    assert api_client().get("/api/v1/documents", params={"project_id": flow["project_id"]}).status_code == 401


def test_list_documents_without_project_membership_is_refused(api_client, flow, outsider):
    response = api_client(outsider).get("/api/v1/documents", params={"project_id": flow["project_id"]})

    assert response.status_code == 403


@pytest.mark.parametrize("extra", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
def test_list_documents_with_a_bad_page_is_refused(client, flow, extra):
    response = client.get("/api/v1/documents", params={"project_id": flow["project_id"], **extra})

    assert response.status_code == 422


def test_list_documents_without_a_project_is_refused(client):
    assert client.get("/api/v1/documents").status_code == 422


