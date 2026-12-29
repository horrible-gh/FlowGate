"""POST /api/v1/conversation/{doc_id}/turn: the reply of an edit-mode chat names its commit message (422 commit_message_required)."""
import pytest

from testkit.seed import commit_styles, workspace_conversation as chats


def post(worker, conversation, token, **extra):
    return worker.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                       json={"body": "done", "idempotency_key": token["token_id"], **extra})


def stored_turns(client, conversation):
    return client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns").json()["turns"]


@pytest.fixture
def edit_chat(api_client, conversation, admin_user):
    """``(client, token)`` of an AI worker whose chat token may change source."""
    token = chats.edit_chat_token(conversation, admin_user)
    return api_client(token=token["raw_token"]), token


@pytest.mark.parametrize("dry_run", [False, True], ids=["submit", "dry-run"])
def test_a_reply_without_a_commit_message_is_refused_while_the_worktree_holds_changes(
        client, conversation, edit_chat, edit_worktree, dry_run):
    worker, token = edit_chat
    edit_worktree.dirty()

    for extra in ({}, {"commit_message": ""}, {"commit_message": "   "}):
        refused = post(worker, conversation, token, dry_run=dry_run, **extra)

        assert refused.status_code == 422
        body = refused.json()
        assert body["ok"] is False and body["http_status"] == 422 and body["error_code"] == "commit_message_required"
        assert body["pending_count"] == 1 and body["pending_paths"] == ["a.py"]
        assert "Nothing was registered" in body["error_message"]
        assert "(English, one line, type(scope): summary)" in body["error_message"]
    assert stored_turns(client, conversation) == []

    accepted = post(worker, conversation, token, dry_run=dry_run, commit_message="fix(chat): change a")

    assert accepted.status_code == (200 if dry_run else 201)
    assert len(stored_turns(client, conversation)) == (0 if dry_run else 1)


def test_a_person_with_a_style_gets_it_in_the_refusal_and_any_wording_is_taken(
        client, conversation, admin_user, edit_chat, edit_worktree):
    worker, token = edit_chat
    commit_styles.write(admin_user)
    edit_worktree.dirty()

    refused = post(worker, conversation, token, commit_message=" \n ")
    accepted = post(worker, conversation, token, commit_message=commit_styles.MESSAGE)

    told = refused.json()["error_message"]
    assert refused.status_code == 422 and refused.json()["error_code"] == "commit_message_required"
    assert told.endswith(commit_styles.STYLE) and commit_styles.default_words(told) == []
    assert accepted.status_code == 201, accepted.text


@pytest.mark.parametrize("dry_run", [False, True], ids=["submit", "dry-run"])
@pytest.mark.parametrize("message", ["bell \x07", "subject\n\nbody\v"], ids=["inside", "at-a-line-end"])
def test_a_message_in_a_style_with_a_control_character_is_refused_not_repaired(
        client, conversation, admin_user, edit_chat, edit_worktree, message, dry_run):
    worker, token = edit_chat
    commit_styles.write(admin_user)
    edit_worktree.dirty()

    refused = post(worker, conversation, token, commit_message=message, dry_run=dry_run)

    body = refused.json()
    assert refused.status_code == 422 and body["error_code"] == "invalid_commit_message", refused.text
    assert "control character" in body["error_message"] and body["error_message"].endswith(commit_styles.STYLE)
    assert commit_styles.default_words(body["error_message"]) == [] and stored_turns(client, conversation) == []
    assert post(worker, conversation, token, commit_message=commit_styles.MESSAGE).status_code == 201


def test_a_chat_that_cannot_edit_is_not_refused_for_the_message_it_is_not_asked_for(
        conversation, admin_user, worker_client, chat_token):
    commit_styles.write(admin_user)

    assert post(worker_client, conversation, chat_token, commit_message="bell \x07").status_code == 201


def test_the_token_of_a_refused_reply_is_not_used_up(client, conversation, edit_chat, edit_worktree):
    worker, token = edit_chat
    edit_worktree.dirty()
    refused = post(worker, conversation, token)

    resent = post(worker, conversation, token, commit_message="fix(chat): change a")

    assert refused.status_code == 422
    assert resent.status_code == 201 and resent.json()["turn"]["seq"] == 1 and resent.json()["replayed"] is False
    assert [t["body"] for t in stored_turns(client, conversation)] == ["done"]


def test_a_reply_without_a_commit_message_goes_through_when_the_worktree_is_clean(client, conversation, edit_chat, edit_worktree):
    worker, token = edit_chat

    response = post(worker, conversation, token)

    assert response.status_code == 201 and response.json()["turn"]["seq"] == 1
    assert len(stored_turns(client, conversation)) == 1


def test_a_chat_that_cannot_edit_is_never_asked_for_a_commit_message(client, conversation, worker_client, chat_token, edit_worktree):
    edit_worktree.dirty()

    response = post(worker_client, conversation, chat_token)

    assert response.status_code == 201
    assert len(stored_turns(client, conversation)) == 1


def test_a_repeat_of_a_recorded_reply_is_replayed_not_refused(conversation, edit_chat, edit_worktree):
    worker, token = edit_chat
    first = post(worker, conversation, token, commit_message="fix(chat): change a")
    edit_worktree.dirty()

    again = post(worker, conversation, token)

    assert first.status_code == 201
    assert again.status_code == 200 and again.json()["replayed"] is True and again.json()["turn"]["seq"] == 1
