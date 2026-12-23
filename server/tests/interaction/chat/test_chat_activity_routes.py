"""GET /api/v1/chat-activity/{doc_id} and POST /api/v1/chat-activity/{doc_id}/errors."""
import pytest

from testkit import seed
from testkit.seed import interaction_chat

BAD_QUERIES = [
    pytest.param({"from_seq": -1}, id="from-seq-negative"),
    pytest.param({"to_seq": "x"}, id="to-seq-text"),
    pytest.param({"unplaced": "maybe"}, id="unplaced-not-bool"),
    pytest.param({"run_id": ""}, id="run-id-empty"),
    pytest.param({"run_id": "x" * 192}, id="run-id-too-long"),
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


def test_command_runs_count_every_command_of_a_chat_past_the_row_limit(client, flow, chat, admin_user):
    other = seed.conversations.create_conversation(flow, admin_user)
    interaction_chat.command_request(other, admin_user, ai_run_id="aiv2_other", status="succeeded")
    for status in ("succeeded", "failed", "timed_out", "rejected"):
        interaction_chat.command_request(chat, admin_user, ai_run_id="aiv2_a", status=status)
    for _ in range(203):
        interaction_chat.command_request(chat, admin_user, ai_run_id="aiv2_b", status="succeeded")

    body = client.get(f"/api/v1/chat-activity/{chat['doc_id']}").json()

    assert len(body["commands"]) == 200 and {row["ai_run_id"] for row in body["commands"]} == {"aiv2_b"}
    first, second = body["command_runs"]
    assert (first["run_id"], first["total"]) == ("aiv2_a", 4)
    assert first["counts"] == {"succeeded": 1, "failed": 1, "timed_out": 1, "rejected": 1}
    assert (second["run_id"], second["total"], second["counts"]) == ("aiv2_b", 203, {"succeeded": 203})
    assert first["created_at"] and first["anchor_seq"] is None and first["anchor_state"] == "unresolved"


def test_activity_lists_every_open_command_past_the_row_limit_the_oldest_first(client, flow, chat, admin_user):
    other = seed.conversations.create_conversation(flow, admin_user)
    interaction_chat.command_request(other, admin_user, ai_run_id="aiv2_other")
    interaction_chat.command_request(chat, admin_user, ai_run_id="aiv2_a", status="failed")
    waiting = interaction_chat.command_request(chat, admin_user, ai_run_id="aiv2_a", args=("first.py",))
    running = interaction_chat.command_request(chat, admin_user, ai_run_id="aiv2_a", status="running")
    newest = [interaction_chat.command_request(chat, admin_user, ai_run_id="aiv2_a", status=status)["request_id"]
              for status in ["succeeded"] * 199 + ["pending_approval"]]
    path = f"/api/v1/chat-activity/{chat['doc_id']}"

    body = client.get(path).json()
    placed_only = client.get(path, params={"from_seq": 1, "unplaced": "false"}).json()

    assert [row["request_id"] for row in body["commands"]] == [waiting["request_id"], running["request_id"], *newest]
    assert (body["commands"][0]["status"], body["commands"][0]["command"]) == ("pending_approval", "python first.py")
    assert body["command_runs"][0]["counts"] == {"failed": 1, "pending_approval": 2, "running": 1, "succeeded": 199}
    assert placed_only["commands"] == []


def test_command_runs_carry_the_anchor_and_follow_the_same_window_as_commands(client, chat, admin_user):
    interaction_chat.command_request(chat, admin_user, ai_run_id="aiv2_placed", status="succeeded", run_start_seq=0)
    interaction_chat.command_request(chat, admin_user, ai_run_id="aiv2_unplaced", status="succeeded")
    path = f"/api/v1/chat-activity/{chat['doc_id']}"

    placed = client.get(path, params={"from_seq": 0, "unplaced": "false"}).json()["command_runs"]
    later = client.get(path, params={"from_seq": 1, "unplaced": "false"}).json()["command_runs"]
    both = client.get(path, params={"from_seq": 0}).json()["command_runs"]

    assert [(row["run_id"], row["anchor_seq"], row["anchor_position"], row["anchor_state"]) for row in placed] == [
        ("aiv2_placed", 0, "after", "run_start")]
    assert later == []
    assert {row["run_id"] for row in both} == {"aiv2_placed", "aiv2_unplaced"}


def test_activity_of_one_run_lists_only_its_commands_and_none_of_another_chat(client, flow, chat, admin_user):
    other = seed.conversations.create_conversation(flow, admin_user)
    interaction_chat.command_request(other, admin_user, ai_run_id="aiv2_other", status="succeeded")
    mine = [interaction_chat.command_request(chat, admin_user, ai_run_id="aiv2_a", status="succeeded")["request_id"]
            for _ in range(203)]
    interaction_chat.command_request(chat, admin_user, ai_run_id="aiv2_b", status="succeeded")
    path = f"/api/v1/chat-activity/{chat['doc_id']}"

    listed = client.get(path, params={"run_id": "aiv2_a"})
    foreign = client.get(path, params={"run_id": "aiv2_other"})

    assert listed.status_code == 200, listed.text
    assert [row["request_id"] for row in listed.json()["commands"]] == mine
    assert foreign.status_code == 200 and foreign.json()["commands"] == []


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
