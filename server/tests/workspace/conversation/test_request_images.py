"""Images inside the requests of an API connection: their shape, what is left out, and a model server that refuses them.

The API tool loop, the stored conversation and its image files are real; only the model and the reply's registration
are scripted."""
import base64
import io
import itertools
import json
import logging
import os
import urllib.error
from types import SimpleNamespace

import pytest

from flowgate.ai.invoke.engine import worker_tools
from flowgate.ai.invoke.engine.providers import api as provider_api
from flowgate.interaction.chat.runtime import settings
from flowgate.workspace.conversation.media import image, image_delivery
from flowgate.workspace.conversation.repository import conversation_turns
from testkit.fakes.ai_api_loop import api_loop, call  # noqa: F401  (fixture)
from testkit.fakes.claude_messages import claude_messages  # noqa: F401  (fixture)
from testkit.seed import workspace_conversation as chats

PNG = chats.png_bytes(3, 2)
REPLY = call("send_chat_reply", {"body": "done"}, "reply")
KINDS = pytest.mark.parametrize("kind", ["claude", "openai"])
REFUSED = "image(s) are present, but the model server did not accept them"


def text(value):
    return {"type": "text", "text": value}


def picture(kind, data=PNG, media="image/png"):
    encoded = base64.b64encode(data).decode()
    if kind == "claude":
        return {"type": "image", "source": {"type": "base64", "media_type": media, "data": encoded}}
    return {"type": "image_url", "image_url": {"url": f"data:{media};base64,{encoded}"}}


def refusal(code, body=b"{}", reason="Refused"):
    return urllib.error.HTTPError("http://model.test", code, reason, {}, io.BytesIO(body))


