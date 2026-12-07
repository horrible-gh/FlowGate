"""POST /api/v1/chat-commands/{request_id}/decision on stored requests: who may decide and which transitions fit a state.

Transition table of a command request (the rows here are stored without a live run behind them):

    pending_approval -> rejected | cancelled          (approve closes it: the run it waited in is gone)
    approved, running -> cancelled                    (the user's cancel)
    rejected, cancelled, succeeded, failed, timed_out -> nothing (cancel of a cancelled request answers it again)
"""
import pytest

from testkit.seed import interaction_chat

TERMINAL = ["rejected", "cancelled", "succeeded", "failed", "timed_out"]
BAD_DECISIONS = [
    pytest.param({"decision": "maybe"}, id="unknown"),
    pytest.param({"decision": ""}, id="empty"),
    pytest.param({"decision": None}, id="null"),
    pytest.param({}, id="missing"),
]


@pytest.fixture
def stored_rows(client, chat):
    """``stored_rows()`` -> the chat's command rows by request id, read through the activity route."""
    def read() -> dict:
        response = client.get(f"/api/v1/chat-activity/{chat['doc_id']}")
        assert response.status_code == 200, response.text
        return {row["request_id"]: row for row in response.json()["commands"]}

    return read


def test_reject_cancel_and_approve_close_a_pending_request_each_its_own_way(client, chat, admin_user, stored_rows):
    rejected = interaction_chat.command_request(chat, admin_user)
    cancelled = interaction_chat.command_request(chat, admin_user)
    orphaned = interaction_chat.command_request(chat, admin_user)

    reject = client.post(f"/api/v1/chat-commands/{rejected['request_id']}/decision", json={"decision": "reject"})
    cancel = client.post(f"/api/v1/chat-commands/{cancelled['request_id']}/decision", json={"decision": "cancel"})
    approve = client.post(f"/api/v1/chat-commands/{orphaned['request_id']}/decision", json={"decision": "approve"})

    assert reject.status_code == 200, reject.text
    assert reject.json()["ok"] is True and reject.json()["request"]["status"] == "rejected"
    assert reject.json()["request"]["decision_source"] == "user" and reject.json()["request"]["decided_by"] == admin_user["user_id"]
    assert cancel.status_code == 200 and cancel.json()["request"]["status"] == "cancelled"
    assert cancel.json()["request"]["error_code"] == "chat_command_cancelled_by_user"
    assert approve.status_code == 409, approve.text
    assert approve.json()["error"]["code"] == "chat_command_run_finished"
    rows = stored_rows()
    assert rows[orphaned["request_id"]]["status"] == "cancelled"
    assert rows[orphaned["request_id"]]["error_code"] == "chat_command_run_finished"


@pytest.mark.parametrize("status", ["approved", "running"])
def test_an_approved_or_running_request_can_only_be_cancelled(client, chat, admin_user, stored_rows, status):
    request = interaction_chat.command_request(chat, admin_user, status=status)

    approve = client.post(f"/api/v1/chat-commands/{request['request_id']}/decision", json={"decision": "approve"})
    reject = client.post(f"/api/v1/chat-commands/{request['request_id']}/decision", json={"decision": "reject"})
    cancel = client.post(f"/api/v1/chat-commands/{request['request_id']}/decision", json={"decision": "cancel"})

    for refused in (approve, reject):
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["code"] == "chat_command_already_decided"
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["request"]["status"] == "cancelled"
    assert cancel.json()["request"]["error_code"] == "chat_command_cancelled_by_user"
    assert stored_rows()[request["request_id"]]["status"] == "cancelled"


@pytest.mark.parametrize("status", TERMINAL)
def test_a_decided_request_cannot_be_decided_again(client, chat, admin_user, status):
    request = interaction_chat.command_request(chat, admin_user, status=status)

    approve = client.post(f"/api/v1/chat-commands/{request['request_id']}/decision", json={"decision": "approve"})
    reject = client.post(f"/api/v1/chat-commands/{request['request_id']}/decision", json={"decision": "reject"})
    cancel = client.post(f"/api/v1/chat-commands/{request['request_id']}/decision", json={"decision": "cancel"})

    for refused in (approve, reject):
        assert refused.status_code == 409, (status, refused.text)
        assert refused.json()["error"]["code"] == "chat_command_already_decided", status
    if status == "cancelled":
        assert cancel.status_code == 200 and cancel.json()["request"]["status"] == "cancelled", cancel.text
    else:
        assert cancel.status_code == 409, (status, cancel.text)
        assert cancel.json()["error"]["code"] == "chat_command_already_finished", status


@pytest.mark.parametrize("body", BAD_DECISIONS)
def test_decision_that_is_not_one_of_the_three_is_a_422(client, chat, admin_user, body):
    request = interaction_chat.command_request(chat, admin_user)

    response = client.post(f"/api/v1/chat-commands/{request['request_id']}/decision", json=body)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "chat_command_invalid_decision"


def test_decision_that_names_another_document_or_no_request_is_a_404(client, chat, admin_user):
    request = interaction_chat.command_request(chat, admin_user)

    with_doc = client.post(f"/api/v1/chat-commands/{request['request_id']}/decision",
                           json={"decision": "reject", "doc_id": "x"})
    unknown = client.post("/api/v1/chat-commands/ccr_nosuchrequest/decision", json={"decision": "reject"})

    assert with_doc.status_code == 404, with_doc.text
    assert unknown.status_code == 404, unknown.text


def test_only_the_user_who_started_the_run_or_an_admin_may_decide(member_client, outsider_client, anonymous_client, member,
                                                                  chat, admin_user, stored_rows):
    admins = interaction_chat.command_request(chat, admin_user)
    members = interaction_chat.command_request(chat, member)

    anonymous = anonymous_client.post(f"/api/v1/chat-commands/{admins['request_id']}/decision", json={"decision": "reject"})
    refused = member_client.post(f"/api/v1/chat-commands/{admins['request_id']}/decision", json={"decision": "reject"})
    outsider = outsider_client.post(f"/api/v1/chat-commands/{admins['request_id']}/decision", json={"decision": "reject"})
    own = member_client.post(f"/api/v1/chat-commands/{members['request_id']}/decision", json={"decision": "reject"})

    assert anonymous.status_code == 401, anonymous.text
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "chat_command_decision_forbidden"
    assert outsider.status_code == 403, outsider.text
    assert stored_rows()[admins["request_id"]]["status"] == "pending_approval"
    assert own.status_code == 200, own.text
    assert own.json()["request"]["decided_by"] == member["user_id"]
