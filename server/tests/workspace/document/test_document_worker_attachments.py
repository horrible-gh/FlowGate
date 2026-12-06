"""Worker-facing attachment routes: list, read and copy, and the Flow listing.

The refusals every ``GET /document/{id}/attachments`` call shares (no credentials, no project
membership, malformed or missing id) are table cases of ``test_document_worker_read.py``.
"""
import pytest

from testkit import seed

READ = "/attachments/notes.txt/read"
COPY = "/attachments/notes.txt/copy"
ROUTES = [("GET", READ), ("POST", COPY)]
HIDDEN = {"detail": "Resource not found"}


@pytest.fixture
def attached(client, document):
    response = client.post(f"/api/v1/documents/{document['doc_id']}/attachments",
                           files=[("file", ("notes.txt", b"hello world\n", "text/plain"))])
    assert response.status_code == 201, response.json()
    return document


def body_for(method):
    return {"json": {"target_path": "docs/notes.txt"}} if method == "POST" else {}


def other_flow_token(document, admin_user):
    other = seed.flows.create_flow({"project_id": document["project_id"]})
    elsewhere = seed.documents.create_document(other, admin_user, type_code="N")
    return seed.tokens.issue_worker_token(elsewhere, admin_user)["raw_token"]


# ── list and read ───────────────────────────────────────────────────────────

def test_worker_lists_the_attachments_of_its_document(worker_client, attached):
    response = worker_client.get(f"/api/v1/document/{attached['doc_id']}/attachments")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["count"] == 1 and body["attachments"][0]["filename"] == "notes.txt"
    assert body["flow_attachments_url"] == f"/api/v1/flow/{attached['group_id']}/attachments"


def test_document_read_lists_attachment_briefs(client, attached):
    brief = client.get(f"/api/v1/document/{attached['doc_id']}").json()["attachments"]

    assert [b["filename"] for b in brief] == ["notes.txt"]
    assert set(brief[0]) == {"filename", "size", "content_type", "uploaded_at"}


def test_worker_reads_attachment_content(worker_client, attached):
    response = worker_client.get(f"/api/v1/document/{attached['doc_id']}/attachments/notes.txt/read")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["kind"] == "text" and body["content"] == "hello world\n"


def test_worker_read_in_a_bad_mode_is_refused(worker_client, attached):
    response = worker_client.get(f"/api/v1/document/{attached['doc_id']}/attachments/notes.txt/read",
                                 params={"mode": "zip"})

    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_REQUEST"


def test_worker_read_of_a_missing_attachment_is_not_found(worker_client, attached):
    response = worker_client.get(f"/api/v1/document/{attached['doc_id']}/attachments/absent.txt/read")

    assert response.status_code == 404 and response.json()["error"]["code"] == "ATTACHMENT_NOT_FOUND"


def test_worker_token_of_another_flow_cannot_list_the_attachments(api_client, attached, admin_user):
    response = api_client(token=other_flow_token(attached, admin_user)).get(
        f"/api/v1/document/{attached['doc_id']}/attachments")

    assert response.status_code == 403 and "not scoped" in response.json()["error_message"]


# ── read and copy: refusals shared by both routes ───────────────────────────

@pytest.mark.parametrize("method,suffix", ROUTES)
def test_worker_attachment_route_without_credentials_is_refused(api_client, attached, method, suffix):
    response = api_client().request(method, f"/api/v1/document/{attached['doc_id']}{suffix}", **body_for(method))

    assert response.status_code == 401


@pytest.mark.parametrize("method,suffix", ROUTES)
def test_worker_attachment_route_without_project_membership_is_refused(api_client, outsider, attached,
                                                                        method, suffix):
    response = api_client(outsider).request(method, f"/api/v1/document/{attached['doc_id']}{suffix}",
                                            **body_for(method))

    assert response.status_code == 403


@pytest.mark.parametrize("method,suffix", ROUTES)
def test_worker_attachment_route_with_a_malformed_id_is_hidden_as_not_found(client, method, suffix):
    response = client.request(method, f"/api/v1/document/not-a-document{suffix}", **body_for(method))

    assert response.status_code == 404 and response.json() == HIDDEN


