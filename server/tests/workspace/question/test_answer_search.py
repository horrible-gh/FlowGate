"""Searching the project's settled answers and reusing one instead of registering the same question again."""
import pytest

from testkit import seed

QUESTION = "Should invoices round to whole cents"


@pytest.fixture
def flow(admin_user):
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


@pytest.fixture
def answered(client, flow, admin_user):
    """A document whose question is answered: ``(document, item_id, answer_id)``."""
    document = seed.documents.create_document(flow, admin_user, type_code="T", title="Billing instruction")
    asked = client.post(f"/api/v1/q/{document['doc_id']}/questions", json={"questions": [{"body": QUESTION}]})
    assert asked.status_code == 200
    item_id = asked.json()["added_item_ids"][0]
    answer = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers",
                         json={"body": "Yes, round half up to whole cents."})
    assert answer.status_code == 200
    return document, item_id, answer.json()["answer_id"]


@pytest.fixture
def asking(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="TR", title="Billing report")


def test_search_lists_answers_of_the_project(client, answered, asking):
    document, item_id, answer_id = answered

    response = client.get(f"/api/v1/q/{asking['doc_id']}/search?q=invoices&limit=5")

    assert response.status_code == 200
    body = response.json()
    assert body["view"] == "list" and body["total_count"] == 1
    row = body["items"][0]
    assert (row["answer_id"], row["item_id"], row["doc_id"]) == (answer_id, item_id, document["doc_id"])
    assert row["answer_preview"].startswith("Yes, round half up")
    assert body["detail"]["url"].endswith("/search/{answer_id}")


def test_a_question_nobody_asked_before_finds_nothing_and_is_registered(client, asking):
    found = client.get(f"/api/v1/q/{asking['doc_id']}/search?q=invoices")
    asked = client.post(f"/api/v1/q/{asking['doc_id']}/questions", json={"questions": [{"body": QUESTION}]})

    assert found.status_code == 200, found.json()
    assert (found.json()["items"], found.json()["total_count"], found.json()["next_cursor"]) == ([], 0, None)
    assert asked.status_code == 200, asked.json()
    assert len(asked.json()["added_item_ids"]) == 1


def test_search_does_not_reach_another_project(client, answered, admin_user):
    other_flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    elsewhere = seed.documents.create_document(other_flow, admin_user, type_code="T")

    response = client.get(f"/api/v1/q/{elsewhere['doc_id']}/search?q=invoices")

    assert response.status_code == 200 and response.json()["items"] == []


def test_search_with_a_worker_token_of_the_document(api_client, answered, asking, admin_user):
    token = seed.tokens.issue_worker_token(asking, admin_user)

    response = api_client(token=token["raw_token"]).get(f"/api/v1/q/{asking['doc_id']}/search?q=cents")

    assert response.status_code == 200 and response.json()["total_count"] == 1


def test_search_refuses_an_outsider_and_an_anonymous_caller(api_client, asking):
    path = f"/api/v1/q/{asking['doc_id']}/search?q=invoices"

    assert api_client().get(path).status_code == 401
    assert api_client(seed.users.create_user()).get(path).status_code == 403


@pytest.mark.parametrize("query", ["", "q=", "q=invoices&limit=0", "q=invoices&limit=51", "q=invoices&before_id=0"])
def test_search_with_invalid_parameters_is_refused(client, asking, query):
    response = client.get(f"/api/v1/q/{asking['doc_id']}/search?{query}")

    assert response.status_code == 422


@pytest.mark.parametrize("query", ["q=invoices&cursor=bm90LWEtY3Vyc29y", "q=invoices&before_id=999999"])
def test_search_with_an_unknown_cursor_is_refused(client, answered, asking, query):
    response = client.get(f"/api/v1/q/{asking['doc_id']}/search?{query}")

    assert response.status_code == 422
    assert response.json()["error_message"] == "invalid_search_cursor"


