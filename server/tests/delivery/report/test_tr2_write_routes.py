"""TR2 proposals are retired: every change is refused and the stored proposal stays as it was."""
import pytest

from testkit import seed

ITEM = {"id": "d2", "reason": "needs_runtime", "rationale": "later"}


def refused_as_retired(response):
    return response.status_code == 410 and "tr2_retired" in response.text


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    assert anonymous_client.put("/api/v1/documents/d/tr2", json={"expected_revision": 0, "body": {}}).status_code == 401
    assert anonymous_client.delete("/api/v1/documents/d/tr2/spec?expected_revision=0").status_code == 401
    assert anonymous_client.post("/api/v1/documents/d/tr2/items", json={"expected_revision": 0, "item": ITEM}).status_code == 401
    assert anonymous_client.put("/api/v1/documents/d/tr2/items/d1", json={"expected_revision": 0, "item": ITEM}).status_code == 401
    assert anonymous_client.delete("/api/v1/documents/d/tr2/items/d1?expected_revision=0").status_code == 401
    assert anonymous_client.post("/api/v1/documents/d/tr2/recovery/restore",
                                 json={"expected_revision": 0, "revision_no": 1}).status_code == 401
    assert anonymous_client.post("/api/v1/documents/d/tr2/recovery/new", json={"expected_revision": 0}).status_code == 401


def test_saving_a_proposal_is_refused_as_retired(client, tr2):
    response = client.put(f"/api/v1/documents/{tr2['doc_id']}/tr2", json={"expected_revision": 0, "body": {}})

    assert refused_as_retired(response)


def test_resetting_the_spec_is_refused_as_retired(client, tr2):
    assert refused_as_retired(client.delete(f"/api/v1/documents/{tr2['doc_id']}/tr2/spec?expected_revision=0"))


def test_adding_an_item_is_refused_as_retired(client, tr2):
    response = client.post(f"/api/v1/documents/{tr2['doc_id']}/tr2/items", json={"expected_revision": 0, "item": ITEM})

    assert refused_as_retired(response)


def test_replacing_an_item_is_refused_as_retired(client, tr2):
    response = client.put(f"/api/v1/documents/{tr2['doc_id']}/tr2/items/d1",
                          json={"expected_revision": 0, "collection": "deferred", "item": ITEM})

    assert refused_as_retired(response)


def test_deleting_an_item_is_refused_as_retired(client, tr2):
    assert refused_as_retired(client.delete(f"/api/v1/documents/{tr2['doc_id']}/tr2/items/d1?expected_revision=0"))


def test_restoring_a_revision_is_refused_as_retired(client, tr2):
    response = client.post(f"/api/v1/documents/{tr2['doc_id']}/tr2/recovery/restore",
                           json={"expected_revision": 0, "revision_no": 1})

    assert refused_as_retired(response)


def test_starting_a_new_proposal_is_refused_as_retired(client, tr2):
    response = client.post(f"/api/v1/documents/{tr2['doc_id']}/tr2/recovery/new", json={"expected_revision": 0})

    assert refused_as_retired(response)


def test_a_refused_change_leaves_the_stored_item(client, tr2):
    client.post(f"/api/v1/documents/{tr2['doc_id']}/tr2/items", json={"expected_revision": 0, "item": ITEM})

    kept = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/items/d2")

    assert kept.status_code == 404
    assert client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/items/d1").status_code == 200


def test_a_change_without_its_revision_is_a_validation_error(client, tr2):
    base = f"/api/v1/documents/{tr2['doc_id']}/tr2"

    assert client.put(base, json={"body": {}}).status_code == 422
    assert client.put(base, json={"expected_revision": 0}).status_code == 422
    assert client.delete(f"{base}/spec").status_code == 422
    assert client.delete(f"{base}/items/d1").status_code == 422
    assert client.post(f"{base}/items", json={"expected_revision": 0}).status_code == 422
    assert client.put(f"{base}/items/d1", json={"item": ITEM}).status_code == 422
    assert client.post(f"{base}/recovery/restore", json={"expected_revision": 0}).status_code == 422
    assert client.post(f"{base}/recovery/new", json={}).status_code == 422


@pytest.mark.parametrize("revision", ["x", 1.5, None])
def test_a_revision_that_is_not_a_whole_number_is_a_validation_error(client, tr2, revision):
    response = client.post(f"/api/v1/documents/{tr2['doc_id']}/tr2/recovery/new", json={"expected_revision": revision})

    assert response.status_code == 422


def test_a_change_of_an_unknown_document_is_not_found(client):
    base = "/api/v1/documents/flowgate.none.0001.0001-TR2/tr2"

    assert client.put(base, json={"expected_revision": 0, "body": {}}).status_code == 404
    assert client.delete(f"{base}/spec?expected_revision=0").status_code == 404
    assert client.post(f"{base}/items", json={"expected_revision": 0, "item": ITEM}).status_code == 404
    assert client.put(f"{base}/items/d1", json={"expected_revision": 0, "item": ITEM}).status_code == 404
    assert client.delete(f"{base}/items/d1?expected_revision=0").status_code == 404
    assert client.post(f"{base}/recovery/restore", json={"expected_revision": 0, "revision_no": 1}).status_code == 404
    assert client.post(f"{base}/recovery/new", json={"expected_revision": 0}).status_code == 404


def test_a_change_of_a_document_that_is_not_a_proposal_is_refused(client, flow, admin_user):
    note = seed.documents.create_document(flow, admin_user, type_code="N")

    response = client.put(f"/api/v1/documents/{note['doc_id']}/tr2", json={"expected_revision": 0, "body": {}})

    assert response.status_code == 422
    assert not refused_as_retired(response)


def test_a_user_without_a_project_role_is_refused(outsider_client, tr2):
    base = f"/api/v1/documents/{tr2['doc_id']}/tr2"

    assert outsider_client.put(base, json={"expected_revision": 0, "body": {}}).status_code == 403
    assert outsider_client.delete(f"{base}/spec?expected_revision=0").status_code == 403
    assert outsider_client.post(f"{base}/items", json={"expected_revision": 0, "item": ITEM}).status_code == 403
    assert outsider_client.put(f"{base}/items/d1", json={"expected_revision": 0, "item": ITEM}).status_code == 403
    assert outsider_client.delete(f"{base}/items/d1?expected_revision=0").status_code == 403
    assert outsider_client.post(f"{base}/recovery/restore", json={"expected_revision": 0, "revision_no": 1}).status_code == 403
    assert outsider_client.post(f"{base}/recovery/new", json={"expected_revision": 0}).status_code == 403
