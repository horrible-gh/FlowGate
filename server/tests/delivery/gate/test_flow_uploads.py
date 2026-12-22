"""flowgate.delivery.gate.flow_uploads: a large file of a Flow upload is kept in the Flow's work folder while it is read."""
import json
from sqlite3 import OperationalError

import anyio
import pytest
from fastapi import APIRouter, FastAPI, File, HTTPException, UploadFile

from flowgate.delivery.gate import run_folders
from flowgate.delivery.gate.flow_uploads import FlowUploadRoute, of_flow
from testkit import seed
from testkit.fakes.temp_folders import failing_work_folder, made_run_folders, no_default_temp  # noqa: F401 -- fixtures
from testkit.seed import workspace_conversation as chats

LARGE = b"x" * (1024 * 1024 + 1)
PNG = chats.png_bytes(3, 2)


@pytest.fixture(autouse=True)
def own_storage(storage_root):
    return storage_root


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="T", title="Deploy instruction")


def attachments(flow):
    return f"/api/v1/flows/{flow['group_id']}/attachments"


def tmp_root(flow):
    return run_folders.tmp_root(flow["project_id"], flow["group_id"])


def assert_used_and_gone(made, flow, count=1):
    assert [(folder.parent, folder.name.split("-")[0]) for folder in made] == [(tmp_root(flow), "upload")] * count
    assert list(tmp_root(flow).iterdir()) == []


def test_a_large_flow_attachment_never_uses_the_default_temp_folder(client, flow, document, no_default_temp,
                                                                    made_run_folders):
    response = client.post(attachments(flow), files={"file": ("a.bin", LARGE)}, data={"conflict": "ask"})

    assert response.status_code == 201, response.json()
    assert client.get(f"{attachments(flow)}/{response.json()['key']}").content == LARGE
    assert_used_and_gone(made_run_folders, flow)


def test_a_small_file_makes_no_folder(client, flow, document, made_run_folders):
    response = client.post(attachments(flow), files={"file": ("a.txt", b"one")})

    assert response.status_code == 201 and made_run_folders == []


def test_large_files_of_a_document_each_get_a_folder(client, flow, document, no_default_temp, made_run_folders):
    response = client.post(f"/api/v1/documents/{document['doc_id']}/attachments",
                           files=[("file", ("a.bin", LARGE)), ("file", ("b.bin", LARGE))])

    assert response.status_code == 201, response.json()
    assert_used_and_gone(made_run_folders, flow, count=2)


def test_a_large_message_image_never_uses_the_default_temp_folder(client, flow, no_default_temp, made_run_folders):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/message-images",
                           files={"file": ("shot.png", PNG + LARGE, "image/png")})

    assert response.status_code == 200, response.json()
    assert_used_and_gone(made_run_folders, flow)


def test_a_refused_upload_leaves_nothing(client, flow, document, no_default_temp, made_run_folders):
    refused = client.post(attachments(flow), files={"file": ("a.bin", LARGE)}, data={"conflict": "other"})
    invalid = client.post(attachments(flow), files={"other": ("a.bin", LARGE)})
    nul = client.post(attachments(flow), files={"file": ("a.bin", LARGE)}, data={"key": "a\x00b"})

    assert refused.status_code == 422 and refused.json()["error"]["code"] == "INVALID_REQUEST"
    assert invalid.status_code == 422
    assert nul.status_code == 422 and "NUL" in str(nul.json())
    assert_used_and_gone(made_run_folders, flow, count=3)


FILE_PART = b"--b\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.bin\"\r\n\r\n"
LARGE_PART = {"type": "http.request", "body": FILE_PART + LARGE, "more_body": True}
END = {"type": "http.request", "body": b"\r\n--b--\r\n"}
UNNAMED_PART = {"type": "http.request", "body": b"\r\n--b\r\nContent-Disposition: form-data\r\n\r\nx\r\n--b--\r\n"}


def send_upload(find, incoming):
    """Send the messages of ``incoming`` to an upload route of ``find``; answers the status and the body."""
    app = FastAPI()
    router = APIRouter(route_class=FlowUploadRoute)

    @router.post("/files")
    @of_flow(find)
    def receive_file(file: UploadFile = File(...)):
        return {"size": file.size}

    app.include_router(router)
    answered = []

    async def receive():
        return next(incoming)

    async def send(message):
        answered.append(message)

    anyio.run(app, {"type": "http", "method": "POST", "path": "/files", "query_string": b"",
                    "headers": [(b"content-type", b"multipart/form-data; boundary=b")]}, receive, send)
    return answered[0]["status"], json.loads(answered[1]["body"])


@pytest.mark.parametrize("last, detail", [
    (UNNAMED_PART, 'The Content-Disposition header field "name" must be provided.'),
    ({"type": "http.disconnect"}, "There was an error parsing the body"),
], ids=["malformed", "disconnected"])
def test_a_form_that_breaks_off_after_a_large_file_leaves_nothing(flow, no_default_temp, made_run_folders, last, detail):
    assert send_upload(lambda request: flow, iter([LARGE_PART, last])) == (400, {"detail": detail})
    assert_used_and_gone(made_run_folders, flow)


@pytest.mark.parametrize("error, status", [
    (run_folders.NoWorkFolder("the project has no name"), 500), (OperationalError("database is locked"), 503),
], ids=["no-folder", "database-lost"])
def test_an_upload_to_a_flow_whose_folder_cannot_be_told_fails(client, flow, document, no_default_temp,
                                                               made_run_folders, failing_work_folder, error, status):
    failing_work_folder(error)

    response = client.post(attachments(flow), files={"file": ("a.bin", LARGE)})

    assert response.status_code == status and made_run_folders == []


def test_the_form_is_not_read_when_the_folder_cannot_be_told(flow, made_run_folders, failing_work_folder):
    failing_work_folder(run_folders.NoWorkFolder("the project has no name"))
    incoming = iter([LARGE_PART, END])

    with pytest.raises(run_folders.NoWorkFolder):
        send_upload(lambda request: flow, incoming)

    assert list(incoming) == [LARGE_PART, END] and made_run_folders == []


def test_the_form_is_not_read_when_the_database_cannot_tell_the_flow(made_run_folders):
    def find(request):
        raise OperationalError("database is locked")

    incoming = iter([LARGE_PART, END])

    with pytest.raises(OperationalError):
        send_upload(find, incoming)

    assert list(incoming) == [LARGE_PART, END] and made_run_folders == []


def test_a_lookup_that_refuses_the_request_is_no_known_flow(made_run_folders):
    def find(request):
        raise HTTPException(404, "scenario_not_found")

    assert send_upload(find, iter([LARGE_PART, END])) == (200, {"size": len(LARGE)})
    assert made_run_folders == []


def test_an_unknown_flow_makes_no_folder(client, flow, made_run_folders):
    response = client.post(f"/api/v1/flows/{flow['group_id']}9/attachments", files={"file": ("a.bin", LARGE)})

    assert response.status_code == 404 and made_run_folders == []
