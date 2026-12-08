"""Console attachment routes: upload, list, download, read and delete (copy is in test_document_attachment_copy.py)."""
import hashlib

import pytest

from testkit import seed

ROUTES = [("POST", ""), ("GET", ""), ("GET", "/notes.txt"), ("DELETE", "/notes.txt"),
          ("GET", "/notes.txt/read"), ("POST", "/notes.txt/copy")]


def url(document, suffix=""):
    return f"/api/v1/documents/{document['doc_id']}/attachments{suffix}"


def upload(client, document, name="notes.txt", data=b"hello world\n", content_type="text/plain"):
    response = client.post(f"/api/v1/documents/{document['doc_id']}/attachments", files=[("file", (name, data, content_type))])
    assert response.status_code == 201, response.json()
    return response.json()["data"]


def call(client, method, path):
    kwargs = {"json": {"target_path": "docs/notes.txt"}} if path.endswith("/copy") else {}
    if method == "POST" and not path.endswith("/copy"):
        kwargs = {"files": [("file", ("notes.txt", b"x", "text/plain"))]}
    return client.request(method, path, **kwargs)


def test_uploaded_attachment_is_listed_with_its_metadata(client, document):
    upload(client, document)

    body = client.get(f"/api/v1/documents/{document['doc_id']}/attachments").json()["data"]

    assert body["doc_id"] == document["doc_id"] and body["count"] == 1
    item = body["attachments"][0]
    assert item["filename"] == "notes.txt" and item["size"] == len(b"hello world\n")
    assert item["content_type"] == "text/plain"


def test_upload_takes_several_files_in_one_request(client, document):
    response = client.post(f"/api/v1/documents/{document['doc_id']}/attachments", files=[("file", ("a.txt", b"a", "text/plain")),
                                                 ("file", ("b.txt", b"b", "text/plain"))])

    assert response.status_code == 201
    listed = client.get(f"/api/v1/documents/{document['doc_id']}/attachments").json()["data"]
    assert sorted(item["filename"] for item in listed["attachments"]) == ["a.txt", "b.txt"]


def test_upload_of_a_taken_name_keeps_both_files(client, document):
    upload(client, document, data=b"first")
    upload(client, document, data=b"second")

    names = [item["filename"] for item in client.get(f"/api/v1/documents/{document['doc_id']}/attachments").json()["data"]["attachments"]]

    assert len(names) == 2 and "notes.txt" in names


def test_list_of_a_document_without_attachments_is_empty(client, document):
    response = client.get(f"/api/v1/documents/{document['doc_id']}/attachments")

    assert response.status_code == 200
    assert response.json()["data"]["attachments"] == [] and response.json()["data"]["count"] == 0


