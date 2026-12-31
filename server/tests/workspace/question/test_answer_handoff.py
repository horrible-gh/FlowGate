"""Handing a question item to an AI (copied mention, in-app run) and the responder's hand-off to a person.

The in-app run uses a registered provider (``seed.providers``) whose executor is the ``ai_executor`` stand-in.
"""
import pytest

from flowgate.account.identity.tokens import service as tokens
from flowgate.ai.invoke.engine import runtime
from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from flowgate.workspace.question.repository import question_items
from testkit import questions, seed, wait


@pytest.fixture
def flow(admin_user):
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="T", title="Billing instruction")


@pytest.fixture
def item_id(client, document):
    response = client.post(f"/api/v1/q/{document['doc_id']}/questions",
                           json={"questions": [{"body": "Should invoices round to whole cents?"}]})
    assert response.status_code == 200
    return response.json()["added_item_ids"][0]


@pytest.fixture
def responder(document, admin_user, item_id):
    """A worker token of the run dispatched as the item's responder."""
    assert question_items.claim_responder_dispatch(item_id, "run-responder")
    return seed.tokens.issue_worker_token(document, admin_user, ai_run_id="run-responder")


def responder_of(client, doc_id):
    return client.get(f"/api/v1/q/{doc_id}").json()["qa"]["items"][0]["responder"]


def finished(run_id):
    """Wait for the in-app run to end, so that no worker thread outlives the test."""
    wait.until(lambda: not runtime.is_run_live(run_id), timeout=10)


@pytest.fixture
def provider(storage_root, ai_executor, document):
    """An enabled provider for the project; its runs reach ``ai_executor`` only."""
    return seed.providers.register_provider(name="Answer AI")


def test_ai_mention_returns_a_token_bound_to_the_document(client, document, item_id, admin_user):
    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-mention")

    assert response.status_code == 200
    body = response.json()
    assert body["item_id"] == item_id and body["mention"]
    issued = tokens.verify(body["raw_token"])
    assert issued["doc_ref"] == document["doc_id"] and issued["issued_to"] == admin_user["user_id"]
    assert issued["action_scope"] == "edit"


def test_ai_mention_refuses_an_outsider_and_an_anonymous_caller(api_client, document, item_id):
    path = f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-mention"

    assert api_client().post(path).status_code == 401
    assert api_client(seed.users.create_user()).post(path).status_code == 403


def test_ai_mention_for_an_item_of_no_such_document_is_not_found(client, flow, document, item_id):
    missing_doc_id = f"{flow['group_id']}.{document['seq'] + 1:04d}-T"

    response = client.post(f"/api/v1/q/{missing_doc_id}/items/{item_id}/answers/ai-mention")

    assert response.status_code == 404


def test_ai_mention_for_an_item_of_another_document_is_not_found(client, flow, admin_user, item_id):
    other = seed.documents.create_document(flow, admin_user, type_code="N")

    response = client.post(f"/api/v1/q/{other['doc_id']}/items/{item_id}/answers/ai-mention")

    assert response.status_code == 404


def test_ai_mention_on_an_archived_flow_is_refused(client, flow, document, item_id, admin_user):
    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-mention")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_archived"


def test_ai_request_without_a_provider_is_refused_and_recorded_on_the_item(client, document, item_id):
    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-request", json={})

    assert response.status_code == 409
    body = response.json()
    assert body["ok"] is False and body["code"] == "no_provider_registered" and body["item_id"] == item_id
    state = responder_of(client, document["doc_id"])
    assert state["state"] == "failed" and state["error_code"] == "no_provider_registered"


def test_ai_request_refuses_an_outsider_and_an_anonymous_caller(api_client, document, item_id):
    path = f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-request"

    assert api_client().post(path, json={}).status_code == 401
    assert api_client(seed.users.create_user()).post(path, json={}).status_code == 403


def test_ai_request_with_a_malformed_body_is_refused(client, document, item_id):
    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-request",
                           json={"provider_id": ["not", "a", "string"]})

    assert response.status_code == 422


def test_ai_request_for_an_unknown_item_is_not_found(client, document, item_id):
    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id + 100}/answers/ai-request", json={})

    assert response.status_code == 404


