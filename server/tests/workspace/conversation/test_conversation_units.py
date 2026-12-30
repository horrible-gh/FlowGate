"""Public functions of the conversation package: wire format, attachment links, image headers and delivery, sweeps."""
import shlex
import struct
from datetime import datetime, timedelta

import pytest

from flowgate.infra.db.connection import now_iso
from flowgate.workspace.conversation.media import audio, image, image_delivery
from flowgate.workspace.conversation.turns import attachment_links, wire_format
from flowgate.workspace.document.attachments import flow as flow_attachments
from testkit.seed import workspace_conversation as chats

TS = "2026-06-13T14:02:11+09:00"


# ── wire format ─────────────────────────────────────────────────────────────

def test_serialize_then_parse_gives_back_the_intro_and_every_turn():
    turns = [{"speaker": "user", "ts": TS, "body": "line one\nline two", "locale": "en"},
             {"speaker": "ai", "ts": TS, "body": "answer", "provider": "claude-opus-4-8"}]

    text = wire_format.serialize_conversation(turns, intro="---\ntitle: Chat\n---")
    parsed = wire_format.parse_conversation(text)

    assert parsed == {"intro": "---\ntitle: Chat\n---", "turns": turns}
    assert wire_format.serialize_conversation(parsed["turns"], intro=parsed["intro"]) == text


def test_turns_are_separated_by_one_blank_line_and_the_text_ends_with_a_newline():
    text = wire_format.serialize_conversation([{"speaker": "user", "ts": TS, "body": "a"},
                                               {"speaker": "ai", "ts": TS, "body": "b"}])

    assert text == f"## 🧑 사용자 · {TS}\na\n\n## 🤖 AI · {TS}\nb\n"
    assert wire_format.serialize_conversation([]) == ""


def test_body_line_that_looks_like_a_header_is_escaped_and_comes_back_unchanged():
    body = f"before\n## 🤖 AI · {TS}\n\\## User · {TS}\nafter"

    text = wire_format.serialize_conversation([{"speaker": "user", "ts": TS, "body": body}])
    parsed = wire_format.parse_conversation(text)

    assert f"\n\\## 🤖 AI · {TS}\n" in text
    assert [turn["body"] for turn in parsed["turns"]] == [body]


def test_text_without_a_turn_header_is_all_intro():
    parsed = wire_format.parse_conversation("just notes\n\nno turns yet\n")

    assert parsed == {"intro": "just notes\n\nno turns yet", "turns": []}


def test_hand_typed_headers_without_emoji_or_with_extra_spaces_are_turns():
    parsed = wire_format.parse_conversation(f"##  AI · {TS}\nreply\n\n## User · {TS}\nask\n")

    assert [(t["speaker"], t["body"], t.get("locale")) for t in parsed["turns"]] == [
        ("ai", "reply", None), ("user", "ask", "en")]


@pytest.mark.parametrize("label,key", [
    ("🧑 사용자", "user"), ("User", "user"), ("🧑 ユーザー", "user"), ("🤖 AI", "ai"), ("AI", "ai"),
    ("🤖 AI(claude-opus-4-8)", "ai"), ("Reviewer", "Reviewer"),
])
def test_speaker_labels_map_to_their_logical_key(label, key):
    assert wire_format.speaker_key(label) == key


def test_provider_and_locale_are_read_from_the_label():
    assert wire_format.speaker_provider("🤖 AI(codex)") == "codex"
    assert wire_format.speaker_provider("🤖 AI") is None and wire_format.speaker_provider("Reviewer(x)") is None
    assert wire_format.user_locale_of("🧑 User") == "en" and wire_format.user_locale_of("🤖 AI") is None


def test_header_uses_the_locale_of_the_author_and_drops_a_provider_that_breaks_the_header():
    assert wire_format.turn_header("user", TS, locale="ja") == f"## 🧑 ユーザー · {TS}"
    assert wire_format.turn_header("user", TS, locale="fr") == f"## 🧑 사용자 · {TS}"
    assert wire_format.turn_header("ai", TS, provider="codex") == f"## 🤖 AI(codex) · {TS}"
    assert wire_format.turn_header("ai", TS, provider="bad)name") == f"## 🤖 AI · {TS}"


def test_appending_to_existing_text_keeps_one_blank_line_between_turns():
    existing = wire_format.append_turn("", "user", TS, "first")
    both = wire_format.append_turn(existing + "\n\n", "ai", TS, "second")

    assert existing == f"## 🧑 사용자 · {TS}\nfirst\n"
    assert both == f"## 🧑 사용자 · {TS}\nfirst\n\n## 🤖 AI · {TS}\nsecond\n"


