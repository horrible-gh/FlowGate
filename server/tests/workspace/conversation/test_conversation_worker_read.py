"""GET /api/v1/conversation/{doc_id}/turns and .../images/{image_id}/content: an AI worker reads with its chat token."""
import pytest

from testkit import seed
from testkit.seed import workspace_conversation as chats


def seed_turns(conversation, user, count):
    for number in range(1, count + 1):
        chats.add_user_turn(conversation, user, f"turn {number}")


# ── turns ───────────────────────────────────────────────────────────────────

def test_worker_reads_the_turns_without_the_screens_bookkeeping(worker_client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "question")
    chats.add_ai_turn(conversation, admin_user, "answer", display_name="Codex")

    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    assert response.status_code == 200
    body = response.json()
    assert [(t["seq"], t["speaker"], t["body"]) for t in body["turns"]] == [(1, "user", "question"), (2, "ai", "answer")]
    assert body["head_seq"] == 2 and body["has_more"] is False
    assert not {"participants", "me", "limit"} & set(body)
    assert not {"participant_key", "locale", "message_version", "based_on_seq"} & set(body["turns"][0])
    assert body["turns"][1]["display_name"] == "Codex" and body["turns"][0]["created_at"]


def test_empty_conversation_still_answers_an_empty_turn_list(worker_client, conversation):
    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    assert response.status_code == 200
    assert response.json()["turns"] == [] and response.json()["head_seq"] == 0


def test_include_head_adds_the_head_without_what_the_page_already_says(worker_client, conversation, admin_user):
    seed_turns(conversation, admin_user, 2)

    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns", params={"include_head": 1})

    head = response.json()["head"]
    assert response.status_code == 200
    assert head["total_turns"] == 2 and head["type"] == "CH" and head["intro"].startswith("---")
    assert "doc_id" not in head and "head_seq" not in head


def test_each_read_continues_where_the_last_one_ended(worker_client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    first = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns", params={"limit": 2})
    second = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    assert [t["seq"] for t in first.json()["turns"]] == [1, 2] and first.json()["has_more"] is True
    assert first.json()["next_after_seq"] == 2
    assert [t["seq"] for t in second.json()["turns"]] == [3] and second.json()["after_seq"] == 2


def test_reading_backward_does_not_move_the_workers_cursor(worker_client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    backward = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns", params={"before_seq": 3})
    forward = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    assert [t["seq"] for t in backward.json()["turns"]] == [1, 2]
    assert [t["seq"] for t in forward.json()["turns"]] == [1, 2, 3]


def test_through_seq_cuts_the_page_at_that_turn(worker_client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns", params={"through_seq": 2})

    assert [t["seq"] for t in response.json()["turns"]] == [1, 2]


def test_reading_does_not_use_up_the_token(worker_client, conversation, chat_token, admin_user):
    seed_turns(conversation, admin_user, 1)
    worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    reply = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                               json={"body": "done", "idempotency_key": chat_token["token_id"]})

    assert reply.status_code == 201


def test_turns_a_person_deleted_are_hidden_from_the_worker(worker_client, client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)
    client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/2",
                 json={"delete": True, "expected_version": 1})

    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    assert [t["seq"] for t in response.json()["turns"]] == [1, 3]


def test_legacy_markdown_is_migrated_on_the_workers_first_read(worker_client, conversation):
    chats.write_legacy_markdown(conversation, [
        {"speaker": "user", "ts": "2026-01-01T09:00:00+09:00", "body": "old question"},
        {"speaker": "ai", "ts": "2026-01-01T09:01:00+09:00", "body": "old answer", "provider": "Claude"},
    ])

    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    assert [(t["seq"], t["speaker"], t["body"]) for t in response.json()["turns"]] == [
        (1, "user", "old question"), (2, "ai", "old answer")]


@pytest.mark.parametrize("params", [
    {"after_seq": -1}, {"before_seq": 0}, {"after_seq": 1, "before_seq": 3}, {"limit": 0}, {"through_seq": -1},
])
def test_invalid_cursor_or_limit_is_refused(worker_client, conversation, params):
    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns", params=params)

    assert response.status_code == 422
    assert response.json()["ok"] is False and response.json()["error_message"]


def test_token_of_another_conversation_may_not_read(worker_client, flow, admin_user):
    other = seed.conversations.create_conversation(flow, admin_user, title="Other chat")

    response = worker_client.get(f"/api/v1/conversation/{other['doc_id']}/turns")

    assert response.status_code == 403
    assert response.json()["error_message"] == "Context binding mismatch. Use the correct token."


def test_reading_without_a_token_is_refused(api_client, conversation):
    response = api_client().get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    assert response.status_code == 401


def test_signed_in_session_is_not_a_worker_token(client, conversation):
    response = client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    assert response.status_code == 401


def test_unknown_conversation_is_not_found(worker_client, flow):
    response = worker_client.get(f"/api/v1/conversation/{flow['group_id']}.0099-CH/turns")

    assert response.status_code == 404


# ── images ──────────────────────────────────────────────────────────────────

def test_turn_images_carry_the_workers_download_url(worker_client, conversation, admin_user):
    image, _ = chats.add_image_turn(conversation, admin_user)

    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    listed = response.json()["turns"][0]["images"]
    assert [i["image_id"] for i in listed] == [image["image_id"]]
    assert listed[0]["url"].endswith(f"/api/v1/conversation/{conversation['doc_id']}/images/{image['image_id']}/content")


def test_worker_downloads_a_linked_image(worker_client, conversation, admin_user):
    image, _ = chats.add_image_turn(conversation, admin_user, data=chats.png_bytes(3, 2))

    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/images/{image['image_id']}/content")

    assert response.status_code == 200
    assert response.content == chats.png_bytes(3, 2) and response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"


def test_image_that_is_not_linked_to_a_turn_is_not_served(worker_client, conversation, admin_user):
    image = chats.upload_image(conversation, admin_user)

    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/images/{image['image_id']}/content")

    assert response.status_code == 404
    assert response.json()["error_message"] == "Message image not found"


def test_image_of_another_conversation_is_not_served(worker_client, flow, conversation, admin_user):
    other = seed.conversations.create_conversation(flow, admin_user, title="Other chat")
    image, _ = chats.add_image_turn(other, admin_user)

    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/images/{image['image_id']}/content")

    assert response.status_code == 404


def test_unknown_image_is_not_found(worker_client, conversation):
    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/images/img_{'0' * 32}/content")

    assert response.status_code == 404


def test_token_of_another_conversation_may_not_download_an_image(worker_client, flow, admin_user):
    other = seed.conversations.create_conversation(flow, admin_user, title="Other chat")
    image, _ = chats.add_image_turn(other, admin_user)

    response = worker_client.get(f"/api/v1/conversation/{other['doc_id']}/images/{image['image_id']}/content")

    assert response.status_code == 403


def test_downloading_an_image_without_a_token_is_refused(api_client, conversation, admin_user):
    image, _ = chats.add_image_turn(conversation, admin_user)

    response = api_client().get(f"/api/v1/conversation/{conversation['doc_id']}/images/{image['image_id']}/content")

    assert response.status_code == 401


def test_signed_in_session_may_not_use_the_worker_image_route(client, conversation, admin_user):
    image, _ = chats.add_image_turn(conversation, admin_user)

    response = client.get(f"/api/v1/conversation/{conversation['doc_id']}/images/{image['image_id']}/content")

    assert response.status_code == 401
