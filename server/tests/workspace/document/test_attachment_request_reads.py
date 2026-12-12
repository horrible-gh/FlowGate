"""Reading AI attachment requests before a decision: lists, counts, one request, preview and download."""
import hashlib

import pytest

from testkit.seed import workspace_document_requests as requests_seed

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


@pytest.fixture
def pending(flow, document, admin_user):
    return requests_seed.create_request(flow, note="weekly report", requested_by=admin_user)


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def reject(client, row):
    response = client.post(f"/api/v1/attachment-requests/{row['request_id']}/decision", json={"decision": "reject"})
    assert response.status_code == 200, response.json()


def test_card_list_shows_the_open_requests_of_the_flow(client, flow, document, pending):
    response = client.get("/api/v1/attachment-requests", params={"flow_id": flow["group_id"], "node_key": "__flow__"})

    assert response.status_code == 200
    body = response.json()
    assert body["pending"] == 1 and body["node_key"] == "__flow__"
    [request] = body["requests"]
    assert request["request_id"] == pending["request_id"] and request["status"] == "pending"
    assert request["target_doc_id"] == document["doc_id"] and request["note"] == "weekly report"
    assert request["content_sha256"] == hashlib.sha256(b"hello report\n").hexdigest()


def test_card_list_hides_closed_requests_unless_all_is_asked(client, flow, pending):
    reject(client, pending)
    params = {"flow_id": flow["group_id"], "node_key": "__flow__"}

    open_only = client.get("/api/v1/attachment-requests", params=params)
    everything = client.get("/api/v1/attachment-requests", params={**params, "all": 1})

    assert open_only.json()["requests"] == []
    assert [r["status"] for r in everything.json()["requests"]] == ["rejected"] and everything.json()["pending"] == 0


def test_list_without_a_chat_or_a_card_is_an_input_error(client, flow):
    response = client.get("/api/v1/attachment-requests", params={"flow_id": flow["group_id"]})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "attachment_request_invalid"


def test_card_list_needs_read_access_to_the_project(outsider_client, flow, pending):
    response = outsider_client.get("/api/v1/attachment-requests",
                                   params={"flow_id": flow["group_id"], "node_key": "__flow__"})

    assert response.status_code == 403, response.json()


def test_card_list_of_an_unknown_flow_is_not_found(client):
    response = client.get("/api/v1/attachment-requests", params={"flow_id": "nope.none.0001", "node_key": "n1"})

    assert response.status_code == 404, response.json()


def test_chat_list_of_an_unknown_chat_is_not_found(client):
    response = client.get("/api/v1/attachment-requests", params={"chat_doc_id": "nope.none.0001.0001-CH"})

    assert response.status_code == 404 and response.json()["error"]["code"] == "attachment_request_not_found"


def test_chat_list_of_a_chat_without_requests_is_empty(client, document):
    response = client.get("/api/v1/attachment-requests", params={"chat_doc_id": document["doc_id"]})

    assert response.status_code == 200 and response.json()["groups"] == []


def test_counts_name_the_open_requests_per_card(client, flow, document):
    requests_seed.create_request(flow)
    requests_seed.create_request(flow, filename="second.md")

    response = client.get("/api/v1/attachment-requests/counts", params={"flow_id": flow["group_id"]})

    assert response.status_code == 200
    assert response.json()["total"] == 2 and response.json()["by_node"] == {"__flow__": 2}


def test_counts_need_read_access_to_the_project(outsider_client, flow):
    response = outsider_client.get("/api/v1/attachment-requests/counts", params={"flow_id": flow["group_id"]})

    assert response.status_code == 403


def test_counts_without_a_flow_are_an_input_error(client):
    assert client.get("/api/v1/attachment-requests/counts").status_code == 422


def test_counts_of_an_unknown_flow_are_not_found(client):
    response = client.get("/api/v1/attachment-requests/counts", params={"flow_id": "nope.none.0001"})

    assert response.status_code == 404, response.json()


