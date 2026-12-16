"""GET /api/v1/documents/{doc_id}/conversation/turns: a signed-in person reads a page of turns."""
import pytest

from testkit.seed import workspace_conversation as chats


def seed_turns(conversation, user, count):
    for number in range(1, count + 1):
        chats.add_user_turn(conversation, user, f"turn {number}")


# ── GET turns ───────────────────────────────────────────────────────────────

def test_empty_conversation_returns_an_empty_page(client, conversation):
    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["turns"] == [] and body["head_seq"] == 0
    assert body["has_more"] is False and body["limit"] == 50 and body["head"] is None and body["me"] is None


def test_turns_come_back_in_seq_order_with_their_speakers(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "question")
    chats.add_ai_turn(conversation, admin_user, "answer", display_name="Codex")
    chats.add_user_turn(conversation, admin_user, "thanks")

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")

    assert response.status_code == 200
    turns = response.json()["turns"]
    assert [(t["seq"], t["speaker"], t["body"]) for t in turns] == [
        (1, "user", "question"), (2, "ai", "answer"), (3, "user", "thanks")]
    assert turns[1]["display_name"] == "Codex" and turns[0]["images"] == [] and turns[0]["audio"] is None
    assert response.json()["head_seq"] == 3 and response.json()["has_more"] is False


def test_after_seq_returns_only_later_turns(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns", params={"after_seq": 1})

    assert response.status_code == 200
    assert [t["seq"] for t in response.json()["turns"]] == [2, 3] and response.json()["after_seq"] == 1


def test_limit_pages_forward_with_a_cursor(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 5)

    first = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns", params={"limit": 2})
    second = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns",
                        params={"limit": 2, "after_seq": first.json()["next_after_seq"]})
    last = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns",
                      params={"limit": 2, "after_seq": second.json()["next_after_seq"]})

    assert [t["seq"] for t in first.json()["turns"]] == [1, 2]
    assert first.json()["has_more"] is True and first.json()["truncated_by"] == "limit"
    assert [t["seq"] for t in second.json()["turns"]] == [3, 4] and second.json()["next_after_seq"] == 4
    assert [t["seq"] for t in last.json()["turns"]] == [5]
    assert last.json()["has_more"] is False and last.json()["next_after_seq"] is None


def test_limit_over_the_ceiling_is_trimmed_not_refused(client, conversation):
    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns", params={"limit": 500})

    assert response.status_code == 200
    assert response.json()["limit"] == 200


def test_before_seq_pages_backward_but_answers_in_ascending_order(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 5)

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns",
                          params={"before_seq": 4, "limit": 2})

    assert response.status_code == 200
    body = response.json()
    assert [t["seq"] for t in body["turns"]] == [2, 3]
    assert body["prev_before_seq"] == 2 and body["next_after_seq"] is None and body["after_seq"] is None


def test_include_head_adds_the_head_the_participants_and_the_readers_row(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "question")
    chats.add_ai_turn(conversation, admin_user, "answer", display_name="Codex")

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns",
                          params={"include_head": 1})

    assert response.status_code == 200
    body = response.json()
    assert body["head"]["type"] == "CH" and body["head"]["title"] == "Planning chat"
    assert body["head"]["total_turns"] == 2 and body["head"]["head_seq"] == 2
    assert body["head"]["intro"].startswith("---") and body["head"]["carried_over_from"] is None
    assert sorted(p["kind"] for p in body["participants"]) == ["ai", "user"]
    assert body["me"]["participant_key"] == f"user:{admin_user['user_id']}" and body["me"]["last_written_seq"] == 1


