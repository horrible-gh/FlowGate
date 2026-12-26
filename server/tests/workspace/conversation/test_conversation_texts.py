"""Pasted texts of a message: upload, send, read back and delete (/flows/{flow_id}/message-texts, .../conversation/turn)."""
from datetime import datetime, timedelta

import pytest

from flowgate.infra.db.connection import now_iso
from flowgate.workspace.conversation.media import text as message_texts
from testkit.seed import workspace_conversation as chats

LINES = "\n".join(f"line {n}" for n in range(1, 22))


def upload(client, flow, data, name="paste.txt"):
    return client.post(f"/api/v1/flows/{flow['group_id']}/message-texts",
                       files={"file": (name, data, "text/plain; charset=utf-8")})


def address(flow, text):
    return f"/api/v1/flows/{flow['group_id']}/message-texts/{text['text_id']}"


def send(client, conversation, body="", key=None, **fields):
    return client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                       json={"body": body, "idempotency_key": key or chats.next_key(), **fields})


def turns(client, conversation):
    return client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns", params={"after_seq": 0}).json()["turns"]


# ── the file ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("pasted, chars, lines, head", [
    (LINES, len(LINES), 21, "line 1"),
    (LINES + "\n", len(LINES) + 1, 21, "line 1"),
    ("a" * 1001, 1001, 1, "a" * 80),
    ("\n \r\n  first\tword\r\nlast", 22, 4, "first word"),
    ("\ufeff\ud55c\uae00 \U00020bb7", 5, 1, "\ufeff\ud55c\uae00 \U00020bb7"),
], ids=["21-lines", "last-break", "one-long-line", "blank-first-lines", "bom-and-korean"])
def test_the_stored_file_is_the_pasted_text_byte_for_byte(client, flow, pasted, chars, lines, head):
    response = upload(client, flow, pasted.encode("utf-8"))

    text = response.json()["text"]
    assert response.status_code == 200
    assert (text["chars"], text["lines"], text["head"]) == (chars, lines, head)
    assert text["size"] == len(pasted.encode("utf-8"))
    assert client.get(address(flow, text) + "/content").content == pasted.encode("utf-8")


@pytest.mark.parametrize("data, status, code", [
    (b"", 422, "message_text_empty"),
    (b"\xff\xfe\x00", 422, "message_text_not_utf8"),
    (b"x" * (message_texts.MAX_TEXT_BYTES + 1), 413, "message_text_too_large"),
], ids=["empty", "not-utf8", "too-large"])
def test_a_text_that_cannot_be_kept_whole_is_refused(client, flow, data, status, code):
    response = upload(client, flow, data)

    assert response.status_code == status and code in response.text


def test_a_text_of_exactly_the_limit_is_kept(client, flow):
    data = b"x" * message_texts.MAX_TEXT_BYTES

    response = client.post(f"/api/v1/flows/{flow['group_id']}/message-texts", files={"file": ("paste.txt", data, "text/plain")})

    assert response.status_code == 200 and response.json()["text"]["size"] == 5 * 1024 * 1024


def test_an_unsent_text_belongs_to_its_uploader(client, api_client, flow, conversation, admin_user, member, outsider):
    text = chats.upload_text(conversation, admin_user, LINES)

    assert api_client(member).get(address(flow, text) + "/content").status_code == 403
    assert api_client(member).delete(address(flow, text)).status_code == 403
    assert api_client(outsider).get(address(flow, text) + "/content").status_code in (403, 404)
    removed = client.delete(f"/api/v1/flows/{flow['group_id']}/message-texts/{text['text_id']}")
    after = client.get(f"/api/v1/flows/{flow['group_id']}/message-texts/{text['text_id']}/content")
    assert removed.status_code == 200 and after.status_code == 404


def test_the_sweep_removes_unsent_texts_after_a_day_and_keeps_the_sent(client, flow, conversation, admin_user):
    stale = chats.upload_text(conversation, admin_user, LINES)
    sent = chats.add_text_turn(conversation, admin_user, LINES)
    assert message_texts.sweep_expired() == 0

    assert message_texts.sweep_expired(datetime.fromisoformat(now_iso()) + timedelta(hours=25)) == 1

    assert client.get(address(flow, stale) + "/content").status_code == 404
    assert client.get(address(flow, sent) + "/content").status_code == 200


# ── the message ─────────────────────────────────────────────────────────────

def test_a_message_of_texts_alone_shows_their_facts_and_never_the_text(client, flow, conversation, admin_user):
    long = "marker-front " + "\uac00" * 70_000 + " marker-end"
    first, second = (chats.upload_text(conversation, admin_user, text) for text in (long, LINES))

    response = send(client, conversation, texts=[first["text_id"], second["text_id"]])

    assert response.status_code == 201
    [turn] = turns(client, conversation)
    assert turn["body"] == "" and [t["text_id"] for t in turn["texts"]] == [first["text_id"], second["text_id"]]
    assert [t["name"][-5:] for t in turn["texts"]] == ["1.txt", "2.txt"]
    assert turn["texts"][0]["size"] > 65_536 and turn["texts"][0]["lines"] == 1
    assert "marker-end" not in response.text and set(turn["texts"][0]) == {
        "text_id", "name", "size", "chars", "lines", "head", "url"}


def test_texts_and_images_go_together(client, conversation, admin_user):
    text, image = chats.upload_text(conversation, admin_user, LINES), chats.upload_image(conversation, admin_user)

    assert send(client, conversation, "look", texts=[text["text_id"]], images=[image["image_id"]]).status_code == 201

    [turn] = turns(client, conversation)
    assert (turn["body"], len(turn["texts"]), len(turn["images"])) == ("look", 1, 1)


def test_an_empty_message_without_texts_is_refused(client, conversation):
    assert send(client, conversation, texts=[]).status_code == 422


def test_a_repeated_send_is_the_same_message_only_with_the_same_texts(client, conversation, admin_user):
    first, second = (chats.upload_text(conversation, admin_user, LINES) for _ in range(2))
    ids = [first["text_id"], second["text_id"]]

    assert send(client, conversation, key="same-key-1", texts=ids).status_code == 201
    assert send(client, conversation, key="same-key-1", texts=ids).status_code == 200
    assert send(client, conversation, key="same-key-1", texts=ids[::-1]).status_code == 409
    assert send(client, conversation, "now with a body", key="same-key-1").status_code == 409


def test_a_text_that_is_sent_or_of_someone_else_cannot_be_sent(client, api_client, conversation, admin_user, member):
    sent = chats.add_text_turn(conversation, admin_user, LINES)
    unsent = chats.upload_text(conversation, admin_user, LINES)

    assert send(client, conversation, texts=[sent["text_id"]]).status_code == 422
    assert send(api_client(member), conversation, texts=[unsent["text_id"]]).status_code == 422
    assert send(client, conversation, texts=["txt_" + "0" * 32]).status_code == 422
    assert len(turns(client, conversation)) == 1


def test_a_message_with_a_text_may_lose_its_body_and_a_deleted_one_loses_its_texts(client, conversation, admin_user):
    text = chats.add_text_turn(conversation, admin_user, LINES, body="see this")
    edit = f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1"

    assert client.patch(edit, json={"body": "", "expected_version": 1}).status_code == 200
    assert turns(client, conversation)[0]["texts"][0]["text_id"] == text["text_id"]
    assert client.patch(edit, json={"delete": True, "expected_version": 2}).status_code == 200

    assert turns(client, conversation)[0]["texts"] == []
    assert message_texts.for_turn(conversation["doc_id"], 1) == []
