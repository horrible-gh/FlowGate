"""An AI searches and reads a pasted text with its chat token: .../texts/{text_id}/search and /content, and the API tools."""
import json

import pytest

from flowgate.ai.invoke.engine import worker_tools
from testkit import seed
from testkit.fakes.ai_api_loop import api_loop, call  # noqa: F401  (fixture)
from testkit.seed import workspace_conversation as chats

LIMIT = 15_000
ONE_LINE = "FRONT" + '\uac00"\\' * 9_000 + "MIDDLE" + "\U00020bb7x" * 9_000 + "END"
MANY_LINES = "".join(f"{n}: \ub0b4\uc6a9 value\r\n" for n in range(1, 3001)) + "\n\nlast without break"


@pytest.fixture
def pasted(conversation, admin_user):
    """Send ``text`` alone in a message; returns its metadata."""
    return lambda text: chats.add_text_turn(conversation, admin_user, text)


@pytest.fixture(params=["address", "tool"])
def ask(request, worker_client, conversation, chat_token):
    """The two ways an AI reads a text: the CLI address and the API tool."""
    def by_address(kind, text, **asked):
        response = worker_client.get(
            f"/api/v1/conversation/{conversation['doc_id']}/texts/{text['text_id']}/{kind}", params=asked)
        assert len(response.content) <= LIMIT
        return response.status_code, response.json()

    def by_tool(kind, text, **asked):
        name = {"search": "search_text_file", "content": "read_text_file"}[kind]
        status, body = worker_tools._conversation_text_call(
            {"doc_ref": conversation["doc_id"]}, chat_token["raw_token"], name, {"text_id": text["text_id"], **asked})
        assert len(json.dumps(body, ensure_ascii=False).encode("utf-8")) <= LIMIT
        return status, body

    return by_address if request.param == "address" else by_tool


@pytest.mark.parametrize("original", [ONE_LINE, MANY_LINES, "\x00\x01" * 5_000, "short"],
                         ids=["one-line", "many-lines", "control-characters", "short"])
def test_reading_on_returns_every_character_once(ask, pasted, original):
    text, parts, offset = pasted(original), [], 0
    while offset is not None:
        status, page = ask("content", text, offset=offset)
        assert status == 200 and page["total_chars"] == len(original)
        assert page["partial"] is (len(page["content"]) < len(original))
        parts.append(page["content"])
        offset = page["next_offset"]

    assert "".join(parts) == original


@pytest.mark.parametrize("original", ["x" * 65_536, MANY_LINES * 2], ids=["one-line", "many-lines"])
def test_an_api_run_reads_a_long_text_to_its_end_before_it_answers(
        api_loop, conversation, chat_token, pasted, original):
    """The real loop with its turn limit and the real file; only the model and the reply's registration are scripted."""
    api_loop.real_texts = True
    text = pasted(original)
    asked = call("read_text_file", {"text_id": text["text_id"], "offset": 0})

    def pages():
        return [json.loads(result) for _id, result in api_loop.tool_results()]

    def read_on():
        """The model takes next_offset from the answer it just got, one read a turn, and replies when there is none."""
        got = pages()
        if got and got[-1]["next_offset"] is None:
            asked.update(name="send_chat_reply", input={"body": "read it all"})
            return
        if got:
            asked["input"] = {"text_id": text["text_id"], "offset": got[-1]["next_offset"]}
        api_loop.model(asked, then=read_on)

    api_loop.model(asked, then=read_on)
    api_loop.execute(scope="chat", doc_ref=conversation["doc_id"], raw_token=chat_token["raw_token"])

    read = [page for page in pages() if "content" in page]
    assert "".join(page["content"] for page in read) == original
    assert len(read) >= 5 and api_loop.run["turn_limit_exhausted"] is False
    assert api_loop.inputs("_conversation_turn_register") == [{"body": "read it all"}]


def test_lines_are_read_by_number_and_whole(ask, pasted):
    text = pasted(MANY_LINES)

    _, few = ask("content", text, start_line=1500, end_line=1501)
    _, much = ask("content", text, start_line=2)

    assert few["content"] == "1500: \ub0b4\uc6a9 value\r\n1501: \ub0b4\uc6a9 value\r\n"
    assert (few["start_line"], few["end_line"], few["next_line"], few["truncated"]) == (1500, 1501, 1502, False)
    assert much["truncated"] and much["content"].endswith("\n") and much["next_line"] == much["end_line"] + 1
    assert few["total_lines"] == 3003


