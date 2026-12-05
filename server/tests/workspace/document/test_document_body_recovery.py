"""Body diagnosis and recovery of documents whose file cannot be read."""
import pytest

from testkit import seed

BODY = "# Plan\n\nIntro text\n"


@pytest.fixture
def sibling(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="N", title="Sibling")


# ── GET /documents/body-diagnosis ───────────────────────────────────────────

def test_diagnosis_lists_a_document_without_a_file_with_its_recovery_method(client, document):
    response = client.get("/api/v1/documents/body-diagnosis", params={"group_id": document["group_id"]})

    assert response.status_code == 200
    body = response.json()
    assert body["scope"]["kind"] == "group" and body["summary"]["unreadable"] == 1
    [item] = body["items"]
    assert item["doc_id"] == document["doc_id"] and item["reason"] == "file_path_missing"
    assert item["method"] == "regenerate_stub" and item["recoverable"] is True and item["body_loss"] == "lost"


def test_diagnosis_of_a_project_skips_readable_documents(client, document, sibling, save_body):
    save_body(document, BODY)

    response = client.get("/api/v1/documents/body-diagnosis", params={"project_id": document["project_id"]})

    body = response.json()
    assert response.status_code == 200 and body["scope"]["kind"] == "project"
    assert [item["doc_id"] for item in body["items"]] == [sibling["doc_id"]]
    assert body["summary"]["checked"] == 2


def test_diagnosis_without_credentials_is_refused(api_client, document):
    assert api_client().get("/api/v1/documents/body-diagnosis",
                            params={"group_id": document["group_id"]}).status_code == 401


def test_diagnosis_without_project_membership_is_refused(api_client, outsider, document):
    response = api_client(outsider).get("/api/v1/documents/body-diagnosis", params={"group_id": document["group_id"]})

    assert response.status_code == 403


def test_diagnosis_needs_exactly_one_scope(client, document):
    neither = client.get("/api/v1/documents/body-diagnosis")
    both = client.get("/api/v1/documents/body-diagnosis",
                      params={"group_id": document["group_id"], "project_id": document["project_id"]})

    assert neither.status_code == both.status_code == 422
    assert neither.json()["detail"] == "Exactly one of group_id or project_id is required."


def test_diagnosis_of_an_unknown_flow_is_not_found(client, document):
    response = client.get("/api/v1/documents/body-diagnosis", params={"group_id": f"{document['project_id']}.none.9999"})

    assert response.status_code == 404


# ── POST /documents/{doc_id}/regenerate ─────────────────────────────────────

def test_regenerate_writes_a_metadata_stub_for_a_document_without_a_file(client, document):
    response = client.post(f"/api/v1/documents/{document['doc_id']}/regenerate")

    assert response.status_code == 200
    body = response.json()
    assert body["restored_from"] == "metadata" and body["method"] == "regenerate_stub"
    assert body["body_lost"] is True and body["body_loss"] == "lost" and body["after_file_path"].endswith(".md")
    assert "Deploy instruction" in body["content"]
    assert client.get(f"/api/v1/documents/{document['doc_id']}/content").status_code == 200
    diagnosis = client.get("/api/v1/documents/body-diagnosis", params={"group_id": document["group_id"]}).json()
    assert diagnosis["items"] == []


def test_regenerate_of_a_readable_document_is_refused_and_keeps_the_body(client, document, save_body):
    save_body(document, BODY)

    response = client.post(f"/api/v1/documents/{document['doc_id']}/regenerate")

    assert response.status_code == 409 and response.json()["error"] == "file_exists"
    assert client.get(f"/api/v1/document/{document['doc_id']}").json()["content"] == BODY


def test_regenerate_with_a_stale_expected_method_is_refused_and_writes_nothing(client, document):
    response = client.post(f"/api/v1/documents/{document['doc_id']}/regenerate",
                           json={"expected_method": "relink_standard"})

    assert response.status_code == 409 and response.json()["error"] == "diagnosis_changed"
    assert response.json()["diagnosis"]["method"] == "regenerate_stub"
    assert client.get(f"/api/v1/document/{document['doc_id']}/path").json()["stored_path"] is None


