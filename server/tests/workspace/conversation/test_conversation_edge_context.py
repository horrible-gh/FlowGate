"""``edge_context`` of a conversation turn: what the screen is told when an answer was given without the edge level
because it could not be read. An AI that reads the conversation with its token never gets the key."""
import pytest

from flowgate.interaction.chat.repository import chat_edge_calls, user_chat_edge_level
from testkit.seed import workspace_conversation as chats

STAMP = "2026-01-01T00:00:00Z"
NOTICE = {"fallback": True, "allow": None}


@pytest.fixture
def answers(conversation, admin_user, store):
    """A question, an ordinary answer at a level, and an answer whose level could not be used; the third call's token."""
    chats.add_user_turn(conversation, admin_user, "question")
    chats.add_ai_turn(conversation, admin_user, "without a level")
    user_chat_edge_level.upsert(admin_user["user_id"], "low", STAMP)
    chats.add_ai_turn(conversation, admin_user, "at a level")
    issued = chats.chat_token(conversation, admin_user)
    chat_edge_calls.fall_back(issued["token_id"], STAMP)
    return issued


def append(client, conversation, body, key):
    return client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json={"body": body, "idempotency_key": key})


def test_screen_reads_the_notice_and_the_ai_reads_nothing_of_it(client, api_client, conversation, answers, admin_user):
    worker = api_client(token=answers["raw_token"])
    written = append(worker, conversation, "fallen back", answers["token_id"])
    replayed = append(worker, conversation, "fallen back", answers["token_id"])
    listed = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns").json()["turns"]
    reader = api_client(token=chats.chat_token(conversation, admin_user)["raw_token"])
    read = reader.get(f"/api/v1/conversation/{conversation['doc_id']}/turns")

    assert written.status_code in (200, 201), written.text
    assert replayed.status_code in (200, 201), replayed.text
    assert [turn["edge_context"] for turn in listed] == [None, None, None, NOTICE]
    assert read.status_code == 200 and len(read.json()["turns"]) == 4
    for response in (written, replayed, read):
        assert "edge_context" not in response.text and "fallback" not in response.text
    assert chat_edge_calls.get(answers["token_id"])["turn_seq"] == 4


def test_own_message_answers_the_screen_with_the_same_key(client, conversation, answers):
    url = f"/api/v1/documents/{conversation['doc_id']}/conversation/turn"
    message = {"body": "next question", "idempotency_key": "edge-key-0002"}

    written, replayed = client.post(url, json=message), client.post(url, json=message)
    edited = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                          json={"expected_version": 1, "body": "fixed"})

    assert (written.status_code, edited.status_code) == (201, 200), (written.text, edited.text)
    for response in (written, replayed, edited):
        assert response.json()["turn"]["edge_context"] is None and "edge_context" in response.json()["turn"]


def test_live_event_of_an_answer_carries_the_notice_to_the_screens(conversation, answers):
    from flowgate.account.identity.tokens import service
    from flowgate.workspace.conversation.turns import events, turn

    result = turn.append_turn(doc_id=conversation["doc_id"], body_raw="fallen back", idempotency_key="edge-key-0003",
                              actor={"kind": "worker", "token": service.verify(answers["raw_token"])})

    assert events.build_payload(conversation, result)["turn"]["edge_context"] == NOTICE
    assert "edge_context" not in result["turn"]


def test_conversation_stays_readable_when_the_records_are_not(client, conversation, answers, store):
    store._execute("ALTER TABLE chat_edge_calls RENAME TO chat_edge_calls_away")
    try:
        response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")
    finally:
        store._execute("ALTER TABLE chat_edge_calls_away RENAME TO chat_edge_calls")

    assert response.status_code == 200, response.text
    assert [turn["edge_context"] for turn in response.json()["turns"]] == [None, None, None]


def test_answer_is_stored_when_its_record_cannot_be_written(client, api_client, conversation, answers, store):
    worker = api_client(token=answers["raw_token"])
    store._execute("ALTER TABLE chat_edge_calls RENAME TO chat_edge_calls_away")
    try:
        written = append(worker, conversation, "kept anyway", answers["token_id"])
    finally:
        store._execute("ALTER TABLE chat_edge_calls_away RENAME TO chat_edge_calls")
    listed = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns").json()["turns"]

    assert written.status_code in (200, 201), written.text
    assert (listed[-1]["seq"], listed[-1]["body"], listed[-1]["edge_context"]) == (4, "kept anyway", None)
    assert chat_edge_calls.get(answers["token_id"])["turn_seq"] is None
