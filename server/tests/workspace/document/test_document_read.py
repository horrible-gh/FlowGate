"""Console routes that read one document."""

# ── GET /api/v1/documents/{doc_id} and /detail ──────────────────────────────

def test_get_document_returns_the_row_and_review_blocks(client, document):
    response = client.get(f"/api/v1/documents/{document['doc_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["doc_id"] == document["doc_id"] and body["type_code"] == "T"
    assert body["ai_review"] is None and body["ai_review_history"] == []
    assert body["download_available"] is False


def test_get_document_detail_matches_the_path_route(client, document):
    by_query = client.get("/api/v1/documents/detail", params={"doc_id": document["doc_id"]})

    assert by_query.status_code == 200
    assert by_query.json()["doc_id"] == document["doc_id"]


def test_get_document_without_credentials_is_refused(api_client, document):
    assert api_client().get(f"/api/v1/documents/{document['doc_id']}").status_code == 401


def test_get_document_without_project_membership_is_refused(api_client, outsider, document):
    assert api_client(outsider).get(f"/api/v1/documents/{document['doc_id']}").status_code == 403


def test_get_missing_document_is_not_found(client, flow):
    response = client.get(f"/api/v1/documents/{flow['group_id']}.0099-T")

    assert response.status_code == 404

