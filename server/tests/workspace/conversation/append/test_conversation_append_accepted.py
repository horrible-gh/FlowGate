"""POST /api/v1/documents/{doc_id}/conversation/turn: a signed-in person appends one turn (accepted turns and retries)."""
import base64

from testkit.seed import workspace_conversation as chats


def payload(body="hello", key="turn-key-0001", **extra):
    return {"body": body, "idempotency_key": key, **extra}


# ── accepted turns ──────────────────────────────────────────────────────────

def test_appending_a_turn_returns_it_with_the_senders_participant_row(client, conversation, admin_user):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True and body["replayed"] is False and body["head_seq"] == 1
    assert body["turn"]["seq"] == 1 and body["turn"]["speaker"] == "user" and body["turn"]["body"] == "hello"
    assert body["turn"]["participant_key"] == f"user:{admin_user['user_id']}"
    assert body["me"]["last_written_seq"] == 1 and body["me"]["kind"] == "user"


def test_the_next_turn_takes_the_next_seq(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "first")

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload("second"))

    assert response.status_code == 201
    assert response.json()["turn"]["seq"] == 2 and response.json()["head_seq"] == 2


def test_body_is_normalized_before_it_is_stored(client, conversation):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                           json=payload("  hello  \r\nworld \t\r\n\r\n"))

    assert response.status_code == 201
    assert response.json()["turn"]["body"] == "hello\nworld"


def test_locale_header_is_recorded_on_the_turn(client, conversation):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload(),
                           headers={"X-Locale": "en-US"})

    assert response.status_code == 201
    assert response.json()["turn"]["locale"] == "en"


def test_unknown_locale_header_falls_back_to_korean(client, conversation):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload(),
                           headers={"X-Locale": "fr"})

    assert response.status_code == 201
    assert response.json()["turn"]["locale"] == "ko"


def test_trace_header_does_not_change_the_answer(client, conversation):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload(),
                           headers={"X-Conversation-Trace": "ct-abc-123"})

    assert response.status_code == 201
    assert response.json()["turn"]["seq"] == 1


def test_a_turn_based_on_an_old_seq_is_marked_stale_by_the_others_turns(api_client, conversation, admin_user, member):
    chats.add_user_turn(conversation, admin_user, "question")
    chats.add_ai_turn(conversation, admin_user, "answer", display_name="Codex")

    response = api_client(member).post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                                       json=payload("late", based_on_seq=0))

    assert response.status_code == 201
    assert response.json()["turn"]["seq"] == 3 and response.json()["turn"]["stale_since_seq"] == 1


def test_attachment_link_to_a_file_of_the_flow_is_accepted(client, conversation, plain_document):
    upload = client.post(f"/api/v1/documents/{plain_document['doc_id']}/attachments",
                         files=[("file", ("notes.txt", b"hello world\n", "text/plain"))])
    assert upload.status_code == 201, upload.json()
    key = base64.urlsafe_b64encode(f"{plain_document['doc_id']}\nnotes.txt".encode()).decode().rstrip("=")

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                           json=payload(f"see [notes](fg-attachment:{key})"))

    assert response.status_code == 201
    assert [(link["key"], link["status"]) for link in response.json()["turn"]["attachment_links"]] == [(key, "available")]


def test_images_without_text_are_one_turn_and_a_retry_replays_it(client, conversation, admin_user):
    image = chats.upload_image(conversation, admin_user)
    url = f"/api/v1/documents/{conversation['doc_id']}/conversation/turn"

    first = client.post(url, json=payload(" \n", images=[image["image_id"]]))
    again = client.post(url, json=payload("", images=[image["image_id"]]))

    assert first.status_code == 201 and again.status_code == 200
    turn = first.json()["turn"]
    assert turn["body"] == "" and [i["image_id"] for i in turn["images"]] == [image["image_id"]]
    assert again.json()["replayed"] is True and again.json()["head_seq"] == 1


def test_first_append_migrates_the_legacy_markdown_turns(client, conversation):
    chats.write_legacy_markdown(conversation, [
        {"speaker": "user", "ts": "2026-01-01T09:00:00+09:00", "body": "old question"},
        {"speaker": "ai", "ts": "2026-01-01T09:01:00+09:00", "body": "old answer", "provider": "Claude"},
    ])

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload("new"))

    assert response.status_code == 201
    assert response.json()["turn"]["seq"] == 3
    turns = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns").json()["turns"]
    assert [t["body"] for t in turns] == ["old question", "old answer", "new"]


# ── retries ─────────────────────────────────────────────────────────────────

def test_same_key_and_body_replays_the_recorded_turn(client, conversation):
    first = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    again = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["replayed"] is True
    assert again.json()["turn"]["seq"] == first.json()["turn"]["seq"] and again.json()["head_seq"] == 1


def test_same_key_with_another_body_is_a_conflict(client, conversation):
    client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload("one"))

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload("two"))

    assert response.status_code == 409
    assert "different body" in response.json()["detail"]


def test_same_key_from_another_person_is_a_conflict(api_client, client, conversation, member):
    client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    response = api_client(member).post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                                       json=payload())

    assert response.status_code == 409
    assert "another participant" in response.json()["detail"]