def test_responder_hands_the_question_to_a_person(api_client, client, document, item_id, responder):
    response = api_client(token=responder["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/items/{item_id}/escalate",
        json={"reason": "Rounding changes what customers pay.", "policy_item": "money decisions"})

    assert response.status_code == 200
    assert response.json()["state"] == "user_decision" and response.json()["already"] is False
    state = responder_of(client, document["doc_id"])
    assert state["state"] == "user_decision" and state["error_code"] == "user_decision_required"
    assert "money decisions" in state["error_message"]
    qa = client.get(f"/api/v1/q/{document['doc_id']}").json()["qa"]
    assert qa["status"] == "pending" and qa["items"][0]["answers"] == []


def test_repeated_hand_off_by_the_same_responder_is_idempotent(api_client, document, item_id, responder):
    worker_client = api_client(token=responder["raw_token"])
    path = f"/api/v1/q/{document['doc_id']}/items/{item_id}/escalate"
    payload = {"reason": "Needs the finance owner.", "policy_item": "money decisions"}
    assert worker_client.post(path, json=payload).status_code == 200

    response = worker_client.post(path, json=payload)

    assert response.status_code == 200 and response.json()["already"] is True


def test_hand_off_without_a_policy_item_is_refused(api_client, client, document, item_id, responder):
    response = api_client(token=responder["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/items/{item_id}/escalate", json={"reason": "A person decides."})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "policy_item_required"
    assert responder_of(client, document["doc_id"])["state"] == "dispatched"


@pytest.mark.parametrize("payload", [{"reason": "  ", "policy_item": "x"}, {"policy_item": "x"}])
def test_hand_off_with_an_empty_reason_is_refused(api_client, document, item_id, responder, payload):
    response = api_client(token=responder["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/items/{item_id}/escalate", json=payload)

    assert response.status_code == 422


def test_hand_off_by_a_session_or_another_run_is_refused(api_client, client, document, item_id, responder, admin_user):
    path = f"/api/v1/q/{document['doc_id']}/items/{item_id}/escalate"
    payload = {"reason": "A person decides.", "policy_item": "money decisions"}
    other_run = seed.tokens.issue_worker_token(document, admin_user, ai_run_id="run-other")

    assert client.post(path, json=payload).status_code == 403
    assert api_client(token=other_run["raw_token"]).post(path, json=payload).status_code == 403
    assert api_client().post(path, json=payload).status_code == 401
    assert responder_of(client, document["doc_id"])["state"] == "dispatched"


def test_responder_answer_settles_the_item(api_client, client, document, item_id, responder):
    response = api_client(token=responder["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers", json={"body": "Round half up."})

    assert response.status_code == 200 and response.json()["status"] == "done"
    assert responder_of(client, document["doc_id"])["state"] == "answered"


def test_ai_request_on_an_archived_flow_is_refused(client, flow, document, item_id, admin_user):
    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-request", json={})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_archived"


def test_ai_request_with_a_provider_starts_a_run_that_claims_the_item(client, document, item_id, provider,
                                                                      ai_executor):
    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-request",
                           json={"provider_id": provider["id"]})

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["ok"] is True and body["item_id"] == item_id and body["run_id"]
    assert "raw_token" not in body
    finished(body["run_id"])
    assert [call["provider"]["id"] for call in ai_executor.calls] == [provider["id"]]
    assert f"/items/{item_id}/answers" in ai_executor.prompts[0]
    assert questions.responder(item_id)["responder_run_id"] == body["run_id"]


def test_ai_request_while_the_responder_runs_is_refused(client, document, item_id, provider, ai_executor):
    path = f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-request"
    ai_executor.hold()
    started = client.post(path, json={})
    assert started.status_code == 200, started.json()
    run_id = started.json()["run_id"]
    wait.until(lambda: ai_executor.calls, timeout=10)

    response = client.post(path, json={})
    ai_executor.release()

    assert response.status_code == 409
    assert response.json()["code"] == "question_responder_in_progress"
    assert response.json()["run_id"] == run_id
    finished(run_id)
    assert len(ai_executor.calls) == 1


def test_ai_request_for_an_item_answered_meanwhile_starts_no_run(client, document, item_id, provider, ai_executor):
    answered = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers", json={"body": "Round half up."})
    assert answered.status_code == 200

    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-request", json={})

    assert response.status_code == 409
    assert response.json()["code"] == "question_responder_claim_refused"
    assert ai_executor.calls == []
    assert questions.responder(item_id)["responder_state"] is None


def test_hand_off_on_an_archived_flow_is_refused(api_client, client, flow, document, item_id, responder, admin_user):
    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    response = api_client(token=responder["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/items/{item_id}/escalate",
        json={"reason": "A person decides.", "policy_item": "money decisions"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_archived"
    assert responder_of(client, document["doc_id"])["state"] == "dispatched"


def test_hand_off_with_corrupted_text_is_refused(api_client, client, document, item_id, responder):
    response = api_client(token=responder["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/items/{item_id}/escalate",
        json={"reason": "?? ???? ?????", "policy_item": "money decisions"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "encoding_corrupted"
    assert responder_of(client, document["doc_id"])["state"] == "dispatched"


@pytest.mark.parametrize("route", ["ai-mention", "ai-request"])
def test_hand_over_on_a_disposed_flow_is_refused(client, flow, document, item_id, route):
    assert process.dispose_group(flow["group_id"], "other", "Dropped plan")["status"] == "success"

    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/{route}", json={})

    assert response.status_code == 409
    assert response.json()["error_message"] == "Modification not allowed: the group has been disposed."
    assert responder_of(client, document["doc_id"]) is None


def test_hand_off_on_a_disposed_flow_is_refused(api_client, client, flow, document, item_id, responder):
    assert process.dispose_group(flow["group_id"], "other", "Dropped plan")["status"] == "success"

    response = api_client(token=responder["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/items/{item_id}/escalate",
        json={"reason": "A person decides.", "policy_item": "money decisions"})

    assert response.status_code == 409
    assert response.json()["error_message"] == "Modification not allowed: the group has been disposed."
    assert responder_of(client, document["doc_id"])["state"] == "dispatched"