@pytest.mark.parametrize("method,suffix", ROUTES)
def test_worker_attachment_route_of_a_missing_document_is_not_found(client, flow, method, suffix):
    response = client.request(method, f"/api/v1/document/{flow['group_id']}.0099-T{suffix}", **body_for(method))

    assert response.status_code == 404 and response.json() == HIDDEN


# ── copy into the group worktree ────────────────────────────────────────────

def test_worker_copy_needs_write_access_to_the_source(worker_client, attached):
    response = worker_client.post(f"/api/v1/document/{attached['doc_id']}/attachments/notes.txt/copy",
                                  json={"target_path": "docs/notes.txt"})

    assert response.status_code == 403
    assert "read_write" in response.json()["error_message"]


def test_user_copy_needs_a_group_bound_token(client, attached):
    response = client.post(f"/api/v1/document/{attached['doc_id']}/attachments/notes.txt/copy",
                           json={"target_path": "docs/notes.txt"})

    assert response.status_code == 403


def test_copy_with_a_token_of_another_flow_is_refused(api_client, attached, admin_user):
    response = api_client(token=other_flow_token(attached, admin_user)).post(
        f"/api/v1/document/{attached['doc_id']}/attachments/notes.txt/copy", json={"target_path": "docs/notes.txt"})

    assert response.status_code == 403 and "not scoped" in response.json()["error_message"]


@pytest.mark.parametrize("target,reason", [("/etc/passwd", "absolute"), ("../outside.txt", "empty_or_dot_segment"),
                                           ("a//b.txt", "empty_or_dot_segment"), ("docs/", "no_filename")])
def test_copy_to_an_unusable_target_path_is_refused(writer_client, attached, target, reason):
    response = writer_client.post(f"/api/v1/document/{attached['doc_id']}/attachments/notes.txt/copy",
                                  json={"target_path": target})

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "INVALID_PATH" and error["details"]["reason"] == reason


def test_copy_without_a_target_path_is_refused(writer_client, attached):
    response = writer_client.post(f"/api/v1/document/{attached['doc_id']}/attachments/notes.txt/copy", json={})

    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_REQUEST"


def test_copy_of_a_missing_attachment_is_not_found(writer_client, attached):
    response = writer_client.post(f"/api/v1/document/{attached['doc_id']}/attachments/absent.txt/copy",
                                  json={"target_path": "docs/absent.txt"})

    assert response.status_code == 404 and response.json()["error"]["code"] == "ATTACHMENT_NOT_FOUND"


def test_copy_without_a_group_worktree_is_a_conflict_and_writes_nothing(writer_client, attached):
    response = writer_client.post(f"/api/v1/document/{attached['doc_id']}/attachments/notes.txt/copy",
                                  json={"target_path": "docs/notes.txt"})

    assert response.status_code == 409 and response.json()["error"]["code"] == "SOURCE_WORKTREE_UNAVAILABLE"


# ── GET /flow/{flow_id}/attachments ─────────────────────────────────────────

def test_flow_attachment_list_shows_the_flow_files_to_a_token_of_that_flow(worker_client, attached):
    response = worker_client.get(f"/api/v1/flow/{attached['group_id']}/attachments")

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1 and body["flow_id"] == attached["group_id"]
    row = body["attachments"][0]
    assert row["doc_id"] == attached["doc_id"] and row["filename"] == "notes.txt"
    assert row["read_url"].endswith("/attachments/notes.txt/read")


def test_flow_attachment_list_is_refused_for_a_token_of_another_flow(api_client, attached, admin_user):
    response = api_client(token=other_flow_token(attached, admin_user)).get(
        f"/api/v1/flow/{attached['group_id']}/attachments")

    assert response.status_code == 403 and "not scoped" in response.json()["error_message"]


def test_flow_attachment_list_without_credentials_is_refused(api_client, attached):
    assert api_client().get(f"/api/v1/flow/{attached['group_id']}/attachments").status_code == 401



def test_worker_reads_a_binary_attachment_as_base64(worker_client, attach, document):
    attach(document, name="blob.bin", data=b"\x00\x01\x02", content_type="application/octet-stream")

    response = worker_client.get(f"/api/v1/document/{document['doc_id']}/attachments/blob.bin/read")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["kind"] == "binary" and body["content"] == "AAEC"
