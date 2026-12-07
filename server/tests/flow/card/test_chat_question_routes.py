"""GET /api/v2/chat/questions and POST /api/v2/chat/questions/{doc_id}/items/{item_id}/answers: a chat run lists
the questions of its Flow's documents and answers one on its user's behalf."""
import pytest

from testkit import questions, seed
from testkit.fakes.flow_card import (  # noqa: F401  (fixtures)
    card_flow, card_project, chat_runs, chat_session, outsider, viewer,
)
from testkit.seed import flow_card


def _code(response):
    body = response.json()
    return (body.get("error") or {}).get("code") or body.get("detail")


@pytest.fixture
def asked(card_flow, admin_user):
    """A card instruction with one open question another person asked: ``(doc, item_id)``."""
    node = flow_card.custom_card(card_flow, admin_user)
    doc = flow_card.line_document(card_flow, node, "instruction")
    asker = seed.users.create_admin()
    return doc, flow_card.question(doc["doc_id"], asker)


def test_chat_lists_the_open_questions_of_its_flow(api_client, asked, chat_session):
    doc, item_id = asked
    chat = chat_session()

    response = api_client(token=chat["raw"]).get("/api/v2/chat/questions")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["flow_id"] == doc["group_id"] and body["include_answered"] is False
    assert [d["doc_id"] for d in body["documents"]] == [doc["doc_id"]]


def test_chat_lists_the_questions_of_one_document(api_client, asked, card_flow, admin_user, chat_session):
    doc, open_item = asked
    asker = seed.users.create_admin()
    (answered_item,) = questions.ask(doc, asker, "Which port serves health?")
    questions.person_answers(doc, asker, answered_item)
    other = flow_card.standalone_document(card_flow, admin_user)
    other_item = flow_card.question(other["doc_id"], asker)
    chat = chat_session()

    def listed(query):
        response = api_client(token=chat["raw"]).get(f"/api/v2/chat/questions?{query}")
        assert response.status_code == 200, response.text
        body = response.json()
        shown = {d["doc_id"]: {q["item_id"]: bool(q.get("answered")) for q in d["questions"]} for d in body["documents"]}
        return body["include_answered"], shown

    assert listed(f"doc_id={doc['doc_id']}") == (False, {doc["doc_id"]: {open_item: False}})
    assert listed(f"doc_id={doc['doc_id']}&include_answered=true") == (
        True, {doc["doc_id"]: {open_item: False, answered_item: True}})
    assert listed(f"doc_id={other['doc_id']}&include_answered=true") == (True, {other["doc_id"]: {other_item: False}})


def test_chat_question_list_with_an_unknown_parameter_is_refused(api_client, chat_session):
    chat = chat_session()

    response = api_client(token=chat["raw"]).get("/api/v2/chat/questions?status=open")

    assert response.status_code == 422
    assert _code(response) == "invalid_request", response.text


def test_chat_question_list_without_a_token_is_unauthorized(api_client):
    response = api_client().get("/api/v2/chat/questions")

    assert response.status_code == 401
    assert _code(response) == "Not authenticated", response.text


def test_chat_question_list_with_a_worker_token_is_forbidden(api_client, asked, admin_user):
    doc, _item_id = asked
    token = seed.tokens.issue_worker_token(doc, admin_user)

    response = api_client(token=token["raw_token"]).get("/api/v2/chat/questions")

    assert response.status_code == 403
    assert _code(response) == "chat_document_forbidden", response.text


def test_chat_answers_a_question_in_reading_mode(api_client, asked, chat_session):
    doc, item_id = asked
    chat = chat_session("read_only")

    response = api_client(token=chat["raw"]).post(f"/api/v2/chat/questions/{doc['doc_id']}/items/{item_id}/answers",
                                                  json={"body": "Port 9100."})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["doc_id"], body["item_id"], body["replayed"]) == (doc["doc_id"], item_id, False)
    assert body["answer_id"]


def test_second_answer_of_the_same_run_replays_the_first(api_client, asked, chat_session):
    doc, item_id = asked
    chat = chat_session()
    path = f"/api/v2/chat/questions/{doc['doc_id']}/items/{item_id}/answers"
    first = api_client(token=chat["raw"]).post(path, json={"body": "Port 9100."})

    response = api_client(token=chat["raw"]).post(path, json={"body": "Port 9200."})

    assert first.status_code == response.status_code == 200, response.text
    assert response.json()["replayed"] is True
    assert response.json()["answer_id"] == first.json()["answer_id"]


def test_question_a_person_answered_is_not_answered_by_the_chat(api_client, asked, chat_session):
    doc, item_id = asked
    questions.person_answers(doc, seed.users.create_admin(), item_id)
    chat = chat_session()

    response = api_client(token=chat["raw"]).post(f"/api/v2/chat/questions/{doc['doc_id']}/items/{item_id}/answers",
                                                  json={"body": "Port 9200."})

    assert response.status_code == 409, response.text
    assert _code(response) == "question_already_answered"


@pytest.mark.parametrize("payload, code", [
    ({}, "invalid_answer"),
    ({"body": "   "}, "invalid_answer"),
    ({"body": 3}, "invalid_request"),
    ({"body": "x", "author": "me"}, "invalid_request"),
])
def test_malformed_answer_is_refused(api_client, asked, chat_session, payload, code):
    doc, item_id = asked
    chat = chat_session()

    response = api_client(token=chat["raw"]).post(f"/api/v2/chat/questions/{doc['doc_id']}/items/{item_id}/answers",
                                                  json=payload)

    assert response.status_code == 422
    assert _code(response) == code, response.text


def test_answer_to_an_unknown_question_is_not_found(api_client, asked, chat_session):
    doc, item_id = asked
    chat = chat_session()

    response = api_client(token=chat["raw"]).post(
        f"/api/v2/chat/questions/{doc['doc_id']}/items/{item_id + 1000}/answers", json={"body": "x"})

    assert response.status_code == 404
    assert _code(response) == "question_not_found", response.text


def test_answer_on_an_unknown_document_is_not_found(api_client, chat_session):
    chat = chat_session()

    response = api_client(token=chat["raw"]).post("/api/v2/chat/questions/no.such.0001-T/items/1/answers",
                                                  json={"body": "x"})

    assert response.status_code == 404
    assert _code(response) == "Resource not found", response.text


def test_answer_on_the_conversation_itself_is_refused(api_client, chat_session):
    chat = chat_session()

    response = api_client(token=chat["raw"]).post(
        f"/api/v2/chat/questions/{chat['chat_doc']['doc_id']}/items/1/answers", json={"body": "x"})

    assert response.status_code == 422
    assert _code(response) == "question_target_invalid", response.text


def test_answer_on_a_document_of_another_flow_is_refused(api_client, card_project, admin_user, chat_session):
    other = flow_card.standalone_document(seed.flows.create_flow(card_project), admin_user)
    chat = chat_session()

    response = api_client(token=chat["raw"]).post(f"/api/v2/chat/questions/{other['doc_id']}/items/1/answers",
                                                  json={"body": "x"})

    assert response.status_code == 403
    assert _code(response) == "question_outside_flow", response.text


def test_answer_without_a_token_is_unauthorized(api_client, asked):
    doc, item_id = asked

    response = api_client().post(f"/api/v2/chat/questions/{doc['doc_id']}/items/{item_id}/answers", json={"body": "x"})

    assert response.status_code == 401
    assert _code(response) == "Not authenticated", response.text
