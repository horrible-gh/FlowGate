"""Worker-facing document reads: one document, its path, review history and the Markdown download."""
import pytest

from testkit import seed

BODY = "# Plan\n\nIntro text\n"


@pytest.fixture
def other_flow_document(document, admin_user):
    other = seed.flows.create_flow({"project_id": document["project_id"]})
    return seed.documents.create_document(other, admin_user, type_code="N", title="Elsewhere")


def test_get_document_returns_body_and_metadata(client, document, save_body):
    save_body(document, BODY)

    response = client.get(f"/api/v1/document/{document['doc_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["doc_id"] == document["doc_id"] and body["type"] == "T"
    assert body["content"] == BODY and body["content_state"] == "readable"
    assert body["attachments"] == [] and body["ai_review"] is None and body["card_ref"] is None
    assert body["download_available"] is True


def test_get_document_with_its_own_worker_token_succeeds(worker_client, document):
    response = worker_client.get(f"/api/v1/document/{document['doc_id']}")

    assert response.status_code == 200 and response.json()["doc_id"] == document["doc_id"]


def test_get_sibling_document_of_the_same_flow_with_a_worker_token_succeeds(worker_client, flow, admin_user):
    sibling = seed.documents.create_document(flow, admin_user, type_code="N", title="Sibling")

    assert worker_client.get(f"/api/v1/document/{sibling['doc_id']}").status_code == 200


def test_get_document_of_another_flow_with_a_worker_token_is_refused(worker_client, other_flow_document):
    response = worker_client.get(f"/api/v1/document/{other_flow_document['doc_id']}")

    assert response.status_code == 403
    assert "not scoped" in response.json()["error_message"]


def test_get_document_by_query_matches_the_path_route(client, document):
    response = client.get("/api/v1/document", params={"doc_id": document["doc_id"]})

    assert response.status_code == 200 and response.json()["doc_id"] == document["doc_id"]


def test_get_document_by_query_without_credentials_is_refused(api_client, document):
    assert api_client().get("/api/v1/document", params={"doc_id": document["doc_id"]}).status_code == 401


def test_get_document_by_query_without_project_membership_is_refused(api_client, outsider, document):
    response = api_client(outsider).get("/api/v1/document", params={"doc_id": document["doc_id"]})

    assert response.status_code == 403


def test_get_document_by_query_of_a_missing_document_is_not_found(client, flow):
    assert client.get("/api/v1/document", params={"doc_id": f"{flow['group_id']}.0099-T"}).status_code == 404


def test_get_document_by_query_without_doc_id_is_refused(client):
    response = client.get("/api/v1/document")

    assert response.status_code == 422 and "doc_id" in response.text


@pytest.mark.parametrize("suffix", ["", "/path", "/reviews", "/download", "/relations", "/attachments"])
def test_document_reads_without_credentials_are_refused(api_client, document, suffix):
    response = api_client().get(f"/api/v1/document/{document['doc_id']}{suffix}")

    assert response.status_code == 401


@pytest.mark.parametrize("suffix", ["", "/path", "/reviews", "/download", "/relations", "/attachments"])
def test_document_reads_without_project_membership_are_refused(api_client, outsider, document, suffix):
    response = api_client(outsider).get(f"/api/v1/document/{document['doc_id']}{suffix}")

    assert response.status_code == 403


@pytest.mark.parametrize("suffix", ["", "/path", "/reviews", "/download", "/relations", "/attachments"])
def test_document_reads_with_a_malformed_id_are_hidden_as_not_found(client, suffix):
    response = client.get(f"/api/v1/document/not-a-document{suffix}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


@pytest.mark.parametrize("suffix", ["", "/path", "/reviews", "/download", "/relations", "/attachments"])
def test_document_reads_of_a_missing_document_are_not_found(client, flow, suffix):
    response = client.get(f"/api/v1/document/{flow['group_id']}.0099-T{suffix}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_document_path_names_the_stored_file(client, document, save_body):
    save_body(document, BODY)

    body = client.get(f"/api/v1/document/{document['doc_id']}/path").json()

    assert body["ok"] is True and body["branch"] == "main" and body["stored_path"].endswith(".md")


def test_document_path_of_a_document_without_a_file_is_null(client, document):
    body = client.get(f"/api/v1/document/{document['doc_id']}/path").json()

    assert body["stored_path"] is None


def test_document_path_by_query_names_the_stored_file(client, document, save_body):
    save_body(document, BODY)

    response = client.get("/api/v1/document/path", params={"doc_id": document["doc_id"]})

    assert response.status_code == 200 and response.json()["stored_path"].endswith(".md")


def test_document_path_by_query_without_credentials_is_refused(api_client, document):
    assert api_client().get("/api/v1/document/path", params={"doc_id": document["doc_id"]}).status_code == 401


def test_document_path_by_query_without_project_membership_is_refused(api_client, outsider, document):
    response = api_client(outsider).get("/api/v1/document/path", params={"doc_id": document["doc_id"]})

    assert response.status_code == 403


def test_document_path_by_query_of_a_missing_document_is_not_found(client, flow):
    assert client.get("/api/v1/document/path", params={"doc_id": f"{flow['group_id']}.0099-T"}).status_code == 404


def test_document_path_by_query_without_doc_id_is_refused(client):
    response = client.get("/api/v1/document/path")

    assert response.status_code == 422 and "doc_id" in response.text


def test_reviews_of_a_document_without_reviews_are_empty(client, document):
    body = client.get(f"/api/v1/document/{document['doc_id']}/reviews").json()

    assert body["ok"] is True and body["ai_review"] is None and body["ai_review_history"] == []


def test_download_returns_the_markdown_file(client, document, save_body):
    save_body(document, BODY)

    response = client.get(f"/api/v1/document/{document['doc_id']}/download")

    assert response.status_code == 200
    assert response.content == BODY.encode()
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.headers["content-disposition"] == f'attachment; filename="{document["doc_id"]}.md"'


def test_download_of_a_document_without_a_file_is_not_found(client, document):
    response = client.get(f"/api/v1/document/{document['doc_id']}/download")

    assert response.status_code == 404
    assert "no readable Markdown" in response.json()["error_message"]


# ── path-style routes ───────────────────────────────────────────────────────

@pytest.fixture
def legacy_document(flow, admin_user):
    return seed.documents.create_document(
        flow, admin_user, type_code="N", seq=1, title="Legacy",
        doc_id=f"{flow['project_id']}-__ALL__-0001-N0001")


def test_get_document_by_path_returns_the_document(client, flow, legacy_document):
    response = client.get(f"/api/v1/document/{flow['project_id']}/branches/main/__ALL__/0001/N0001")

    assert response.status_code == 200
    assert response.json()["doc_id"] == legacy_document["doc_id"] and response.json()["title"] == "Legacy"


def test_get_document_by_the_branchless_path_returns_the_document(client, flow, legacy_document):
    response = client.get(f"/api/v1/document/{flow['project_id']}/__ALL__/0001/N0001")

    assert response.status_code == 200 and response.json()["doc_id"] == legacy_document["doc_id"]


def test_get_document_by_path_without_credentials_is_refused(api_client, flow, legacy_document):
    response = api_client().get(f"/api/v1/document/{flow['project_id']}/branches/main/__ALL__/0001/N0001")

    assert response.status_code == 401


def test_get_document_by_path_without_project_membership_is_refused(api_client, outsider, flow, legacy_document):
    response = api_client(outsider).get(f"/api/v1/document/{flow['project_id']}/branches/main/__ALL__/0001/N0001")

    assert response.status_code == 403


@pytest.mark.parametrize("tail,status", [("branches/main/other/0001/N0001", 400),
                                         ("branches/main/__ALL__/12/N0001", 422),
                                         ("branches/main/__ALL__/0001/bad", 422),
                                         ("branches/main/__ALL__/0002/N0001", 404)])
def test_get_document_by_a_wrong_path_is_refused(client, flow, legacy_document, tail, status):
    response = client.get(f"/api/v1/document/{flow['project_id']}/{tail}")

    assert response.status_code == status
