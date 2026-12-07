"""GET /api/v1/chat-activity/{doc_id} and POST /api/v1/chat-activity/{doc_id}/errors."""
import pytest

from testkit import seed
from testkit.seed import interaction_chat

BAD_QUERIES = [
    pytest.param({"from_seq": -1}, id="from-seq-negative"),
    pytest.param({"to_seq": "x"}, id="to-seq-text"),
    pytest.param({"unplaced": "maybe"}, id="unplaced-not-bool"),
]
BAD_ERRORS = [
    pytest.param({"id": "short"}, id="id-short"),
    pytest.param({"id": "bad id with spaces"}, id="id-with-spaces"),
    pytest.param({"code": "unknown_code"}, id="code-unknown"),
    pytest.param({"code": None}, id="code-null"),
]


def error_body(**fields):
    return {"id": "client-error-0001", "code": "send_failed", "message": "The send failed", **fields}


def test_activity_of_a_quiet_chat_is_empty_and_of_another_chat_is_not_mixed_in(client, flow, chat, admin_user):
    other = seed.conversations.create_conversation(flow, admin_user)
    interaction_chat.command_request(other, admin_user)

    response = client.get(f"/api/v1/chat-activity/{chat['doc_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["doc_id"] == chat["doc_id"]
    assert body["commands"] == [] and body["changes"] == [] and body["attachments"] == [] and body["errors"] == []


def test_activity_lists_commands_and_run_changes_and_windows_rows_without_an_anchor(client, chat, admin_user):
    request = interaction_chat.command_request(chat, admin_user, status="pending_approval")
    change = interaction_chat.run_change(chat, files=[{"path": "app.py", "status": "modified", "insertions": 2, "deletions": 1}])

    response = client.get(f"/api/v1/chat-activity/{chat['doc_id']}")
    window = client.get(f"/api/v1/chat-activity/{chat['doc_id']}", params={"from_seq": 1, "to_seq": 5})
    placed_only = client.get(f"/api/v1/chat-activity/{chat['doc_id']}",
                             params={"from_seq": 1, "to_seq": 5, "unplaced": "false"})

    assert response.status_code == 200
    body = response.json()
    assert [row["request_id"] for row in body["commands"]] == [request["request_id"]]
    assert body["commands"][0]["status"] == "pending_approval" and body["commands"][0]["command"] == "python ok.py"
    assert [row["run_id"] for row in body["changes"]] == [change["run_id"]]
    assert body["changes"][0]["files"][0]["path"] == "app.py" and body["changes"][0]["files_changed"] == 1
    assert len(window.json()["commands"]) == 1 and window.json()["from_seq"] == 1 and window.json()["to_seq"] == 5
    assert placed_only.status_code == 200 and placed_only.json()["commands"] == []


@pytest.mark.parametrize("params", BAD_QUERIES)
def test_activity_with_a_bad_query_is_a_422(client, chat, params):
    response = client.get(f"/api/v1/chat-activity/{chat['doc_id']}", params=params)

    assert response.status_code == 422, response.text


@pytest.mark.parametrize("who, status", [("anonymous_client", 401), ("outsider_client", 403)])
def test_activity_of_a_caller_without_the_right_is_refused(request, chat, who, status):
    caller = request.getfixturevalue(who)

    response = caller.get(f"/api/v1/chat-activity/{chat['doc_id']}")

    assert response.status_code == status, response.text


def test_activity_of_a_chat_or_document_that_is_not_there_is_a_404(client, flow, admin_user):
    note = seed.documents.create_document(flow, admin_user, type_code="N")

    missing = client.get(f"/api/v1/chat-activity/{flow['group_id']}.0099-CH")
    not_a_chat = client.get(f"/api/v1/chat-activity/{note['doc_id']}")

    assert missing.status_code == 404 and not_a_chat.status_code == 404, (missing.text, not_a_chat.text)


def test_error_record_is_stored_replayed_and_read_back_by_its_own_user_only(client, member_client, chat):
    stored = client.post(f"/api/v1/chat-activity/{chat['doc_id']}/errors", json=error_body(code="commit_required"))
    again = client.post(f"/api/v1/chat-activity/{chat['doc_id']}/errors", json=error_body(message="changed text"))
    read = client.get(f"/api/v1/chat-activity/{chat['doc_id']}")
    seen_by_member = member_client.get(f"/api/v1/chat-activity/{chat['doc_id']}")

    assert stored.status_code == 200, stored.text
    assert stored.json()["ok"] is True and stored.json()["replayed"] is False
    assert stored.json()["error"]["id"] == "client-error-0001" and stored.json()["error"]["tone"] == "warning"
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert again.json()["error"]["message"] == "The send failed"
    assert [row["id"] for row in read.json()["errors"]] == ["client-error-0001"]
    assert read.json()["errors"][0]["code"] == "commit_required"
    assert seen_by_member.status_code == 200 and seen_by_member.json()["errors"] == []


@pytest.mark.parametrize("change", BAD_ERRORS)
def test_error_record_with_a_bad_field_is_a_422(client, chat, change):
    response = client.post(f"/api/v1/chat-activity/{chat['doc_id']}/errors", json=error_body(**change))

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "conversation_invalid_request"


@pytest.mark.parametrize("who, status", [("anonymous_client", 401), ("outsider_client", 403)])
def test_error_record_of_a_caller_without_the_right_is_refused(request, chat, who, status):
    caller = request.getfixturevalue(who)

    response = caller.post(f"/api/v1/chat-activity/{chat['doc_id']}/errors", json=error_body())

    assert response.status_code == status, response.text


def test_error_record_of_a_chat_that_is_not_there_is_a_404(client, flow):
    response = client.post(f"/api/v1/chat-activity/{flow['group_id']}.0099-CH/errors", json=error_body())

    assert response.status_code == 404, response.text
