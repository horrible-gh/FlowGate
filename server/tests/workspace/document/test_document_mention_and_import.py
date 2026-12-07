"""Small document actions of the Console: the copied-mention badge and importing a body from a URL."""
import pytest

from testkit import seed
from testkit.fakes.workspace_document_url import web  # noqa: F401 -- fixture


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def error_of(response):
    detail = response.json().get("detail")
    return detail.get("code") if isinstance(detail, dict) else detail


def test_a_recorded_mention_copy_is_read_back_for_the_badge(client, document):
    recorded = client.post("/api/v1/documents/mention-copy",
                           json={"doc_id": document["doc_id"], "mention_kind": "worker_handoff"})
    response = client.get("/api/v1/documents/mention-copy", params={"doc_id": document["doc_id"]})

    assert recorded.status_code == 200 and recorded.json()["mention_kind"] == "worker_handoff"
    assert response.status_code == 200
    body = response.json()
    assert body["copied"] is True and body["mention_kind"] == "worker_handoff"
    assert body["copied_at"] == recorded.json()["copied_at"]


def test_a_new_copy_replaces_the_previous_kind(client, document):
    client.post("/api/v1/documents/mention-copy", json={"doc_id": document["doc_id"], "mention_kind": "first"})
    client.post("/api/v1/documents/mention-copy", json={"doc_id": document["doc_id"], "mention_kind": "second"})

    response = client.get("/api/v1/documents/mention-copy", params={"doc_id": document["doc_id"]})

    assert response.json()["mention_kind"] == "second"


def test_a_mention_copy_is_kept_per_user(api_client, client, flow, document):
    member = seed.users.create_user(project_roles=[{"project_id": flow["project_id"], "role_id": "role_viewer"}])
    client.post("/api/v1/documents/mention-copy", json={"doc_id": document["doc_id"], "mention_kind": "mine"})

    response = api_client(member).get("/api/v1/documents/mention-copy", params={"doc_id": document["doc_id"]})

    assert response.status_code == 200 and response.json() == {"ok": True, "copied": False}


def test_recording_a_mention_copy_needs_read_access(outsider_client, document):
    response = outsider_client.post("/api/v1/documents/mention-copy",
                                    json={"doc_id": document["doc_id"], "mention_kind": "worker_handoff"})

    assert response.status_code == 403


def test_reading_a_mention_copy_needs_read_access(outsider_client, document):
    response = outsider_client.get("/api/v1/documents/mention-copy", params={"doc_id": document["doc_id"]})

    assert response.status_code == 403


@pytest.mark.parametrize("fields", [{"mention_kind": None}, {"mention_kind": ""}, {"mention_kind": "k" * 65}])
def test_recording_a_malformed_mention_copy_is_an_input_error(client, document, fields):
    body = {key: value for key, value in {"doc_id": document["doc_id"], **fields}.items() if value is not None}

    assert client.post("/api/v1/documents/mention-copy", json=body).status_code == 422


def test_reading_a_mention_copy_without_a_document_is_an_input_error(client):
    assert client.get("/api/v1/documents/mention-copy").status_code == 422


def test_import_url_returns_the_page_text(client, document, web):
    web.serve("https://docs.example.test/guide.md", "# Guide\n\nStep one.\n", content_type="text/markdown")

    response = client.post("/api/v1/documents/import-url",
                           json={"doc_id": document["doc_id"], "url": "https://docs.example.test/guide.md"})

    assert response.status_code == 200, response.json()
    data = response.json()["data"]
    assert data["content"] == "# Guide\n\nStep one.\n" and data["content_type"] == "text/markdown"
    assert data["final_url"] == "https://docs.example.test/guide.md" and data["size"] == 19


def test_import_url_follows_a_redirect(client, document, web):
    web.serve("https://docs.example.test/old", status=301, headers={"location": "/new"})
    web.serve("https://docs.example.test/new", "moved text")

    response = client.post("/api/v1/documents/import-url",
                           json={"doc_id": document["doc_id"], "url": "https://docs.example.test/old"})

    assert response.status_code == 200 and response.json()["data"]["final_url"] == "https://docs.example.test/new"


@pytest.mark.parametrize("url, status, code", [
    ("   ", 422, "url_required"),
    ("ftp://docs.example.test/a.txt", 422, "unsupported_scheme"),
    ("https://user:secret@docs.example.test/a.txt", 422, "userinfo_forbidden"),
    ("http://127.0.0.1/a.txt", 422, "private_target_forbidden"),
])
def test_import_url_refuses_a_url_it_must_not_fetch(client, document, web, url, status, code):
    response = client.post("/api/v1/documents/import-url", json={"doc_id": document["doc_id"], "url": url})

    assert response.status_code == status and error_of(response) == code
    assert web.requested == []


