"""Console routes that save and read a document body."""
import pytest

from testkit import seed


# ── content: PATCH then GET ─────────────────────────────────────────────────

def test_saved_content_is_read_back(client, document):
    saved = client.patch(f"/api/v1/documents/{document['doc_id']}/content", json={"content": "# Plan\n\nBody\n"})

    assert saved.status_code == 200 and saved.json()["content"] == "# Plan\n\nBody\n"
    read = client.get(f"/api/v1/documents/{document['doc_id']}/content")
    assert read.status_code == 200 and read.json() == {"content": "# Plan\n\nBody\n"}
    assert client.get(f"/api/v1/documents/{document['doc_id']}").json()["download_available"] is True


def test_content_rpc_routes_work_like_the_path_routes(client, document):
    saved = client.patch("/api/v1/documents/content", json={"doc_id": document["doc_id"], "content": "text\n"})

    assert saved.status_code == 200
    read = client.get("/api/v1/documents/content", params={"doc_id": document["doc_id"]})
    assert read.json() == {"content": "text\n"}


def test_content_of_a_document_without_a_file_is_not_found(client, document):
    response = client.get(f"/api/v1/documents/{document['doc_id']}/content")

    assert response.status_code == 404
    assert response.json()["reason"] == "file_path_missing"


def test_save_content_without_credentials_is_refused(api_client, document):
    response = api_client().patch(f"/api/v1/documents/{document['doc_id']}/content", json={"content": "x"})

    assert response.status_code == 401


def test_save_content_without_project_membership_is_refused(api_client, outsider, document):
    response = api_client(outsider).patch(f"/api/v1/documents/{document['doc_id']}/content", json={"content": "x"})

    assert response.status_code == 403


def test_save_content_without_a_content_field_is_refused(client, document):
    assert client.patch(f"/api/v1/documents/{document['doc_id']}/content", json={}).status_code == 422


def test_save_content_of_a_missing_document_is_not_found(client, flow):
    response = client.patch(f"/api/v1/documents/{flow['group_id']}.0099-T/content", json={"content": "x"})

    assert response.status_code == 404


@pytest.mark.parametrize("status", ["cancelled", "archived"])
def test_save_content_of_a_terminal_document_is_refused(client, flow, admin_user, status):
    terminal = seed.documents.create_document(flow, admin_user, type_code="N", status=status)

    response = client.patch(f"/api/v1/documents/{terminal['doc_id']}/content", json={"content": "late edit"})

    assert response.status_code == 422
    assert status in response.json()["detail"]


def test_save_content_of_a_work_plan_is_retired(client, flow, admin_user):
    plan = seed.documents.create_document(flow, admin_user, type_code="WP")

    response = client.patch(f"/api/v1/documents/{plan['doc_id']}/content", json={"content": "{}"})

    assert response.status_code == 410
    assert response.json()["detail"]["code"] == "work_plan_retired"


# ── GET /api/v1/documents/{doc_id}/content ──────────────────────────────────

def test_read_content_without_credentials_is_refused(api_client, document, save_body):
    save_body(document, "# Plan\n")

    assert api_client().get(f"/api/v1/documents/{document['doc_id']}/content").status_code == 401


def test_read_content_without_project_membership_is_refused(api_client, outsider, document, save_body):
    save_body(document, "# Plan\n")

    response = api_client(outsider).get(f"/api/v1/documents/{document['doc_id']}/content")

    assert response.status_code == 403 and "content" not in response.json()


def test_read_content_of_a_missing_document_is_not_found(client, flow):
    assert client.get(f"/api/v1/documents/{flow['group_id']}.0099-T/content").status_code == 404
