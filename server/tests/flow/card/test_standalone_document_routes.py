"""GET / POST /api/v2/documents/{doc_id}[/revisions]: the Designer reads any document by id and revises a
document no card line holds; a card's document keeps the card coordinates."""
import pytest

from testkit.fakes.flow_card import card_flow, card_project, outsider, viewer  # noqa: F401  (fixtures)
from testkit.seed import flow_card


def _code(response):
    body = response.json()
    return (body.get("error") or {}).get("code") or body.get("detail")


@pytest.fixture
def standalone(card_flow, admin_user):
    return flow_card.standalone_document(card_flow, admin_user)


def _revision(doc, content="The second body.\n", key="doc-1", **overrides):
    return {"expected_revision": doc["revision_no"], "content": content, "idempotency_key": key, **overrides}


def test_standalone_document_reads_as_non_card(client, standalone):
    response = client.get(f"/api/v2/documents/{standalone['doc_id']}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["doc_id"], body["edit_path"], body["body_state"]) == (standalone["doc_id"], "non_card", "readable")
    assert "The first body." in body["content"]


def test_card_document_reads_as_card(client, card_flow, admin_user):
    node = flow_card.custom_card(card_flow, admin_user)
    doc = flow_card.line_document(card_flow, node, "instruction")

    response = client.get(f"/api/v2/documents/{doc['doc_id']}")

    assert response.status_code == 200, response.text
    assert response.json()["edit_path"] == "card"


def test_standalone_revision_keeps_the_id_and_adds_one_revision(client, standalone):
    response = client.post(f"/api/v2/documents/{standalone['doc_id']}/revisions", json=_revision(standalone))

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["doc_id"], body["revision_no"], body["edit_path"]) == (standalone["doc_id"], 1, "non_card")
    text = flow_card.body_text(standalone["doc_id"])
    assert "The second body." in text and text.startswith("---")


def test_standalone_resend_with_the_same_key_is_replayed(client, standalone):
    path = f"/api/v2/documents/{standalone['doc_id']}/revisions"
    client.post(path, json=_revision(standalone))

    again = client.post(path, json=_revision(standalone))

    assert again.status_code == 200, again.text
    assert again.json()["replayed"] is True
    assert flow_card.document(standalone["doc_id"])["revision_no"] == 1


def test_standalone_stale_revision_is_a_conflict(client, standalone):
    path = f"/api/v2/documents/{standalone['doc_id']}/revisions"
    client.post(path, json=_revision(standalone))

    response = client.post(path, json=_revision(standalone, content="Late.\n", key="doc-2"))

    assert response.status_code == 409
    assert _code(response) == "revision_conflict", response.text
    assert "Late." not in flow_card.body_text(standalone["doc_id"])


def test_card_document_revision_is_refused_here(client, card_flow, admin_user):
    node = flow_card.custom_card(card_flow, admin_user)
    doc = flow_card.line_document(card_flow, node, "instruction")

    response = client.post(f"/api/v2/documents/{doc['doc_id']}/revisions", json=_revision(doc, content="x\n"))

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "card_binding_missing"
    assert error["params"]["errors"][0]["validation"] == {"reason": "card_document"}
    assert flow_card.document(doc["doc_id"])["revision_no"] == 0


@pytest.mark.parametrize("method", ["get", "post"])
def test_unknown_document_is_not_found(client, method):
    if method == "get":
        response = client.get("/api/v2/documents/no.such.0001-R")
    else:
        response = client.post("/api/v2/documents/no.such.0001-R/revisions",
                               json={"expected_revision": 0, "content": "x", "idempotency_key": "k"})

    assert response.status_code == 404
    assert _code(response) == "Resource not found", response.text


@pytest.mark.parametrize("method", ["get", "post"])
def test_anonymous_request_is_unauthorized(api_client, standalone, method):
    if method == "get":
        response = api_client().get(f"/api/v2/documents/{standalone['doc_id']}")
    else:
        response = api_client().post(f"/api/v2/documents/{standalone['doc_id']}/revisions", content=b"{")

    assert response.status_code == 401
    assert _code(response) == "Not authenticated", response.text


def test_read_without_project_role_is_denied(api_client, standalone, outsider):
    response = api_client(outsider).get(f"/api/v2/documents/{standalone['doc_id']}")

    assert response.status_code == 403
    assert _code(response) == "Forbidden", response.text


def test_revision_by_a_viewer_is_denied(api_client, standalone, viewer):
    response = api_client(viewer).post(f"/api/v2/documents/{standalone['doc_id']}/revisions",
                                       json=_revision(standalone))

    assert response.status_code == 403
    assert _code(response) == "permission_denied", response.text
    assert flow_card.document(standalone["doc_id"])["revision_no"] == 0


@pytest.mark.parametrize("payload, code, field, reason", [
    (b"{", "invalid_request", "body", "invalid_format"),
    ({"title": "x"}, "invalid_request", "title", "unknown_field"),
    ({"expected_revision": None}, "expected_revision_missing", "expected_revision", "required"),
    ({"content": None}, "invalid_content", "content", "required"),
    ({"idempotency_key": None}, "invalid_request", "idempotency_key", "required"),
    ({"idempotency_key": "bad key"}, "invalid_request", "idempotency_key", "invalid_format"),
])
def test_malformed_revision_is_refused(client, standalone, payload, code, field, reason):
    path = f"/api/v2/documents/{standalone['doc_id']}/revisions"
    if isinstance(payload, bytes):
        response = client.post(path, content=payload, headers={"Content-Type": "application/json"})
    else:
        response = client.post(path, json={**_revision(standalone), **payload})

    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert (error["params"]["errors"][0]["field"], error["params"]["errors"][0]["reason"]) == (field, reason)
    assert flow_card.document(standalone["doc_id"])["revision_no"] == 0


def test_plain_upload_keeps_the_current_front_matter(client, standalone):
    before = flow_card.body_text(standalone["doc_id"])
    header = before[: before.index("---", 3) + 3]

    response = client.post(f"/api/v2/documents/{standalone['doc_id']}/revisions",
                           json=_revision(standalone, content="# Only a body\n\nText.\n"))

    assert response.status_code == 200, response.text
    assert flow_card.body_text(standalone["doc_id"]).startswith(header)
