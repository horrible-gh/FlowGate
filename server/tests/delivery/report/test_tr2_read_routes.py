"""Reads of a TR2 proposal: the document, its items, raw file, recovery view, revisions and attempts."""
import pytest

from testkit import seed
from testkit.seed import delivery_report

NO_SOURCE_CODES = ("tr2_source_root_missing", "tr2_git_unavailable", "tr2_worktree_provision_failed")


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    assert anonymous_client.get("/api/v1/documents/d/tr2").status_code == 401
    assert anonymous_client.post("/api/v1/documents/d/tr2/precheck").status_code == 401
    assert anonymous_client.get("/api/v1/documents/d/tr2/items/d1").status_code == 401
    assert anonymous_client.get("/api/v1/documents/d/tr2/files/a.py").status_code == 401
    assert anonymous_client.get("/api/v1/documents/d/tr2/attempts").status_code == 401
    assert anonymous_client.get("/api/v1/documents/d/tr2/recovery").status_code == 401
    assert anonymous_client.get("/api/v1/documents/d/tr2/revisions/1").status_code == 401
    assert anonymous_client.get("/api/v1/documents/d/tr2/raw").status_code == 401


def test_a_stored_proposal_is_read_with_its_readiness_and_history(client, tr2):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["document"]["doc_id"] == tr2["doc_id"]
    assert body["body"]["edit_spec"]["termination"] == "needs_more_work"
    assert body["readiness"]["ready"] is False
    assert body["derived"]["spec_fingerprint"] and body["approval"]["attempts"] == []


def test_an_item_is_read_with_its_collection_and_position(client, tr2):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/items/d1")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["collection"] == "deferred" and body["index"] == 0 and body["item"]["id"] == "d1"


def test_an_unknown_item_is_not_found(client, tr2):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/items/nope")

    assert response.status_code == 404
    assert response.json()["code"] == "tr2_item_not_found"


def test_the_raw_file_is_returned_as_stored(client, tr2):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/raw")

    assert response.status_code == 200
    body = response.json()
    assert body["doc_id"] == tr2["doc_id"] and body["filename"].endswith("document.json")
    assert '"tr2_version":1' in body["content"] and body["size"] == len(body["content"].encode("utf-8"))


def test_the_recovery_view_of_an_intact_proposal_is_ok(client, tr2):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/recovery")

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "ok" and body["error"] is None and body["approval_blocked"] is False
    assert body["raw"]["available"] is True


def test_an_unknown_revision_is_not_found(client, tr2):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/revisions/99")

    assert response.status_code == 404
    assert response.json()["code"] == "tr2_revision_not_found"


def test_a_proposal_without_approval_attempts_lists_none(client, tr2):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/attempts")

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "next_cursor": None}


def test_a_file_that_is_not_an_edit_target_is_refused(client, tr2):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/files/src/app.py")

    assert response.status_code == 422
    assert response.json()["code"] == "tr2_path_unsafe"


def test_precheck_without_a_source_is_refused_with_the_reason(client, tr2):
    response = client.post(f"/api/v1/documents/{tr2['doc_id']}/tr2/precheck")

    assert response.status_code in (409, 503)
    assert response.json()["code"] in NO_SOURCE_CODES


@pytest.mark.parametrize("state, code", [
    ("missing", "tr2_body_missing"),
    ("corrupt", "tr2_body_corrupt"),
    ("invalid", "tr2_body_schema_invalid"),
    ("unregistered", "tr2_storage_mismatch"),
])
def test_a_proposal_that_cannot_be_read_says_why_and_offers_recovery(client, flow, admin_user, storage_root, state, code):
    broken = delivery_report.create_tr2(flow, admin_user, state=state)

    response = client.get(f"/api/v1/documents/{broken['doc_id']}/tr2")

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == code and body["recovery"] is True and body["retryable"] is False


def test_the_recovery_view_of_a_damaged_proposal_blocks_approval(client, flow, admin_user, storage_root):
    broken = delivery_report.create_tr2(flow, admin_user, state="corrupt")

    response = client.get(f"/api/v1/documents/{broken['doc_id']}/tr2/recovery")

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "tr2_body_corrupt" and body["approval_blocked"] is True and body["recoverable"] is False


def test_the_raw_file_of_a_proposal_without_content_is_refused(client, flow, admin_user, storage_root):
    gone = delivery_report.create_tr2(flow, admin_user, state="missing")

    response = client.get(f"/api/v1/documents/{gone['doc_id']}/tr2/raw")

    assert response.status_code == 409
    assert response.json()["code"] == "tr2_body_missing"


def test_a_read_of_an_unknown_document_is_not_found(client):
    assert client.get("/api/v1/documents/flowgate.none.0001.0001-TR2/tr2").status_code == 404
    assert client.get("/api/v1/documents/flowgate.none.0001.0001-TR2/tr2/attempts").status_code == 404
    assert client.get("/api/v1/documents/flowgate.none.0001.0001-TR2/tr2/raw").status_code == 404


def test_a_read_of_a_document_that_is_not_a_proposal_is_refused(client, flow, admin_user):
    note = seed.documents.create_document(flow, admin_user, type_code="N")

    assert client.get(f"/api/v1/documents/{note['doc_id']}/tr2").status_code == 422
    assert client.get(f"/api/v1/documents/{note['doc_id']}/tr2/recovery").status_code == 422
    assert client.post(f"/api/v1/documents/{note['doc_id']}/tr2/precheck").status_code == 422


def test_a_user_without_a_project_role_is_refused(outsider_client, tr2):
    base = f"/api/v1/documents/{tr2['doc_id']}/tr2"

    assert outsider_client.get(base).status_code == 403
    assert outsider_client.post(f"{base}/precheck").status_code == 403
    assert outsider_client.get(f"{base}/items/d1").status_code == 403
    assert outsider_client.get(f"{base}/files/src/app.py").status_code == 403
    assert outsider_client.get(f"{base}/attempts").status_code == 403
    assert outsider_client.get(f"{base}/recovery").status_code == 403
    assert outsider_client.get(f"{base}/revisions/1").status_code == 403
    assert outsider_client.get(f"{base}/raw").status_code == 403
