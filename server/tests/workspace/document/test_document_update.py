"""Console routes that update or delete a document."""

# ── PATCH /api/v1/documents/{doc_id} and /update ────────────────────────────

def test_update_document_changes_the_given_fields(client, document):
    response = client.patch(f"/api/v1/documents/{document['doc_id']}", json={"title": "Renamed", "priority": "high"})

    assert response.status_code == 200
    assert client.get(f"/api/v1/documents/{document['doc_id']}").json()["title"] == "Renamed"


def test_update_rpc_route_changes_the_title(client, document):
    response = client.patch("/api/v1/documents/update", json={"doc_id": document["doc_id"], "title": "Via RPC"})

    assert response.status_code == 200 and response.json()["title"] == "Via RPC"


def test_update_document_without_credentials_is_refused(api_client, document):
    assert api_client().patch(f"/api/v1/documents/{document['doc_id']}", json={"title": "x"}).status_code == 401


def test_update_document_without_project_membership_is_refused(api_client, outsider, document):
    assert api_client(outsider).patch(f"/api/v1/documents/{document['doc_id']}",
                                      json={"title": "x"}).status_code == 403


def test_update_document_without_fields_is_refused(client, document):
    response = client.patch(f"/api/v1/documents/{document['doc_id']}", json={})

    assert response.status_code == 422


def test_update_missing_document_is_not_found(client, flow):
    assert client.patch(f"/api/v1/documents/{flow['group_id']}.0099-T", json={"title": "x"}).status_code == 404


# ── DELETE /api/v1/documents/{doc_id} and /delete ───────────────────────────

def test_delete_document_removes_it(client, document):
    response = client.delete(f"/api/v1/documents/{document['doc_id']}")

    assert response.status_code == 204
    assert client.get(f"/api/v1/documents/{document['doc_id']}").status_code == 404


def test_delete_rpc_route_removes_the_document(client, document):
    response = client.request("DELETE", "/api/v1/documents/delete", json={"doc_id": document["doc_id"]})

    assert response.status_code == 204
    assert client.get(f"/api/v1/documents/{document['doc_id']}").status_code == 404


def test_delete_document_without_credentials_is_refused(api_client, document):
    assert api_client().delete(f"/api/v1/documents/{document['doc_id']}").status_code == 401


def test_delete_document_without_project_membership_is_refused(api_client, client, outsider, document):
    assert api_client(outsider).delete(f"/api/v1/documents/{document['doc_id']}").status_code == 403
    assert client.get(f"/api/v1/documents/{document['doc_id']}").status_code == 200


def test_delete_missing_document_is_not_found(client, flow):
    assert client.delete(f"/api/v1/documents/{flow['group_id']}.0099-T").status_code == 404