# ── attachment links ────────────────────────────────────────────────────────

@pytest.mark.parametrize("body,expected", [
    ("[report](fg-attachment:a) [again](fg-attachment:a) [b](fg-attachment:b)", ["a", "b"]),
    ("`[x](fg-attachment:a)` [ok](fg-attachment:b)", ["b"]),
    ("``[x](fg-attachment:a) ` literal``", []),
    ("```md\n[x](fg-attachment:a)\n```\n[ok](fg-attachment:b)", ["b"]),
    ("~~~\n[x](fg-attachment:a)\n~~~", []),
    ("```\n[x](fg-attachment:a)", []),
    ("[`name`](fg-attachment:a)", ["a"]),
    (r"\[x](fg-attachment:a) ![image](fg-attachment:b) fg-attachment:c", []),
    ('[x](<fg-attachment:a> "title")', ["a"]),
    ("[report [draft]](fg-attachment:a)", ["a"]),
    ("no links here", []),
    ("", []),
])
def test_only_inline_links_outside_code_count_as_attachment_links(body, expected):
    assert attachment_links.link_keys(body) == expected


def test_key_that_names_nothing_in_the_flow_is_reported_as_deleted_without_a_name(conversation):
    foreign = flow_attachments.key({"doc_id": "other.group.0001-R", "filename": "report.txt"})

    statuses = attachment_links.statuses(conversation["doc_id"], f"[secret](fg-attachment:{foreign})")

    assert statuses == [{"key": foreign, "status": "deleted", "name": None, "size": None, "replacement_key": None}]


def test_text_without_links_has_no_statuses(conversation):
    assert attachment_links.statuses(conversation["doc_id"], "plain text") == []


# ── image headers and providers ─────────────────────────────────────────────

@pytest.mark.parametrize("media,data", [
    ("image/png", chats.png_bytes(20, 30)),
    ("image/gif", chats.gif_bytes(20, 30)),
    ("image/jpeg", chats.jpeg_bytes(20, 30)),
    ("image/webp", b"RIFF" + struct.pack("<I", 22) + b"WEBPVP8X" + struct.pack("<I", 10) + bytes(4)
     + (19).to_bytes(3, "little") + (29).to_bytes(3, "little")),
    ("image/webp", b"RIFF" + struct.pack("<I", 18) + b"WEBPVP8L" + struct.pack("<I", 5) + b"\x2f"
     + (19 | (29 << 14)).to_bytes(4, "little") + bytes(1)),
    ("image/webp", b"RIFF" + struct.pack("<I", 22) + b"WEBPVP8 " + struct.pack("<I", 10) + bytes(3)
     + b"\x9d\x01\x2a" + struct.pack("<HH", 20, 30)),
], ids=["png", "gif", "jpeg", "webp-vp8x", "webp-vp8l", "webp-vp8"])
def test_raster_size_is_read_from_the_header(media, data):
    assert image.dimensions(data, media) == (20, 30)


@pytest.mark.parametrize("media,data", [
    ("image/png", chats.png_bytes()[:12]), ("image/png", chats.png_bytes(0, 0)), ("image/gif", b"GIF89a"),
    ("image/jpeg", b"\xff\xd8\xff\xd9"), ("image/webp", b"RIFF"), ("image/bmp", b"BM" + bytes(40)),
])
def test_header_that_gives_no_size_is_refused(media, data):
    with pytest.raises(image.MessageImageError) as caught:
        image.dimensions(data, media)

    assert (caught.value.status, caught.value.code) == (422, "message_image_invalid_dimensions")


@pytest.mark.parametrize("kind,exec_type,location,expected", [
    ("claude", "cli", "local", True), ("claude", "cli", "remote", True), ("codex", "cli", "local", True),
    ("codex", "cli", None, True), ("custom", "cli", "local", True), ("custom", "cli", "remote", True),
    ("custom", "cli", None, True), ("copilot", "cli", "local", True), ("copilot", "cli", "remote", True),
    ("gemini", "cli", "local", True), ("gemini", "cli", "remote", True), ("claude", "api", "local", False),
    ("custom", "api", "remote", False), ("codex", "cli", "ssh", False),
])
def test_every_local_or_remote_cli_takes_images(kind, exec_type, location, expected):
    row = {"kind": kind, "exec_type": exec_type, "exec_location": location}

    assert image.provider_accepts_images(row) is expected


# ── image delivery ──────────────────────────────────────────────────────────

def delivery_run(conversation, tmp_path, **extra):
    context = {"conversation_id": conversation["doc_id"], "after_seq": 0, "locale": "en"}
    return {"message_image_context": context, "token_scratch_dir": str(tmp_path), **extra}