def test_download_returns_the_bytes_with_safe_headers(client, document):
    upload(client, document, data=b"hello world\n")

    response = client.get(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt")

    assert response.status_code == 200 and response.content == b"hello world\n"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "notes.txt" in response.headers["content-disposition"]


def test_download_never_serves_a_page_the_browser_would_render(client, document):
    upload(client, document, name="page.html", data=b"<script>1</script>", content_type="text/html")

    response = client.get(f"/api/v1/documents/{document['doc_id']}/attachments/page.html")

    assert response.status_code == 200 and response.headers["content-type"] == "application/octet-stream"


def test_read_returns_text_content(client, document):
    upload(client, document)

    body = client.get(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt/read").json()["data"]

    assert body["kind"] == "text" and body["content"] == "hello world\n" and body["truncated"] is False
    assert body["encoding"] == "utf-8" and body["content_encoding"] == "identity"


def test_read_returns_binary_content_as_base64(client, document):
    upload(client, document, name="blob.bin", data=b"\x00\x01\x02", content_type="application/octet-stream")

    body = client.get(f"/api/v1/documents/{document['doc_id']}/attachments/blob.bin/read").json()["data"]

    assert body["kind"] == "binary" and body["content_encoding"] == "base64" and body["content"] == "AAEC"


def test_read_in_base64_mode_encodes_text_too(client, document):
    upload(client, document, data=b"abc")

    body = client.get(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt/read", params={"mode": "base64"}).json()["data"]

    assert body["kind"] == "binary" and body["content"] == "YWJj"


def test_read_in_text_mode_of_undecodable_bytes_is_refused(client, document):
    upload(client, document, name="latin.txt", data=b"caf\xe9")

    response = client.get(f"/api/v1/documents/{document['doc_id']}/attachments/latin.txt/read", params={"mode": "text"})

    assert response.status_code == 415 and response.json()["error"]["code"] == "INVALID_TEXT_ENCODING"


def test_read_with_another_encoding_decodes_with_it(client, document):
    upload(client, document, name="latin.txt", data=b"caf\xe9")

    body = client.get(f"/api/v1/documents/{document['doc_id']}/attachments/latin.txt/read", params={"mode": "text", "encoding": "latin-1"}).json()["data"]

    assert body["content"] == "café" and body["encoding"] == "iso8859-1"


@pytest.mark.parametrize("params", [{"mode": "zip"}, {"encoding": "no-such-codec"}])
def test_read_with_a_bad_option_is_refused(client, document, params):
    upload(client, document)

    response = client.get(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt/read", params=params)

    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_REQUEST"


def test_delete_removes_the_attachment(client, document):
    upload(client, document)

    response = client.delete(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt")

    assert response.status_code == 200
    assert client.get(f"/api/v1/documents/{document['doc_id']}/attachments").json()["data"]["attachments"] == []
    assert client.get(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt").status_code == 404


@pytest.mark.parametrize("method,suffix", [("GET", "/absent.txt"), ("DELETE", "/absent.txt"),
                                           ("GET", "/absent.txt/read")])
def test_missing_attachment_is_not_found(client, document, method, suffix):
    response = client.request(method, url(document, suffix))

    assert response.status_code == 404 and response.json()["error"]["code"] == "ATTACHMENT_NOT_FOUND"


@pytest.mark.parametrize("method,suffix", ROUTES)
def test_attachment_routes_of_a_missing_document_are_not_found(client, flow, method, suffix):
    response = call(client, method, f"/api/v1/documents/{flow['group_id']}.0099-T/attachments{suffix}")

    assert response.status_code == 404 and response.json() == {"detail": "Resource not found"}


@pytest.mark.parametrize("method,suffix", ROUTES)
def test_attachment_routes_without_credentials_are_refused(api_client, document, method, suffix):
    assert call(api_client(), method, url(document, suffix)).status_code == 401


@pytest.mark.parametrize("method,suffix", ROUTES)
def test_attachment_routes_without_project_membership_are_refused(api_client, outsider, document, method, suffix):
    response = call(api_client(outsider), method, url(document, suffix))

    assert response.status_code == 403


def test_upload_without_a_file_part_is_refused(client, document):
    assert client.post(f"/api/v1/documents/{document['doc_id']}/attachments", data={"note": "x"}).status_code == 422


def test_upload_with_too_many_parts_is_refused(client, document):
    files = [("file", (f"f{n}.txt", b"x", "text/plain")) for n in range(21)]

    response = client.post(f"/api/v1/documents/{document['doc_id']}/attachments", files=files)

    assert response.status_code == 422 and response.json()["error"]["details"]["limit"] == 20


def test_changes_in_an_archived_flow_are_refused_but_reads_stay_open(client, flow, document, admin_user):
    from flowgate.workspace.project.repository import groups

    upload(client, document)
    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    refused = [client.post(f"/api/v1/documents/{document['doc_id']}/attachments", files=[("file", ("late.txt", b"x", "text/plain"))]),
               client.delete(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt")]

    assert [r.status_code for r in refused] == [409, 409]
    assert refused[0].json()["error"] == {"code": "DOCUMENT_NOT_MUTABLE", "message": refused[0].json()["error"]["message"],
                                          "details": {"doc_id": document["doc_id"], "reason": "flow_archived"}}
    assert client.get(f"/api/v1/documents/{document['doc_id']}/attachments").json()["data"]["count"] == 1
    assert client.get(f"/api/v1/documents/{document['doc_id']}/attachments/notes.txt").status_code == 200



def test_zero_byte_upload_is_accepted_with_the_empty_hash(client, document):
    response = client.post(url(document), files=[("file", ("empty.txt", b"", "text/plain"))])

    assert response.status_code == 201
    item = response.json()["data"]["attachments"][0]
    assert item["size"] == 0 and item["content_sha256"] == hashlib.sha256(b"").hexdigest()
    assert client.get(url(document, "/empty.txt")).content == b""


def test_backslash_path_in_a_file_name_is_cut_down_to_the_last_part(client, document):
    response = client.post(url(document), files=[("file", ("..\\..\\etc\\passwd", b"x", "text/plain"))])

    assert response.status_code == 201
    assert response.json()["data"]["attachments"][0]["filename"] == "passwd"
    assert client.get(url(document, "/passwd")).content == b"x"


def test_trailing_dot_is_dropped_before_the_type_is_read(client, document):
    response = client.post(url(document), files=[("file", ("report.txt.", b"b", "application/octet-stream"))])

    item = response.json()["data"]["attachments"][0]
    assert response.status_code == 201 and item["filename"] == "report.txt" and item["content_type"] == "text/plain"


def test_a_script_is_stored_and_served_as_plain_bytes(client, document):
    upload(client, document, name="build.js", data=b"alert(1)", content_type="text/javascript")

    response = client.get(url(document, "/build.js"))

    assert response.status_code == 200 and response.content == b"alert(1)"
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment;")


def test_download_names_a_hangul_file_in_the_rfc5987_form_and_carries_an_etag(client, document):
    upload(client, document, name="요구사항.xlsx", data=b"x", content_type="application/octet-stream")

    response = client.get(url(document, "/요구사항.xlsx"))

    disposition = response.headers["content-disposition"]
    assert response.status_code == 200 and "filename*=UTF-8''" in disposition and 'filename="' not in disposition
    assert response.headers["etag"].startswith('"sha256-')


MIB = 1048576


def set_upload_limit_mb(value):
    """The system setting attach_upload_max_mb (applies to the next call, no restart)."""
    from flowgate.account.settings.repository import system_settings

    system_settings.set_value("attach_upload_max_mb", str(value), "integer")


def test_upload_over_the_size_limit_is_refused_and_stores_nothing(client, document):
    set_upload_limit_mb(1)

    response = client.post(url(document), files=[("file", ("big.bin", b"x" * (MIB + 1), "application/octet-stream"))])

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "ATTACHMENT_TOO_LARGE"
    assert response.json()["error"]["details"]["limit_bytes"] == MIB
    assert client.get(url(document)).json()["data"]["count"] == 0


def test_upload_at_the_size_limit_passes(client, document):
    set_upload_limit_mb(1)

    assert upload(client, document, name="exact.bin", data=b"x" * MIB)["attachments"][0]["size"] == MIB


def test_the_upload_limit_follows_the_setting_without_a_restart(client, document):
    from flowgate.workspace.document.attachments import upload_limit

    assert upload_limit.get_max_bytes() == 20 * MIB  # no row -> 20 MB default
    set_upload_limit_mb(1)
    refused = client.post(url(document), files=[("file", ("a.bin", b"x" * (MIB + 1), "application/octet-stream"))])
    set_upload_limit_mb(2)
    accepted = client.post(url(document), files=[("file", ("a.bin", b"x" * (MIB + 1), "application/octet-stream"))])

    assert refused.status_code == 413 and accepted.status_code == 201


def save_upload_limit_through_settings(client, value):
    """Saved the way the System > General screen saves it: PATCH /system/settings."""
    response = client.patch("/api/v1/system/settings", json={"updates": {"attach_upload_max_mb": value}})
    assert response.status_code == 200 and response.json()["updated"][0]["setting_value"] == value


def test_limit_saved_through_settings_5mb_refuses_over_and_50mb_takes_21mb(client, document):
    save_upload_limit_through_settings(client, "5")
    refused = client.post(url(document), files=[("file", ("over.bin", b"x" * (5 * MIB + 1), "application/octet-stream"))])
    save_upload_limit_through_settings(client, "50")
    accepted = client.post(url(document), files=[("file", ("big.bin", b"x" * (21 * MIB), "application/octet-stream"))])

    assert refused.status_code == 413 and refused.json()["error"]["code"] == "ATTACHMENT_TOO_LARGE"
    assert refused.json()["error"]["details"]["limit_bytes"] == 5 * MIB
    assert accepted.status_code == 201, accepted.json()
    assert accepted.json()["data"]["attachments"][0]["size"] == 21 * MIB


def test_read_over_the_ceiling_is_refused_whole_and_at_the_ceiling_it_passes(client, document):

    # The AI read ceiling is the upload ceiling (attach_upload_max_mb).
    set_upload_limit_mb(1)
    upload(client, document, name="exact.txt", data=b"x" * MIB)
    set_upload_limit_mb(2)
    upload(client, document, name="big.txt", data=b"x" * (MIB + 1))
    set_upload_limit_mb(1)

    exact = client.get(url(document, "/exact.txt/read"), params={"mode": "base64"})
    big = client.get(url(document, "/big.txt/read"))

    assert exact.status_code == 200 and exact.json()["data"]["kind"] == "binary"
    assert big.status_code == 413 and big.json()["error"]["code"] == "READ_TOO_LARGE"
    assert big.json()["error"]["details"]["limit_bytes"] == MIB
