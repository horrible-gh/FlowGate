"""flowgate.delivery.gate.flow_uploads: a large file of a Flow upload is kept in the Flow's work folder while it is read."""
import json
from sqlite3 import OperationalError

import anyio
import pytest
import starlette.requests
from fastapi import APIRouter, FastAPI, File, HTTPException, UploadFile

from flowgate.app.http import upload_temp
from flowgate.delivery.gate import run_folders
from flowgate.delivery.gate.flow_uploads import FlowUploadRoute, of_flow
from flowgate.flow.card.scenario import service as scenarios
from testkit import seed
from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.interaction_chat import live_chat  # noqa: F401 -- fixture
from testkit.fakes.temp_folders import (  # noqa: F401 -- fixtures
    failing_work_folder, made_run_folders, no_default_temp, upload_spools)
from testkit.fakes.workspace_voice import voice, wav_bytes  # noqa: F401 -- voice is a fixture
from testkit.seed import delivery_verify, flow_card
from testkit.seed import workspace_conversation as chats

LARGE = b"x" * (1024 * 1024 + 1)
PNG = chats.png_bytes(3, 2)
AUDIO = wav_bytes(40)  # 40 seconds: more than 1 MiB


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


def assert_used_and_gone(made, flow, count=1, then=()):
    """The Flow's work folder held the ``count`` upload folders, then those of ``then``, and holds nothing now."""
    assert [(folder.parent, folder.name.split("-")[0]) for folder in made] == [
        (tmp_root(flow), kind) for kind in ["upload"] * count + list(then)]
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
    app.add_middleware(upload_temp.CloseUploads)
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


def test_a_large_message_text_of_a_flow_is_kept_in_its_work_folder(client, flow, no_default_temp, made_run_folders,
                                                                   upload_spools):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/message-texts",
                           files={"file": ("long.txt", LARGE, "text/plain")})

    assert response.status_code == 200, response.text
    assert_used_and_gone(made_run_folders, flow)
    assert upload_spools.spools == []


def test_a_large_message_audio_of_a_flow_is_kept_in_its_work_folder(client, flow, voice, no_default_temp,
                                                                    made_run_folders, upload_spools):
    voice.ready("fake-whisper", "base")

    response = client.post(f"/api/v1/flows/{flow['group_id']}/message-audio",
                           files={"file": ("voice.wav", AUDIO, "audio/wav")})

    assert response.status_code == 200, response.json()
    assert_used_and_gone(made_run_folders, flow, then=["voice", "voice"])
    assert upload_spools.spools == []


def test_a_large_transcription_for_a_flow_is_kept_in_its_work_folder(client, flow, voice, no_default_temp,
                                                                     made_run_folders, upload_spools):
    voice.ready("fake-whisper", "base")

    response = client.post("/api/v1/voice/transcriptions", params={"flow_id": flow["group_id"]},
                           files={"file": ("voice.wav", AUDIO, "audio/wav")})

    assert response.status_code == 200, response.json()
    assert_used_and_gone(made_run_folders, flow, then=["voice"])
    assert upload_spools.spools == []


@pytest.fixture
def chat_run(live_chat, worktree_flow, admin_user):
    chat = seed.conversations.create_conversation(worktree_flow, admin_user)
    return live_chat(worktree_flow, chat, mode="read_only")


def test_a_large_attachment_request_is_kept_in_the_work_folder_of_the_runs_flow(
        api_client, worktree_flow, chat_run, no_default_temp, made_run_folders, upload_spools):
    response = api_client(token=chat_run.token).post("/api/v1/attachment-requests", files={"file": ("a.bin", LARGE)})

    assert response.status_code == 201, response.json()
    assert_used_and_gone(made_run_folders, worktree_flow)
    assert upload_spools.spools == []


@pytest.fixture
def spec_ts(flow, admin_user):
    return delivery_verify.create_ts(flow, admin_user, delivery_verify.SPEC_BODY)


def test_a_large_test_case_evidence_is_kept_in_the_work_folder_of_the_flow(
        client, flow, spec_ts, no_default_temp, made_run_folders, upload_spools):
    response = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/evidence",
                           files={"file": ("out.txt", LARGE, "text/plain")}, data={"kind": "output", "attempt": "1"})

    assert response.status_code == 201, response.text
    assert_used_and_gone(made_run_folders, flow)
    assert upload_spools.spools == []


@pytest.fixture
def scenario_run(card_flow, admin_user):
    card = flow_card.test_card(card_flow, admin_user)
    scenario, _ = scenarios.ensure_scenario(card_flow["group_id"], card["node_key"], by=admin_user["user_id"])
    case, = scenarios.register_cases(scenario, [{"case_label": "TC-001", "title": "A list", "check_method": "manual",
                                                 "checker": "ai", "procedure": "open the page",
                                                 "expected": "a list"}], by="ai")
    actor = {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}
    run, = scenarios.start_runs(scenario, [case["case_id"]], actor)
    return run