def test_regenerate_with_an_unknown_method_is_refused(client, document):
    response = client.post(f"/api/v1/documents/{document['doc_id']}/regenerate", json={"expected_method": "magic"})

    assert response.status_code == 422 and response.json()["detail"] == "Unknown expected_method."


def test_regenerate_without_credentials_is_refused(api_client, document):
    assert api_client().post(f"/api/v1/documents/{document['doc_id']}/regenerate").status_code == 401


def test_regenerate_without_project_membership_is_refused(api_client, outsider, document):
    assert api_client(outsider).post(f"/api/v1/documents/{document['doc_id']}/regenerate").status_code == 403


def test_regenerate_of_a_missing_document_is_not_found(client, flow):
    assert client.post(f"/api/v1/documents/{flow['group_id']}.0099-T/regenerate").status_code == 404


# ── POST /documents/body-recovery ───────────────────────────────────────────

def test_bulk_recovery_reports_each_document_and_goes_on_after_a_refusal(client, document, sibling, save_body):
    save_body(document, BODY)
    missing = f"{document['group_id']}.0099-T"

    response = client.post("/api/v1/documents/body-recovery", json={"selections": [
        {"doc_id": document["doc_id"]}, {"doc_id": sibling["doc_id"], "expected_method": "regenerate_stub"},
        {"doc_id": missing}]})

    assert response.status_code == 200
    body = response.json()
    assert (body["recovered"], body["refused"], body["failed"]) == (1, 2, 0)
    by_doc = {row["doc_id"]: row for row in body["results"]}
    assert by_doc[document["doc_id"]]["refusal"]["error"] == "file_exists"
    assert by_doc[missing]["refusal"]["error"] == "not_found"
    assert by_doc[sibling["doc_id"]]["status"] == "recovered" and by_doc[sibling["doc_id"]]["body_loss"] == "lost"
    assert client.get(f"/api/v1/documents/{sibling['doc_id']}/content").status_code == 200


@pytest.mark.parametrize("selections", [[], [{"doc_id": "x"}] * 51])
def test_bulk_recovery_needs_between_one_and_fifty_selections(client, selections):
    response = client.post("/api/v1/documents/body-recovery", json={"selections": selections})

    assert response.status_code == 422 and response.json()["error"] == "selection_count_invalid"


def test_bulk_recovery_with_an_unknown_method_is_refused_before_any_write(client, document):
    response = client.post("/api/v1/documents/body-recovery",
                           json={"selections": [{"doc_id": document["doc_id"], "expected_method": "magic"}]})

    assert response.status_code == 422 and response.json()["detail"] == "Unknown expected_method."
    assert client.get(f"/api/v1/document/{document['doc_id']}/path").json()["stored_path"] is None


def test_bulk_recovery_without_credentials_is_refused(api_client, document):
    response = api_client().post("/api/v1/documents/body-recovery", json={"selections": [{"doc_id": document["doc_id"]}]})

    assert response.status_code == 401


def test_bulk_recovery_without_project_permission_is_refused(api_client, outsider, document):
    response = api_client(outsider).post("/api/v1/documents/body-recovery",
                                         json={"selections": [{"doc_id": document["doc_id"]}]})

    assert response.status_code == 403



# ── recovery while an AI run owns the Flow ──────────────────────────────────

def test_regenerate_while_an_ai_run_owns_the_flow_is_locked_and_writes_nothing(client, document, ai_running):
    ai_running()
    response = client.post(f"/api/v1/documents/{document['doc_id']}/regenerate")

    assert response.status_code == 423
    assert "GROUP_AI_RUN_LOCKED" in response.text or "group_ai_running" in response.text
    assert client.get(f"/api/v1/document/{document['doc_id']}/path").json()["stored_path"] is None


def test_bulk_recovery_while_an_ai_run_owns_the_flow_is_locked_and_writes_nothing(client, document, ai_running):
    ai_running()

    response = client.post("/api/v1/documents/body-recovery", json={"selections": [{"doc_id": document["doc_id"]}]})

    assert response.status_code == 423
    assert client.get(f"/api/v1/document/{document['doc_id']}/path").json()["stored_path"] is None