def provider(kind="claude", location="local", exec_type="cli"):
    return {"id": "p1", "kind": kind, "exec_type": exec_type, "exec_location": location}


def test_a_prompt_without_images_is_returned_as_it_is(conversation, admin_user, tmp_path):
    run = delivery_run(conversation, tmp_path)

    assert image_delivery.provider_prompt("question", provider(), run) == "question"
    assert "message_image_diagnostics" not in run


def test_local_claude_gets_the_image_copied_into_the_scratch_folder(conversation, admin_user, tmp_path):
    chats.add_image_turn(conversation, admin_user, data=chats.png_bytes(3, 2))
    run = delivery_run(conversation, tmp_path)

    prompt = image_delivery.provider_prompt("question", provider(), run)

    copied = tmp_path.resolve() / "images" / "1-0.png"
    assert copied.read_bytes() == chats.png_bytes(3, 2)
    assert f"- Message #1: {copied}" in prompt and "Open these image files with the Read tool." in prompt
    assert "could not view it" not in prompt
    assert (run["images_total"], run["images_delivered"], run["images_undelivered"]) == (1, 1, 0)
    assert "message_image_cli_args" not in run


@pytest.mark.parametrize("kind", ["custom", "copilot", "gemini"])
def test_any_other_local_cli_gets_the_image_in_its_working_folder_without_an_argument(
        kind, conversation, admin_user, tmp_path):
    chats.add_image_turn(conversation, admin_user, data=chats.png_bytes(3, 2))
    work = tmp_path / "work"
    work.mkdir()
    run = delivery_run(conversation, tmp_path, scratch_dir=str(work))

    prompt = image_delivery.provider_prompt("question", provider(kind), run)

    copied = work.resolve() / "images" / "1-0.png"
    assert copied.read_bytes() == chats.png_bytes(3, 2)
    assert f"- Message #1: {copied}" in prompt and "an image viewing tool such as Read or view_image" in prompt
    assert "say that you could not view it" in prompt and "not delivered" not in prompt
    assert (run["images_delivered"], run["images_undelivered"]) == (1, 0)
    assert "message_image_cli_args" not in run and not (tmp_path / "images").exists()


def test_codex_gets_the_images_as_command_line_arguments(conversation, admin_user, tmp_path):
    chats.add_image_turn(conversation, admin_user)
    run = delivery_run(conversation, tmp_path)

    image_delivery.provider_prompt("question", provider("codex"), run)

    assert run["message_image_cli_args"] == {"provider_id": "p1",
                                             "args": ["--image", shlex.quote(str(tmp_path.resolve() / "images" / "1-0.png"))]}


@pytest.mark.parametrize("location", ["local", "remote"])
def test_the_prompt_of_an_api_connection_says_nothing_of_images_that_come_in_its_request(
        location, conversation, admin_user, tmp_path):
    chats.add_image_turn(conversation, admin_user)
    run = delivery_run(conversation, tmp_path)

    prompt = image_delivery.provider_prompt("question", provider(location=location, exec_type="api"), run)

    assert prompt == "question" and "message_image_diagnostics" not in run
    assert not (tmp_path / "images").exists()


def test_a_remote_provider_is_offered_download_urls_instead_of_files(conversation, admin_user, tmp_path):
    uploaded, _ = chats.add_image_turn(conversation, admin_user)
    run = delivery_run(conversation, tmp_path, api_base_url="https://flowgate.test/api/v1/")

    prompt = image_delivery.provider_prompt("question", provider(location="remote"), run)

    url = f"https://flowgate.test/api/v1/conversation/{conversation['doc_id']}/images/{uploaded['image_id']}/content"
    assert f"- Message #1, image 1 (image/png): GET {url}" in prompt
    assert "could not view it" not in prompt
    assert run["images_download_available"] == 1 and run["images_delivered"] == 0


@pytest.mark.parametrize("kind", ["custom", "copilot", "gemini"])
def test_any_other_remote_cli_is_offered_download_urls_without_an_argument(kind, conversation, admin_user, tmp_path):
    uploaded, _ = chats.add_image_turn(conversation, admin_user)
    run = delivery_run(conversation, tmp_path, scratch_dir=str(tmp_path), api_base_url="https://flowgate.test/api/v1")

    prompt = image_delivery.provider_prompt("question", provider(kind, location="remote"), run)

    url = f"https://flowgate.test/api/v1/conversation/{conversation['doc_id']}/images/{uploaded['image_id']}/content"
    assert f"GET {url}" in prompt and "say that you could not view it" in prompt
    assert "not delivered" not in prompt and str(tmp_path) not in prompt
    assert "message_image_cli_args" not in run and not (tmp_path / "images").exists()


