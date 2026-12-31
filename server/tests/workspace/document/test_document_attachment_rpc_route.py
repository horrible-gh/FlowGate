"""Attachment upload with the document named in the form: ``POST /api/v1/documents/attachments`` takes the form field
``doc_id`` and the file in ``file``. The per-document upload route is covered by test_document_attachments.py."""
import pytest

from testkit.fakes.temp_folders import no_default_temp, upload_spools  # noqa: F401 -- fixtures

NOTE = ("notes.txt", b"hello world\n", "text/plain")


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def upload(client, doc_id, name=NOTE[0], data=NOTE[1], content_type=NOTE[2]):
    return client.post("/api/v1/documents/attachments", data={"doc_id": doc_id}, files=[("file", (name, data, content_type))])


def test_upload_by_form_stores_the_file_under_the_named_document(client, document):
    response = upload(client, document["doc_id"])

    assert response.status_code == 201, response.text
    item = response.json()["data"]
    assert item["doc_id"] == document["doc_id"]
    assert (item["original_filename"], item["size"], item["content_type"]) == ("notes.txt", len(NOTE[1]), "text/plain")
    listed = client.get(f"/api/v1/documents/{document['doc_id']}/attachments").json()["data"]
    assert listed["count"] == 1


def test_a_large_file_by_form_keeps_its_temp_file_in_the_storage(storage_root, client, document, no_default_temp,
                                                                 upload_spools):
    data = b"x" * (1024 * 1024 + 1)

    response = upload(client, document["doc_id"], data=data)

    assert response.status_code == 201, response.text
    assert response.json()["data"]["size"] == len(data)
    [folder] = upload_spools.folders
    assert folder.name.startswith("upload-") and folder.parent.parent == storage_root / "runtime" / "server"
    assert upload_spools.spools[0].closed and list(folder.iterdir()) == []


def test_upload_without_a_file_is_an_input_error(client, document):
    response = client.post("/api/v1/documents/attachments", data={"doc_id": document["doc_id"]})

    assert response.status_code == 422, response.text


def test_upload_without_a_document_id_is_an_input_error(client):
    response = client.post("/api/v1/documents/attachments", files=[("file", NOTE)])

    assert response.status_code == 422, response.text


def test_upload_to_an_unknown_document_is_not_found(client, flow):
    response = upload(client, f"{flow['group_id']}.9999-T")

    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "DOCUMENT_NOT_FOUND"


def test_upload_by_a_user_with_no_role_on_the_project_is_forbidden(outsider_client, document):
    response = upload(outsider_client, document["doc_id"])

    assert response.status_code == 403, response.text


def test_upload_under_a_reserved_work_plan_name_is_refused(client, document):
    response = upload(client, document["doc_id"], name="__wp_pre_instruction__notes.txt")

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "INVALID_FILENAME"


def test_upload_into_an_archived_flow_is_refused(client, flow, document, admin_user):
    from flowgate.workspace.project.repository import groups

    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    response = upload(client, document["doc_id"])

    assert response.status_code == 409, response.text
    assert response.json()["error"]["details"]["reason"] == "flow_archived"


def test_upload_while_an_ai_run_owns_the_flow_is_refused_as_not_mutable(client, document, ai_running):
    ai_running()

    response = upload(client, document["doc_id"])

    assert response.status_code == 409, response.text
    assert response.json()["error"]["details"]["reason"] == "group_ai_running"


def test_upload_without_a_session_is_unauthorized(api_client, document):
    response = upload(api_client(), document["doc_id"])

    assert response.status_code == 401, response.text