@pytest.mark.parametrize("marker", ["FRONT", "MIDDLE", "END", "middle"])
def test_a_marker_anywhere_is_found_and_read_where_it_was_found(ask, pasted, marker):
    text = pasted(ONE_LINE)

    _, found = ask("search", text, q=marker)

    [match] = found["matches"]
    assert found["total_matches"] == 1 and marker.upper() in match["text"] and match["line"] == 1
    _, page = ask("content", text, offset=match["offset"], limit=len(marker))
    assert page["content"] == marker.upper()


def test_a_search_goes_on_until_every_match_was_given(ask, pasted):
    text, lines, cursor = pasted(MANY_LINES), [], None
    while cursor is not None or not lines:
        _, page = ask("search", text, q="9: ", **({"cursor": cursor} if cursor else {}))
        lines += [match["line"] for match in page["matches"]]
        assert page["total_matches"] == 300
        cursor = page["next_cursor"]

    assert lines == list(range(9, 3000, 10))


def test_a_question_that_cannot_be_answered_is_refused(ask, pasted):
    text = pasted("one\ntwo")

    assert ask("content", text, start_line=3)[0] == 422
    assert ask("content", text, start_line=1, offset=0)[0] == 422
    assert ask("content", text, offset=7)[0] == 422
    assert ask("search", text, q=" ")[0] == 422
    assert ask("search", text, q="absent")[1]["matches"] == []


def test_the_message_an_ai_receives_names_the_text_without_its_content(worker_client, conversation, chat_token, pasted):
    text = pasted("the head\n" + "filler\n" * 5_000 + "SECRET-TAIL")

    page = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")
    status, context = worker_tools._conversation_context(
        {"doc_ref": conversation["doc_id"], "issued_to": None}, chat_token["raw_token"])

    [given] = page.json()["turns"][0]["texts"]
    assert page.json()["turns"][0]["body"] == "" and given["head"] == "the head" and given["lines"] == 5_002
    assert given["url"].endswith(f"/api/v1/conversation/{conversation['doc_id']}/texts/{text['text_id']}")
    assert status == 200 and context["turns"][0]["texts"][0]["text_id"] == text["text_id"]
    assert "url" not in context["turns"][0]["texts"][0]
    assert "SECRET-TAIL" not in page.text and "SECRET-TAIL" not in json.dumps(context)


def test_a_text_opens_only_with_the_token_of_its_own_conversation(
        api_client, worker_client, flow, project, conversation, admin_user, pasted):
    text = pasted("mine")
    sibling = seed.conversations.create_conversation(flow, admin_user, title="Other chat")
    far = seed.conversations.create_conversation(seed.flows.create_flow(project), admin_user, title="Other flow")
    own = f"/api/v1/conversation/{conversation['doc_id']}/texts/{text['text_id']}/content"

    assert worker_client.get(own).status_code == 200
    for other in (sibling, far):
        client = api_client(token=chats.chat_token(other, admin_user)["raw_token"])
        assert client.get(own).status_code == 403
        assert client.get(own.replace(conversation["doc_id"], other["doc_id"])).status_code == 404
    unsent = chats.upload_text(conversation, admin_user, "not sent")
    assert worker_client.get(own.replace(text["text_id"], unsent["text_id"])).status_code == 404
    assert api_client(token="not-a-token").get(own).status_code == 401


def test_the_token_still_answers_after_reading_and_a_later_turn_reads_an_earlier_text(
        api_client, worker_client, conversation, admin_user, chat_token, pasted):
    from flowgate.account.identity.tokens import service

    text = pasted("earlier text")
    found = worker_client.get(
        f"/api/v1/conversation/{conversation['doc_id']}/texts/{text['text_id']}/search", params={"q": "earlier"})
    read = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/texts/{text['text_id']}/content")
    assert found.status_code == 200 and found.json()["total_matches"] == 1
    assert read.status_code == 200 and read.json()["content"] == "earlier text"
    assert service.verify(chat_token["raw_token"])["token_id"] == chat_token["token_id"]
    chats.add_ai_turn(conversation, admin_user, "answer")
    chats.add_user_turn(conversation, admin_user, "again")

    later = api_client(token=chats.chat_token(conversation, admin_user)["raw_token"])
    again = later.get(
        f"/api/v1/conversation/{conversation['doc_id']}/texts/{text['text_id']}/search", params={"q": "earlier"})
    assert again.status_code == 200 and again.json()["total_matches"] == 1