def test_a_large_scenario_evidence_is_kept_in_the_work_folder_of_the_flow(
        client, card_flow, scenario_run, no_default_temp, made_run_folders, upload_spools):
    response = client.post(f"/api/v1/test-case-runs/{scenario_run['exec_id']}/evidence", data={"kind": "screenshot"},
                           files={"file": ("page.bin", LARGE)})

    assert response.status_code == 201, response.text
    assert_used_and_gone(made_run_folders, card_flow)
    assert upload_spools.spools == []


def assert_kept_in_the_storage(kept, storage_root):
    [folder] = set(kept.folders)
    assert folder.name.startswith("upload-") and folder.parent.parent == storage_root / "runtime" / "server"
    assert all(spool.closed for spool in kept.spools) and list(folder.iterdir()) == []


def test_the_app_reads_multipart_forms_with_the_upload_parser(app):
    assert starlette.requests.MultiPartParser is upload_temp.UploadParser


# The access boundary refuses a Flow or document it does not know before the form is read.
@pytest.mark.parametrize("path, fields", [
    ("/api/v1/documents/no-such/attachments", {}),
    ("/api/v1/flows/no-such/attachments", {}),
    ("/api/v1/flows/no-such/message-images", {}),
    ("/api/v1/flows/no-such/message-texts", {}),
    ("/api/v1/flows/no-such/message-audio", {}),
    ("/api/v1/voice/transcriptions?flow_id=no-such", {}),
    ("/api/v1/documents/no-such/test-spec/cases/TC-001/evidence", {"kind": "output", "attempt": "1"}),
])
def test_a_large_file_for_an_unknown_target_is_refused_before_it_is_read(client, no_default_temp, made_run_folders,
                                                                         upload_spools, path, fields):
    response = client.post(path, files={"file": ("a.bin", LARGE)}, data=fields)

    assert response.status_code == 404, response.text
    assert upload_spools.spools == [] and made_run_folders == []


# Addresses whose request names no Flow and is still read.
@pytest.mark.parametrize("path, fields", [
    ("/api/v1/attachment-requests", {}),
    ("/api/v1/voice/transcriptions", {}),
    ("/api/v1/voice/test", {}),
    ("/api/v1/voice/streams/no-such/chunks?index=0", {}),
    ("/api/v1/test-case-runs/no-such/evidence", {"kind": "screenshot"}),
])
def test_a_large_file_of_no_known_flow_is_kept_in_the_storage(client, storage_root, no_default_temp, made_run_folders,
                                                              upload_spools, path, fields):
    response = client.post(path, files={"file": ("a.bin", LARGE)}, data=fields)

    assert "parsing the body" not in response.text and "TEMP_FOLDER" not in response.text, response.text
    assert len(upload_spools.spools) == 1 and made_run_folders == []
    assert_kept_in_the_storage(upload_spools, storage_root)


@pytest.mark.parametrize("path", ["/api/v1/voice/transcriptions", "/api/v1/voice/test"])
def test_a_large_audio_of_no_flow_is_transcribed_from_a_file_in_the_storage(
        client, storage_root, voice, no_default_temp, made_run_folders, upload_spools, path):
    voice.ready("fake-whisper", "base")

    response = client.post(path, files={"file": ("voice.wav", AUDIO, "audio/wav")})

    assert response.status_code == 200 and response.json()["text"] == voice.transcript, response.json()
    assert len(upload_spools.spools) == 1 and made_run_folders == []
    assert_kept_in_the_storage(upload_spools, storage_root)


@pytest.mark.parametrize("last, detail", [
    (UNNAMED_PART, 'The Content-Disposition header field "name" must be provided.'),
    ({"type": "http.disconnect"}, "There was an error parsing the body"),
], ids=["malformed", "disconnected"])
def test_a_broken_form_of_no_known_flow_closes_its_large_file(app, storage_root, no_default_temp, upload_spools, last,
                                                              detail):
    assert send_upload(lambda request: None, iter([LARGE_PART, last])) == (400, {"detail": detail})
    assert len(upload_spools.spools) == 1
    assert_kept_in_the_storage(upload_spools, storage_root)


def test_an_upload_the_lookup_knows_no_flow_for_is_kept_in_the_storage(app, storage_root, no_default_temp,
                                                                      upload_spools):
    assert send_upload(lambda request: None, iter([LARGE_PART, END])) == (200, {"size": len(LARGE)})
    assert len(upload_spools.spools) == 1
    assert_kept_in_the_storage(upload_spools, storage_root)


# A route with a file argument and one without.
@pytest.mark.parametrize("method, path", [("POST", "/api/v1/voice/test"), ("GET", "/api/v1/projects")])
def test_an_upload_without_a_temp_folder_fails_and_no_other_place_is_used(client, storage_root, no_default_temp,
                                                                          upload_spools, method, path):
    (storage_root / "runtime").write_text("a file in the way")

    response = client.request(method, path, files={"file": ("a.bin", LARGE)})

    assert response.status_code == 500 and response.json() == {"detail": "TEMP_FOLDER_UNAVAILABLE"}
    assert upload_spools.spools == []