def test_flowgate_turn_stays_in_the_chat_but_is_not_a_participant(client, conversation, admin_user):
    from flowgate.workspace.conversation.repository import conversation_turns as turn_store
    from flowgate.workspace.conversation.turns import turn

    chats.add_user_turn(conversation, admin_user, "question")
    chats.add_ai_turn(conversation, admin_user, "answer", display_name="Codex")
    turn.append_turn(doc_id=conversation["doc_id"], actor={"kind": "system", "display_name": "FlowGate"},
                     body_raw="committed", idempotency_key=chats.next_key("chat-commit"))

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns",
                          params={"include_head": 1})

    assert response.status_code == 200
    body = response.json()
    assert [t["body"] for t in body["turns"]] == ["question", "answer", "committed"]
    assert "system:flowgate" not in [p["participant_key"] for p in body["participants"]]
    assert sorted(p["kind"] for p in body["participants"]) == ["ai", "user"]
    assert turn_store.get_participant(conversation["doc_id"], "system:flowgate") is not None


@pytest.mark.parametrize("params", [
    {"after_seq": -1}, {"before_seq": 0}, {"after_seq": 1, "before_seq": 3}, {"limit": 0}, {"limit": -4},
])
def test_invalid_cursor_or_limit_is_refused(client, conversation, params):
    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns", params=params)

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)


def test_reading_a_page_does_not_move_the_readers_cursor(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")
    again = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns", params={"include_head": 1})

    assert [t["seq"] for t in again.json()["turns"]] == [1, 2, 3]
    assert again.json()["me"]["last_read_seq"] == 0


def test_page_without_a_cursor_resumes_after_the_recorded_read_boundary(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)
    client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read", json={"last_read_seq": 2})

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")

    assert response.json()["after_seq"] == 2
    assert [t["seq"] for t in response.json()["turns"]] == [3]


def test_deleted_turn_is_listed_with_an_empty_body(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 2)
    deleted = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/2",
                           json={"delete": True, "expected_version": 1})
    assert deleted.status_code == 200

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")

    second = response.json()["turns"][1]
    assert second["seq"] == 2 and second["body"] == "" and second["deleted_at"] is not None


def test_legacy_markdown_is_migrated_on_the_first_read(client, conversation):
    chats.write_legacy_markdown(conversation, [
        {"speaker": "user", "ts": "2026-01-01T09:00:00+09:00", "body": "old question"},
        {"speaker": "ai", "ts": "2026-01-01T09:01:00+09:00", "body": "old answer", "provider": "Claude"},
    ])

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")

    turns = response.json()["turns"]
    assert [(t["seq"], t["speaker"], t["body"], t["display_name"]) for t in turns] == [
        (1, "user", "old question", None), (2, "ai", "old answer", "Claude")]
    assert turns[0]["created_at"] == "2026-01-01T09:00:00+09:00"


def test_conversation_whose_migration_failed_reads_as_empty(client, conversation):
    chats.write_legacy_markdown(conversation, [
        {"speaker": "user", "ts": "2026-01-01T09:00:00+09:00", "body": "old question"}])
    chats.mark_migration_failed(conversation)

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")

    assert response.status_code == 200
    assert response.json()["turns"] == [] and response.json()["head_seq"] == 0


def test_viewer_may_read_turns(api_client, conversation, viewer, admin_user):
    chats.add_user_turn(conversation, admin_user, "hello")

    response = api_client(viewer).get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")

    assert response.status_code == 200
    assert [t["body"] for t in response.json()["turns"]] == ["hello"]


def test_person_without_a_role_on_the_project_may_not_read_turns(api_client, conversation, outsider):
    response = api_client(outsider).get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")

    assert response.status_code == 403


def test_reading_turns_without_credentials_is_refused(api_client, conversation):
    response = api_client().get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")

    assert response.status_code == 401


def test_worker_token_is_pointed_to_the_worker_turns_route(api_client, conversation, chat_token):
    response = api_client(token=chat_token["raw_token"]).get(
        f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")

    assert response.status_code == 401
    assert f"/conversation/{conversation['doc_id']}/turns" in response.json()["detail"]


def test_turns_of_a_document_that_is_not_a_conversation_are_refused(client, plain_document):
    response = client.get(f"/api/v1/documents/{plain_document['doc_id']}/conversation/turns")

    assert response.status_code == 400
    assert response.json()["detail"] == "Not a conversation document."


def test_turns_of_an_unknown_document_are_not_found(client, flow):
    response = client.get(f"/api/v1/documents/{flow['group_id']}.0099-CH/conversation/turns")

    assert response.status_code == 404