def test_only_the_latest_ten_images_are_delivered(conversation, admin_user, tmp_path):
    for _ in range(3):
        uploaded = [chats.upload_image(conversation, admin_user)["image_id"] for _ in range(5)]
        chats.add_user_turn(conversation, admin_user, "batch", images=uploaded)
    run = delivery_run(conversation, tmp_path)

    prompt = image_delivery.provider_prompt("question", provider(), run)

    assert (run["images_total"], run["images_delivered"], run["images_omitted"]) == (15, 10, 5)
    assert "5 older image(s) omitted by the latest-10 limit." in prompt and "- Message #1:" not in prompt


def test_copy_notice_counts_the_images_the_copy_path_cannot_carry(conversation, admin_user):
    context = {"conversation_id": conversation["doc_id"], "after_seq": 0, "locale": "en"}
    assert image_delivery.copy_notice(context) == ""
    chats.add_image_turn(conversation, admin_user)

    assert image_delivery.copy_notice(context) == "1 image(s) are not delivered through the copy path."
    assert image_delivery.copy_notice({**context, "after_seq": 1}) == ""


def test_an_image_path_that_cannot_be_quoted_for_the_command_line_is_refused():
    assert image_delivery.codex_image_argument("/tmp/scratch/images/1-0.png") == "/tmp/scratch/images/1-0.png"
    assert image_delivery.codex_image_argument("/tmp/with space/1-0.png") == "'/tmp/with space/1-0.png'"
    with pytest.raises(ValueError):
        image_delivery.codex_image_argument("/tmp/a,b/1-0.png")


# ── audio messages linked to a turn ──────────────────────────────────────────

def test_audio_message_becomes_a_turn_that_carries_its_transcript(client, conversation, admin_user):
    stored = chats.add_audio(conversation, admin_user, transcript="spoken words")

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                           json={"body": "", "idempotency_key": chats.next_key(), "audio_id": stored["audio_id"]})

    turn = response.json()["turn"]
    assert response.status_code == 201
    assert turn["body"] == "spoken words" and turn["audio"]["audio_id"] == stored["audio_id"]


def test_audio_of_another_person_cannot_be_linked_to_a_turn(api_client, conversation, admin_user, member):
    stored = chats.add_audio(conversation, admin_user)

    response = api_client(member).post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                                       json={"body": "", "idempotency_key": chats.next_key(), "audio_id": stored["audio_id"]})

    assert response.status_code == 422 and response.json()["detail"] == "message_audio_invalid"


# ── sweeps of expired temporary uploads ─────────────────────────────────────

def test_image_sweep_removes_unsent_images_older_than_a_day_and_keeps_the_rest(client, flow, conversation, admin_user):
    stale = chats.upload_image(conversation, admin_user)
    sent, _ = chats.add_image_turn(conversation, admin_user)
    later = datetime.fromisoformat(now_iso()) + timedelta(hours=25)

    removed = image.sweep_expired(later)
    stale_after = client.get(f"/api/v1/flows/{flow['group_id']}/message-images/{stale['image_id']}/content")
    sent_after = client.get(f"/api/v1/flows/{flow['group_id']}/message-images/{sent['image_id']}/content")

    assert removed == 1 and stale_after.status_code == 404 and sent_after.status_code == 200


def test_image_sweep_keeps_a_fresh_unsent_image(client, flow, conversation, admin_user):
    fresh = chats.upload_image(conversation, admin_user)

    removed = image.sweep_expired()
    after = client.get(f"/api/v1/flows/{flow['group_id']}/message-images/{fresh['image_id']}/content")

    assert removed == 0 and after.status_code == 200


def test_audio_sweep_removes_unsent_audio_older_than_a_day_and_keeps_the_rest(client, flow, conversation, admin_user):
    old = (datetime.now().astimezone() - timedelta(hours=25)).isoformat(timespec="seconds")
    stale = chats.add_audio(conversation, admin_user, created_at=old)
    fresh = chats.add_audio(conversation, admin_user)
    sent, _ = chats.add_audio_turn(conversation, admin_user)

    audio.sweep_expired()
    stale_after = client.get(f"/api/v1/flows/{flow['group_id']}/message-audio/{stale['audio_id']}/content")
    fresh_after = client.get(f"/api/v1/flows/{flow['group_id']}/message-audio/{fresh['audio_id']}/content")
    sent_after = client.get(f"/api/v1/flows/{flow['group_id']}/message-audio/{sent['audio_id']}/content")

    assert (stale_after.status_code, fresh_after.status_code, sent_after.status_code) == (404, 200, 200)