@pytest.mark.parametrize("serve, status, code", [
    ({"status": 404}, 502, "upstream_status"),
    ({"content_type": "application/zip"}, 422, "unsupported_content_type"),
])
def test_import_url_refuses_an_answer_that_is_not_a_text_page(client, document, web, serve, status, code):
    web.serve("https://docs.example.test/file", "x", **serve)

    response = client.post("/api/v1/documents/import-url",
                           json={"doc_id": document["doc_id"], "url": "https://docs.example.test/file"})

    assert response.status_code == status and error_of(response) == code


def import_url(client, document, url):
    return client.post("/api/v1/documents/import-url", json={"doc_id": document["doc_id"], "url": url})


@pytest.mark.parametrize("url, code", [
    ("https:///guide.md", "invalid_host"),
    ("https://docs.example.test:99999/guide.md", "invalid_port"),
])
def test_import_url_refuses_a_url_without_a_usable_host_or_port(client, document, web, url, code):
    response = import_url(client, document, url)

    assert response.status_code == 422 and error_of(response) == code
    assert web.requested == []


@pytest.mark.xfail(strict=True, reason="server bug: a URL urlsplit rejects raises ValueError in the GitHub raw "
                                       "hint before the invalid_url check")
def test_import_url_refuses_a_malformed_url(client, document, web):
    response = import_url(client, document, "http://[docs.example.test/guide.md")

    assert response.status_code == 422 and error_of(response) == "invalid_url"


@pytest.mark.parametrize("address, code", [(None, "dns_failed"), ("not-an-address", "dns_invalid")])
def test_import_url_refuses_a_host_whose_address_cannot_be_checked(client, document, web, address, code):
    web.resolve("docs.example.test", address)

    response = import_url(client, document, "https://docs.example.test/guide.md")

    assert response.status_code == 502 and error_of(response) == code
    assert web.requested == []


def test_import_url_reports_a_page_it_cannot_reach(client, document, web):
    web.serve("https://docs.example.test/other", "x")

    response = import_url(client, document, "https://docs.example.test/missing")

    assert response.status_code == 502 and error_of(response) == "fetch_failed"


@pytest.mark.parametrize("headers, code, requests_made", [
    ({}, "redirect_invalid", 1),
    ({"location": "/loop"}, "redirect_limit", 6),
])
def test_import_url_refuses_a_broken_or_endless_redirect(client, document, web, headers, code, requests_made):
    web.serve("https://docs.example.test/loop", status=302, headers=headers)

    response = import_url(client, document, "https://docs.example.test/loop")

    assert response.status_code == 502 and error_of(response) == code
    assert len(web.requested) == requests_made


@pytest.mark.parametrize("text, serve, status, code", [
    ("x" * (2 * 1024 * 1024 + 1), {}, 422, "response_too_large"),
    ("partial", {"broken": True}, 502, "read_failed"),
    ("text", {"content_type": "text/plain; charset=x-no-such-charset"}, 422, "decode_failed"),
])
def test_import_url_refuses_a_body_it_cannot_take_as_text(client, document, web, text, serve, status, code):
    web.serve("https://docs.example.test/page", text, **serve)

    response = import_url(client, document, "https://docs.example.test/page")

    assert response.status_code == status and error_of(response) == code



def test_import_url_needs_update_access(outsider_client, document):
    response = outsider_client.post("/api/v1/documents/import-url",
                                    json={"doc_id": document["doc_id"], "url": "https://docs.example.test/a"})

    assert response.status_code == 403


def test_import_url_without_a_url_is_an_input_error(client, document):
    assert client.post("/api/v1/documents/import-url", json={"doc_id": document["doc_id"]}).status_code == 422


def test_import_url_into_an_unknown_document_is_not_found(client):
    response = client.post("/api/v1/documents/import-url",
                           json={"doc_id": "nope.none.0001.0001-T", "url": "https://docs.example.test/a"})

    assert response.status_code == 404


def test_import_url_while_an_ai_run_owns_the_flow_is_locked(client, document, ai_running, web):
    ai_running()

    response = client.post("/api/v1/documents/import-url",
                           json={"doc_id": document["doc_id"], "url": "https://docs.example.test/a"})

    assert response.status_code == 423 and web.requested == []
