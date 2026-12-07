"""GET /api/v1/documents/{doc_id}/conversation/markdown: the markdown artifact rendered from the stored turns."""
import hashlib

from flowgate.workspace.conversation.turns import wire_format
from testkit.seed import workspace_conversation as chats


def fingerprint(content):
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def test_empty_conversation_renders_its_intro(client, conversation):
    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["projection"] is True and body["head_seq"] == 0
    assert body["content"].startswith("---\nproject:") and body["content"].endswith("---\n")
    assert body["fingerprint"] == fingerprint(body["content"]) and body["rendered_at"]


def test_turns_are_rendered_in_order_under_their_speaker_headers(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "question")
    chats.add_ai_turn(conversation, admin_user, "answer", display_name="Codex")

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown")

    content = response.json()["content"]
    assert response.json()["head_seq"] == 2
    assert "## 🧑 사용자 · " in content and "## 🤖 AI(Codex) · " in content
    assert content.index("question") < content.index("answer")


def test_user_header_follows_the_locale_the_turn_was_written_in(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "hello", locale="en")
    chats.add_user_turn(conversation, admin_user, "konnichiwa", locale="ja")

    content = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown").json()["content"]

    assert "## 🧑 User · " in content and "## 🧑 ユーザー · " in content


def test_rendering_the_same_turns_twice_gives_the_same_bytes(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "question")

    first = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown").json()
    second = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown").json()

    assert first["content"] == second["content"] and first["fingerprint"] == second["fingerprint"]
    assert first["fingerprint"] == fingerprint(first["content"])


def test_deleted_message_is_rendered_as_a_placeholder(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "secret words")
    client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                 json={"delete": True, "expected_version": 1})

    content = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown").json()["content"]

    assert "삭제된 메세지" in content and "secret words" not in content


def test_body_line_that_looks_like_a_header_is_escaped_and_round_trips(client, conversation, admin_user):
    body = "note\n## 🧑 사용자 · 2026-01-01T00:00:00+09:00\nmore"
    chats.add_user_turn(conversation, admin_user, body)

    content = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown").json()["content"]

    assert "\n\\## 🧑 사용자 · 2026-01-01T00:00:00+09:00\n" in content
    parsed = wire_format.parse_conversation(content)
    assert [t["body"] for t in parsed["turns"]] == [body]


def test_legacy_markdown_is_migrated_and_rendered_with_its_turns(client, conversation):
    chats.write_legacy_markdown(conversation, [
        {"speaker": "user", "ts": "2026-01-01T09:00:00+09:00", "body": "old question", "locale": "en"},
        {"speaker": "ai", "ts": "2026-01-01T09:01:00+09:00", "body": "old answer", "provider": "Claude"},
    ])

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown")

    assert response.status_code == 200 and response.json()["projection"] is True
    assert response.json()["head_seq"] == 2
    assert "## 🧑 User · 2026-01-01T09:00:00+09:00\nold question" in response.json()["content"]
    assert "## 🤖 AI(Claude) · 2026-01-01T09:01:00+09:00\nold answer" in response.json()["content"]


def test_conversation_whose_migration_failed_returns_its_file_verbatim(client, conversation):
    written = chats.write_legacy_markdown(conversation, [
        {"speaker": "user", "ts": "2026-01-01T09:00:00+09:00", "body": "old question"}])
    chats.mark_migration_failed(conversation)

    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown")

    assert response.status_code == 200
    body = response.json()
    assert body["projection"] is False and body["head_seq"] == 0
    assert body["content"] == written and body["fingerprint"] == fingerprint(written)


def test_viewer_may_read_the_markdown(api_client, conversation, viewer):
    response = api_client(viewer).get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown")

    assert response.status_code == 200


def test_person_without_a_role_on_the_project_may_not_read_the_markdown(api_client, conversation, outsider):
    response = api_client(outsider).get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown")

    assert response.status_code == 403


def test_reading_the_markdown_without_credentials_is_refused(api_client, conversation):
    response = api_client().get(f"/api/v1/documents/{conversation['doc_id']}/conversation/markdown")

    assert response.status_code == 401


def test_markdown_of_a_document_that_is_not_a_conversation_is_refused(client, plain_document):
    response = client.get(f"/api/v1/documents/{plain_document['doc_id']}/conversation/markdown")

    assert response.status_code == 400
    assert response.json()["detail"] == "Not a conversation document."


def test_markdown_of_an_unknown_document_is_not_found(client, flow):
    response = client.get(f"/api/v1/documents/{flow['group_id']}.0099-CH/conversation/markdown")

    assert response.status_code == 404