def test_search_pages_with_the_returned_cursor(client, flow, admin_user, asking):
    document = seed.documents.create_document(flow, admin_user, type_code="T")
    for body in ("Does the invoice job retry", "Does the invoice mail attach a PDF"):
        item_id = client.post(f"/api/v1/q/{document['doc_id']}/questions",
                              json={"questions": [{"body": body}]}).json()["added_item_ids"][0]
        client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers", json={"body": "Yes."})

    first = client.get(f"/api/v1/q/{asking['doc_id']}/search?q=invoice&limit=1").json()
    second = client.get(f"/api/v1/q/{asking['doc_id']}/search?q=invoice&limit=1&cursor={first['next_cursor']}")

    assert first["total_count"] == 2 and first["next_cursor"]
    assert second.status_code == 200
    assert second.json()["items"][0]["answer_id"] != first["items"][0]["answer_id"]
    assert second.json()["next_cursor"] is None


def test_search_detail_returns_the_full_question_and_answer(client, answered, asking):
    _document, _item_id, answer_id = answered

    response = client.get(f"/api/v1/q/{asking['doc_id']}/search/{answer_id}")

    assert response.status_code == 200
    item = response.json()["item"]
    assert item["body"] == QUESTION and item["answer_body"] == "Yes, round half up to whole cents."


def test_search_detail_of_another_project_is_not_found(client, answered, admin_user):
    _document, _item_id, answer_id = answered
    elsewhere = seed.documents.create_document(
        seed.flows.create_flow(seed.projects.create_project(admin_user)), admin_user, type_code="T")

    response = client.get(f"/api/v1/q/{elsewhere['doc_id']}/search/{answer_id}")

    assert response.status_code == 404
    assert response.json()["error_message"] == "answer_not_found"


def test_search_detail_refuses_an_outsider_an_anonymous_caller_and_a_bad_id(api_client, client, answered, asking):
    _document, _item_id, answer_id = answered
    path = f"/api/v1/q/{asking['doc_id']}/search/{answer_id}"

    assert api_client().get(path).status_code == 401
    assert api_client(seed.users.create_user()).get(path).status_code == 403
    assert client.get(f"/api/v1/q/{asking['doc_id']}/search/first").status_code == 422


def test_same_question_returns_the_settled_answer_instead_of_a_new_item(client, answered, asking):
    _document, _item_id, answer_id = answered

    response = client.post(f"/api/v1/q/{asking['doc_id']}/questions", json={"questions": [{"body": QUESTION + "?"}]})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "reused_answer" and body["added_item_ids"] == []
    assert body["reused_answer"]["answer_id"] == answer_id
    assert body["next_action"] == "continue_with_existing_answer"
    assert client.get(f"/api/v1/q/{asking['doc_id']}").json()["qa"]["items"] == []


def test_rejecting_a_candidate_without_a_reason_blocks_the_batch(client, answered, asking):
    _document, _item_id, answer_id = answered

    response = client.post(f"/api/v1/q/{asking['doc_id']}/questions", json={"questions": [
        {"body": QUESTION, "rejected_answer_id": answer_id},
        {"body": "Which currency does the refund use"}]})

    assert response.status_code == 409
    assert response.json()["code"] == "existing_answer_requires_reason"
    assert client.get(f"/api/v1/q/{asking['doc_id']}").json()["qa"]["items"] == []


def test_rejecting_a_candidate_with_a_reason_registers_the_question(client, answered, asking):
    _document, _item_id, answer_id = answered

    response = client.post(f"/api/v1/q/{asking['doc_id']}/questions", json={"questions": [
        {"body": QUESTION, "rejected_answer_id": answer_id, "reuse_rejection_reason": "Tax rules changed."}]})

    assert response.status_code == 200
    assert response.json()["status"] == "registered" and len(response.json()["added_item_ids"]) == 1


@pytest.mark.parametrize("question", [
    {"body": QUESTION, "reuse_rejection_reason": "Tax rules changed."},
    {"body": QUESTION, "rejected_answer_id": 1, "reuse_rejection_reason": "   "},
    {"body": "Is the ledger export weekly", "rejected_answer_id": 999999, "reuse_rejection_reason": "Other."},
])
def test_reuse_rejection_fields_that_do_not_fit_are_refused(client, answered, asking, question):
    response = client.post(f"/api/v1/q/{asking['doc_id']}/questions", json={"questions": [question]})

    assert response.status_code == 422


def test_search_with_corrupted_worker_text_is_refused(api_client, answered, asking, admin_user):
    token = seed.tokens.issue_worker_token(asking, admin_user)

    response = api_client(token=token["raw_token"]).get(f"/api/v1/q/{asking['doc_id']}/search",
                                                        params={"q": "?? ???? ?????"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "encoding_corrupted"