def test_one_request_is_read_by_its_id(client, pending, admin_user):
    response = client.get(f"/api/v1/attachment-requests/{pending['request_id']}")

    assert response.status_code == 200
    request = response.json()["request"]
    assert request["filename"] == "report.md" and request["size"] == len(b"hello report\n")
    assert request["requested_by"] == admin_user["user_id"] and request["preview"] == "text"
    assert request["conflict"] is None


def test_one_request_needs_read_access_to_the_project(outsider_client, pending):
    response = outsider_client.get(f"/api/v1/attachment-requests/{pending['request_id']}")

    assert response.status_code == 403


@pytest.mark.parametrize("request_id", ["not-an-id", "aur_" + "0" * 24])
def test_an_unknown_or_malformed_request_id_is_not_found(client, request_id):
    response = client.get(f"/api/v1/attachment-requests/{request_id}")

    assert response.status_code == 404, response.json()


def test_preview_shows_a_text_file_as_text(client, pending):
    response = client.get(f"/api/v1/attachment-requests/{pending['request_id']}/preview")

    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "text" and body["content"] == "hello report\n" and body["truncated"] is False


@pytest.mark.parametrize("data, kind", [(PNG, "image"), (b"\x00\x01\x02binary", "binary")])
def test_preview_never_returns_the_bytes_of_an_image_or_a_binary(client, flow, document, data, kind):
    row = requests_seed.create_request(flow, data=data, filename="shot.dat")

    response = client.get(f"/api/v1/attachment-requests/{row['request_id']}/preview")

    assert response.status_code == 200
    assert response.json()["kind"] == kind and response.json()["content"] is None


def test_preview_needs_read_access_to_the_project(outsider_client, pending):
    assert outsider_client.get(f"/api/v1/attachment-requests/{pending['request_id']}/preview").status_code == 403


def test_preview_of_an_unknown_request_is_not_found(client):
    assert client.get("/api/v1/attachment-requests/nope/preview").status_code == 404


def test_preview_of_a_closed_request_is_gone(client, pending):
    reject(client, pending)

    response = client.get(f"/api/v1/attachment-requests/{pending['request_id']}/preview")

    assert response.status_code == 410 and response.json()["error"]["code"] == "attachment_request_closed"


def test_preview_without_the_staged_file_is_gone(client, pending):
    requests_seed.drop_staged_file(pending)

    response = client.get(f"/api/v1/attachment-requests/{pending['request_id']}/preview")

    assert response.status_code == 410 and response.json()["error"]["code"] == "attachment_request_file_missing"


def test_download_serves_the_staged_bytes_as_an_attachment(client, pending):
    response = client.get(f"/api/v1/attachment-requests/{pending['request_id']}/content")

    assert response.status_code == 200 and response.content == b"hello report\n"
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["etag"] == f'"sha256-{pending["content_sha256"]}"'


def test_inline_download_is_only_for_a_real_image(client, flow, document, pending):
    image = requests_seed.create_request(flow, data=PNG, filename="shot.png")

    shown = client.get(f"/api/v1/attachment-requests/{image['request_id']}/content", params={"inline": 1})
    text = client.get(f"/api/v1/attachment-requests/{pending['request_id']}/content", params={"inline": 1})

    assert shown.status_code == 200 and shown.headers["content-disposition"] == "inline"
    assert shown.headers["content-type"] == "image/png"
    assert text.headers["content-disposition"].startswith("attachment")


def test_download_needs_read_access_to_the_project(outsider_client, pending):
    assert outsider_client.get(f"/api/v1/attachment-requests/{pending['request_id']}/content").status_code == 403


def test_download_of_an_unknown_request_is_not_found(client):
    assert client.get("/api/v1/attachment-requests/nope/content").status_code == 404


def test_download_of_a_closed_request_is_gone(client, pending):
    reject(client, pending)

    response = client.get(f"/api/v1/attachment-requests/{pending['request_id']}/content")

    assert response.status_code == 410 and response.json()["error"]["code"] == "attachment_request_closed"


def test_download_without_the_staged_file_is_gone(client, pending):
    requests_seed.drop_staged_file(pending)

    response = client.get(f"/api/v1/attachment-requests/{pending['request_id']}/content")

    assert response.status_code == 410 and response.json()["error"]["code"] == "attachment_request_file_missing"
