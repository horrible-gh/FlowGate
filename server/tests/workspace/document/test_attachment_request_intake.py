"""The AI side of attachment requests: a live chat or card run sends one file and is answered at once."""
import json

import pytest

from flowgate.delivery.gate import run_folders
from testkit import seed
from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture
from testkit.fakes.interaction_chat import live_chat  # noqa: F401 -- fixture
from testkit.fakes.temp_folders import made_run_folders, no_default_temp  # noqa: F401 -- fixtures
from testkit.seed import delivery_gate
from testkit.seed import workspace_document_requests as requests_seed


def send(api_client, run, name="notes.txt", data=b"from the AI\n", **meta):
    data_part = {"meta": json.dumps(meta)} if meta else None
    return api_client(token=run.token).post("/api/v1/attachment-requests", files={"file": (name, data)}, data=data_part)


def code_of(response):
    return response.json()["error"]["code"]


def test_a_live_chat_run_stores_a_request_and_is_not_kept_waiting(api_client, client, chat_run):
    response = send(api_client, chat_run, note="build log")

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["status"] == "pending" and body["filename"] == "notes.txt" and body["target"]["node_key"] == "__flow__"
    assert "Do not wait" in body["message"]
    stored = client.get(f"/api/v1/attachment-requests/{body['request_id']}").json()["request"]
    assert stored["origin"] == "chat" and stored["ai_run_id"] == chat_run.run_id and stored["note"] == "build log"


def test_a_large_file_is_kept_in_the_work_folder_of_the_runs_flow(api_client, chat_flow, chat_run, no_default_temp,
                                                                  made_run_folders):
    root = run_folders.tmp_root(chat_flow["project_id"], chat_flow["group_id"])

    response = send(api_client, chat_run, data=b"x" * (1024 * 1024 + 1))

    assert response.status_code == 201, response.json()
    assert [(folder.parent, folder.name.split("-")[0]) for folder in made_run_folders] == [(root, "upload")]
    assert not made_run_folders[0].exists()


def test_a_chat_run_may_aim_at_a_card_of_its_flow(api_client, admin_user, chat_flow, start_run):
    keys = delivery_gate.gate_flow(chat_flow, admin_user)

    response = send(api_client, start_run(), target={"node_key": keys["root"]})

    assert response.status_code == 201, response.json()
    assert response.json()["target"]["node_key"] == keys["root"]


MALFORMED = [
    (None, {"meta": "{}"}, "the file part is required"),
    ({"file": ("a.txt", b"x")}, {"meta": "{not json"}, "meta is not valid JSON"),
    ({"file": ("a.txt", b"x")}, {"meta": json.dumps({"colour": "red"})}, "unknown field: colour"),
]


def test_a_malformed_upload_or_a_reserved_name_from_a_live_run_is_refused(api_client, chat_run):
    run_client = api_client(token=chat_run.token)

    for files, data, message in MALFORMED:
        response = run_client.post("/api/v1/attachment-requests", files=files, data=data)
        assert response.status_code == 422
        assert response.json()["error"] == {"code": "attachment_request_invalid", "message": message}
    reserved = run_client.post("/api/v1/attachment-requests", files={"file": ("__wp_pre_instruction__x.txt", b"x")})
    assert reserved.status_code == 422 and reserved.json()["error"]["code"] == "attachment_request_filename_reserved"


def test_a_card_worker_cannot_aim_elsewhere_or_at_a_card_that_is_gone(admin_user, document, flow):
    keys = delivery_gate.gate_flow(flow, admin_user)
    with pytest.raises(Exception) as fixed:
        requests_seed.create_request(flow, node_key=keys["root"], target={"node_key": keys["gate"]})
    with pytest.raises(Exception) as gone:
        requests_seed.create_request(flow, node_key="removed-card", target={"node_key": "removed-card"})

    assert (fixed.value.status, fixed.value.code) == (422, "attachment_request_target_fixed")
    assert (gone.value.status, gone.value.code) == (409, "attachment_target_unavailable")


def test_a_run_being_cancelled_cannot_send_a_request(api_client, chat_run):
    assert chat_run.cancel().status_code == 200

    response = send(api_client, chat_run)

    assert response.status_code == 409 and code_of(response) == "attachment_request_run_cancelled"


def test_a_request_without_a_run_token_is_unauthorized(api_client):
    response = api_client().post("/api/v1/attachment-requests", files={"file": ("a.txt", b"x")})

    assert response.status_code == 401, response.json()


def test_a_signed_in_person_cannot_send_a_request(client):
    response = client.post("/api/v1/attachment-requests", files={"file": ("a.txt", b"x")})

    assert response.status_code == 401 and response.json()["error"]["code"] == "attachment_request_unauthorized"


def test_a_card_token_without_a_run_answers_that_the_run_finished(api_client, document, admin_user):
    token = seed.tokens.issue_worker_token(document, admin_user)["raw_token"]

    response = api_client(token=token).post("/api/v1/attachment-requests", files={"file": ("a.txt", b"x")})

    assert response.status_code == 409 and response.json()["error"]["code"] == "attachment_request_run_finished"