def pictures(request):
    """Every image part in the messages of a request, inside tool results as well."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") in ("image", "image_url"):
                found.append(node)
            else:
                walk(list(node.values()))
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(request.conversation)
    return found


def add_batch(conversation, user, count, data=None):
    """One message with ``count`` images."""
    uploaded = [chats.upload_image(conversation, user, data)["image_id"] for _ in range(count)]
    chats.add_user_turn(conversation, user, "batch", images=uploaded)


def counts(run):
    return run["images_total"], run["images_delivered"], run["images_omitted"]


@pytest.fixture(autouse=True)
def agent_pepper_restored(monkeypatch):
    """The agent pepper id a chat run may set lazily is put back as it was after the test."""
    key = "FLOWGATE_AGENT_PEPPER_ID"
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)


@pytest.fixture
def waiting_image(conversation, admin_user):
    """#2 is an image sent alone while the AI answered #1. Ask for it before ``chat``: the loop fake knows no token
    but its own, and the answer is written with a real one."""
    chats.add_user_turn(conversation, admin_user, "first question")
    chats.add_image_turn(conversation, admin_user, body="", data=PNG)
    chats.add_ai_turn(conversation, admin_user, "first answer", based_on_seq=1)
    return conversation_turns.oldest_unread_user_seq(conversation["doc_id"], [2])


@pytest.fixture
def chat(api_loop, conversation, admin_user):
    """``chat(kind)``: run the loop on the stored conversation, read the way a chat run reads it."""
    def execute(kind="openai", **fields):
        issued = chats.chat_token(conversation, admin_user)
        run = {"doc_ref": conversation["doc_id"], "issued_to": admin_user["user_id"], "raw_token": issued["raw_token"],
               **fields}
        api_loop.context = worker_tools._conversation_context(run, issued["raw_token"])
        assert api_loop.context[0] == 200
        return api_loop.execute(scope="chat", provider=kind, **run)
    return execute


@pytest.fixture
def latest_turn_only(admin_user):
    settings.save_chat_settings(admin_user["user_id"], {"context_mode": "recent", "context_turns": 1})


# ── the first request ───────────────────────────────────────────────────────

@KINDS
def test_an_image_sent_alone_is_in_the_request_before_the_conversation(kind, chat, api_loop, conversation, admin_user):
    chats.add_image_turn(conversation, admin_user, body="", data=PNG)
    api_loop.model(REPLY)

    assert chat(kind) == ("started_ok", None)

    label, shown, words = api_loop.requests[0].conversation[-1]["content"]
    assert (label, shown) == (text("Message #1, image 1:"), picture(kind))
    assert words["text"].startswith("The server fetched") and "## What to do now" in words["text"]
    assert '"image_id"' in words["text"] and '"url"' not in words["text"]
    assert (api_loop.run["images_total"], api_loop.run["images_delivered"], api_loop.run["images_undelivered"]) == (1, 1, 0)
    [record] = image_delivery.diagnostic_history(api_loop.run)
    assert (record["reason"], record["images_delivered"], record["provider_id"]) == ("message_images", 1, f"p-{kind}")


@KINDS
def test_a_request_without_images_is_plain_text_as_before(kind, chat, api_loop, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "text only")
    api_loop.model(REPLY)

    chat(kind)

    [request] = api_loop.requests
    assert [type(message["content"]) for message in request.conversation] == [str, str, str]
    assert request.extra == {} and "message_image_diagnostics" not in api_loop.run


def test_only_the_latest_ten_images_are_in_the_request(chat, api_loop, conversation, admin_user):
    for _ in range(3):
        add_batch(conversation, admin_user, 5)
    api_loop.model(REPLY)

    chat()

    content = api_loop.requests[0].conversation[-1]["content"]
    assert len(pictures(api_loop.requests[0])) == 10 and content[0] == text("Message #2, image 1:")
    assert content[-2]["text"].startswith("5 older image(s) omitted by the latest-10 limit.")
    assert counts(api_loop.run) == (15, 10, 5)


@KINDS
def test_an_image_whose_file_cannot_be_read_is_told_and_answered(
        kind, claude_messages, chat, api_loop, conversation, admin_user, tmp_path):
    uploaded, _ = chats.add_image_turn(conversation, admin_user)
    chats.redirect_image_folder(uploaded, tmp_path / "outside")
    claude_messages.answers(REPLY)
    api_loop.model(REPLY)

    assert chat(kind) == ("started_ok", None)

    [sent] = claude_messages.requests if kind == "claude" else [{"messages": api_loop.requests[0].conversation}]
    assert claude_messages.refusals == [] and ("system" in sent) == (kind == "claude")
    assert sent["messages"][-1]["content"].startswith("1 image(s) not delivered because the file could not be read.")
    assert (api_loop.run["images_delivered"], api_loop.run["images_copy_failed"]) == (0, 1)
    assert api_loop.inputs("_conversation_turn_register") == [{"body": "done"}]


def test_an_image_sent_while_the_ai_answered_is_in_the_first_request_of_the_follow_up(
        waiting_image, chat, api_loop, latest_turn_only):
    api_loop.model(REPLY)

    chat(message_image_context={"waiting_from": waiting_image, "locale": "en"})

    assert api_loop.requests[0].conversation[-1]["content"][:2] == [text("Message #2, image 1:"), picture("openai")]


@pytest.mark.parametrize("system", [[{"role": "system", "content": "rules"}], []], ids=["with system", "without"])
def test_the_claude_wire_always_moves_the_leading_system_text(system):
    sent, messages = [], [*system, {"role": "user", "content": "hi"}]

    provider_api._call_anthropic(
        "http://claude.test", "m", "k", messages, 5, "tool", "", {},
        post=lambda url, headers, body, timeout: sent.append(body) or {"content": []})

    assert sent[0].get("system") == ("rules" if system else None)
    assert sent[0]["messages"] == [{"role": "user", "content": "hi"}] == messages[-1:] and messages[:-1] == system


# ── earlier turns read during the run ───────────────────────────────────────

@KINDS
def test_images_of_earlier_turns_come_with_the_read_and_only_once(
        kind, chat, api_loop, conversation, admin_user, latest_turn_only):
    chats.add_image_turn(conversation, admin_user, body="earlier", data=PNG)
    chats.add_user_turn(conversation, admin_user, "what was in it?")
    api_loop.model(call("read_chat_history", {"before_seq": 2}, "a"), call("read_help", {}, "b"))
    api_loop.model(call("read_chat_history", {"before_seq": 2}, "c")).model(REPLY)

    chat(kind)

    first, second, third = api_loop.requests
    assert pictures(first) == [] and pictures(second) == pictures(third) == [picture(kind)]
    tail = second.conversation[-3:]
    if kind == "claude":
        label, shown, page = tail[1]["content"][0]["content"]
        assert first.extra == second.extra == {} and json.loads(page["text"])["turns"][0]["body"] == "earlier"
    else:
        assert [message["role"] for message in tail] == ["tool", "tool", "user"]
        assert json.loads(tail[0]["content"])["turns"][0]["body"] == "earlier"
        label, shown, _words = tail[2]["content"]
    assert (label, shown) == (text("Message #1, image 1:"), picture(kind))


def test_a_server_with_the_rules_of_claude_takes_every_request_up_to_the_earlier_image(
        claude_messages, chat, api_loop, conversation, admin_user, latest_turn_only):
    chats.add_image_turn(conversation, admin_user, body="earlier", data=PNG)
    chats.add_user_turn(conversation, admin_user, "what was in it?")
    claude_messages.answers(call("read_chat_history", {"before_seq": 2}, "a")).answers(REPLY)

    assert chat("claude") == ("started_ok", None)

    first, second = claude_messages.requests
    assert claude_messages.refusals == [] and first["system"] == second["system"]
    assert [message["role"] for message in first["messages"]] == ["user", "user"]
    [result] = second["messages"][-1]["content"]
    assert result["content"][:2] == [text("Message #1, image 1:"), picture("claude")]
    assert api_loop.inputs("_conversation_turn_register") == [{"body": "done"}] and counts(api_loop.run) == (1, 1, 0)


def test_the_server_with_the_rules_of_claude_refuses_a_leading_system_message(claude_messages):
    messages = [{"role": "system", "content": "rules"}, {"role": "user", "content": "hi"}]

    with pytest.raises(urllib.error.HTTPError) as raised:
        provider_api._http_post_json(f"{claude_messages.url}/v1/messages", {"x-api-key": "k", "anthropic-version": "v"},
                                     {"model": "m", "max_tokens": 1, "messages": messages}, 5)

    assert raised.value.code == 400 and "cannot be the first message" in claude_messages.refusals[0]


@KINDS
def test_a_read_adds_no_image_to_a_request_that_holds_ten_later_ones(
        kind, chat, api_loop, conversation, admin_user):
    settings.save_chat_settings(admin_user["user_id"], {"context_mode": "recent", "context_turns": 2})
    for count in (2, 5, 5):
        add_batch(conversation, admin_user, count)
    api_loop.model(call("read_chat_history", {"before_seq": 2}, "a"))
    api_loop.model(call("read_chat_history", {"before_seq": 2}, "b")).model(REPLY)

    chat(kind)

    first, second, third = api_loop.requests
    assert len(pictures(first)) == 10 and pictures(second) == pictures(third) == pictures(first)
    told = "2 older image(s) omitted by the latest-10 limit."
    assert [json.dumps(request.conversation).count(told) for request in (first, second, third)] == [0, 1, 2]
    assert counts(api_loop.run) == (12, 10, 2)


@KINDS
def test_later_images_of_a_second_read_take_the_place_of_the_oldest_ones(
        kind, chat, api_loop, conversation, admin_user, latest_turn_only):
    for count in (3, 5, 5):
        add_batch(conversation, admin_user, count)
    api_loop.model(call("read_chat_history", {"before_seq": 2}, "a"))
    api_loop.model(call("read_chat_history", {"before_seq": 3}, "b")).model(REPLY)

    chat(kind)

    assert [len(pictures(request)) for request in api_loop.requests] == [5, 8, 10]
    last = json.dumps(api_loop.requests[2].conversation)
    assert last.count("(This image was left out by the latest-10 limit.") == 3
    assert all(f"Message #{seq}, image 5:" in last for seq in (2, 3)) and counts(api_loop.run) == (13, 10, 3)


# ── a model server that refuses the images ──────────────────────────────────

@KINDS
@pytest.mark.parametrize("code, body", [
    (400, b'{"error": {"message": "m is not a multimodal model"}}'), (413, b""), (422, b"[]"),
    (500, b'{"error": {"message": "image input is not supported - hint: mmproj"}}'),
])
def test_a_refused_request_is_sent_once_more_without_its_images(
        kind, code, body, chat, api_loop, conversation, admin_user, caplog):
    chats.add_image_turn(conversation, admin_user, body="look", data=PNG)
    api_loop.model_fails(refusal(code, body)).model(REPLY)

    with caplog.at_level(logging.DEBUG):
        assert chat(kind) == ("started_ok", None)

    first, second = api_loop.requests
    content = second.conversation[-1]["content"]
    assert content.startswith(f"1 {REFUSED}") and "say that you could not view them" in content
    assert content.endswith(first.conversation[-1]["content"][-1]["text"]) and pictures(second) == []
    assert second.extra == first.extra == {}
    assert (api_loop.run["images_delivered"], api_loop.run["images_undelivered"]) == (0, 1)
    [record] = image_delivery.diagnostic_history(api_loop.run)
    assert (record["images_refused"], record["images_refused_status"]) == (1, code)
    assert [turn["disposition"] for turn in api_loop.run["api_turn_trace"]][0] == "model_images_refused"
    assert "startup_retry_count" not in api_loop.run and api_loop.signal.waits == []
    encoded = base64.b64encode(PNG).decode()
    assert encoded not in caplog.text and encoded not in repr(api_loop.run)


@pytest.mark.parametrize("code, body", [
    (401, b"{}"), (403, b"{}"), (404, b"{}"), (429, b"{}"), (503, b"image"), (529, b"{}"), (500, b"{}"),
    (400, b'{"error": {"code": "model_not_found"}}'), (400, b'{"error": {"message": "API key not valid"}}'),
    (400, b'{"error": {"code": "model_not_found", "message": "The model `image-model` was refused"}}'),
    (400, b'{"error": {"message": "The model `image-model` does not exist"}}'),
    (422, b'{"error": {"message": "model \\"image-model\\" not found, try pulling it first"}}'),
    (400, b'{"error": {"code": "insufficient_quota", "message": "No image-model quota is left"}}'),
    (500, b'{"error": {"message": "multimodal pool: rate limit reached"}}'),
])
def test_another_failure_of_a_request_with_images_is_not_sent_again(code, body, chat, api_loop, conversation, admin_user):
    chats.add_image_turn(conversation, admin_user)
    api_loop.model_fails(refusal(code, body))

    assert chat() == ("api_error", f"{code} Refused")

    assert len(api_loop.requests) == 1 and api_loop.run["images_delivered"] == 1


def test_a_request_without_images_is_not_sent_again_after_a_refusal(chat, api_loop, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "text only")
    api_loop.model_fails(refusal(400, b"image"))

    assert chat() == ("api_error", "400 Refused") and len(api_loop.requests) == 1


def test_a_second_refusal_ends_the_run(chat, api_loop, conversation, admin_user):
    chats.add_image_turn(conversation, admin_user)
    api_loop.model_fails(refusal(400)).model_fails(refusal(400))

    assert chat() == ("api_error", "400 Refused") and len(api_loop.requests) == 2


@KINDS
def test_images_refused_in_a_later_turn_do_not_count_as_a_failed_run(
        kind, chat, api_loop, conversation, admin_user, latest_turn_only):
    chats.add_image_turn(conversation, admin_user, data=PNG)
    chats.add_user_turn(conversation, admin_user, "what was in it?")
    outcome = {"model_calls": []}
    api_loop.model(call("read_chat_history", {"before_seq": 2}, "a")).model_fails(refusal(400)).model(REPLY)

    assert chat(kind, _launch_outcome=outcome) == ("started_ok", None)

    assert REFUSED in json.dumps(api_loop.requests[2].conversation) and pictures(api_loop.requests[2]) == []
    assert [state for state, _model in outcome["model_calls"]] == ["reported", "failed", "reported"]
    assert "model_call_failure" not in outcome
    assert api_loop.inputs("_conversation_turn_register") == [{"body": "done"}]


# ── a limit on the size of the request ──────────────────────────────────────

def limited(conversation, run, max_bytes):
    """``RequestImages`` that takes ``max_bytes`` of image files, and the stored turns 1 to 3."""
    held = image_delivery.RequestImages(run, {"id": "p1", "kind": "openai"}, conversation["doc_id"], "en", max_bytes)
    return held, [{"seq": seq, "images": image.for_turn(conversation["doc_id"], seq)} for seq in (1, 2, 3)]


def test_the_oldest_images_are_left_out_when_the_files_pass_the_limit(conversation, admin_user):
    data, run, message = PNG + bytes(1000), {}, {"role": "user", "content": "question"}
    for _ in range(3):
        chats.add_image_turn(conversation, admin_user, data=data)
    held, turns = limited(conversation, run, 2 * len(data))

    held.put(message, turns)

    assert [part.get("text") for part in message["content"]][::2] == [
        "Message #2, image 1:", "Message #3, image 1:", message["content"][4]["text"]]
    assert message["content"][4]["text"].startswith("1 older image(s) omitted by the request size limit.")
    assert (run["images_delivered"], run["images_omitted"]) == (2, 1)
    assert held.drop_oldest() and "left out by the request size limit" in message["content"][1]["text"]
    assert message["content"][3] == picture("openai", data) and run["images_omitted"] == 2
    assert held.drop_oldest() and not held.drop_oldest() and run["images_delivered"] == 0
    held.note_size_unverified()
    [record] = image_delivery.diagnostic_history(run)
    assert record["images_size_unverified"] is True and "images_size_unverified" not in run


@pytest.mark.parametrize("batches, left", [      # (images, kilobytes of each) of three messages; 10 kB are taken
    ([(1, 4), (1, 3), (1, 4)], [0, 1, 1]), ([(1, 1), (1, 7), (1, 4)], [0, 0, 1]), ([(5, 1), (5, 1), (1, 1)], [4, 5, 1]),
])
def test_the_latest_images_within_the_limits_stay_in_whatever_order_they_are_read(
        batches, left, conversation, admin_user):
    files = [PNG.ljust(size * 1000, bytes([number])) for number, (_, size) in enumerate(batches)]
    for data, (count, _) in zip(files, batches):
        add_batch(conversation, admin_user, count, data)
    total = sum(count for count, _ in batches)

    for order in itertools.permutations((0, 1, 2)):
        run, request = {}, SimpleNamespace(conversation=[])
        held, turns = limited(conversation, run, 10_000)
        for number in order * 2:
            request.conversation.append({"role": "user", "content": "read"})
            held.put(request.conversation[-1], [turns[number]])

        assert [pictures(request).count(picture("openai", data)) for data in files] == left, order
        assert counts(run) == (total, sum(left), total - sum(left)), order
