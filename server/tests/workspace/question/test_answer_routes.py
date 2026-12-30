"""Registering answers to question items, by document id and by slash path."""
import pytest

from flowgate.infra.events.event_types import EventType
from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from testkit import seed

@pytest.fixture
def flow(admin_user):
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="T", title="Migration instruction")


def ask(client, doc_id, body, options=()):
    response = client.post(f"/api/v1/q/{doc_id}/questions",
                           json={"questions": [{"body": body, "options": list(options)}]})
    assert response.status_code == 200, response.json()
    return response.json()["added_item_ids"][0]


def items_of(client, doc_id):
    return client.get(f"/api/v1/q/{doc_id}").json()["qa"]["items"]


def test_human_answer_closes_the_last_open_item(client, document, admin_user, event_sink):
    item_id = ask(client, document["doc_id"], "Should the migration keep the old column?")
    event_sink.subscribe(admin_user["user_id"])

    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers",
                           json={"body": "Keep it for one release."})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "done" and body["author_kind"] == "human" and body["answer_id"]
    answer = items_of(client, document["doc_id"])[0]["answers"][0]
    assert answer["body"] == "Keep it for one release."
    assert answer["author_id"] == admin_user["user_id"]
    assert answer["author_name"] == admin_user["username"]
    announced = [event for event in event_sink.drain() if event.event_type == EventType.QNA_ANSWER_REGISTERED]
    assert [(event.group_id, event.doc_id) for event in announced] == [(document["group_id"], document["doc_id"])]


def test_session_cannot_store_an_answer_as_the_ai(client, document):
    item_id = ask(client, document["doc_id"], "Is the feature flag still needed?")

    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers",
                           json={"body": "No.", "author_kind": "ai"})

    assert response.status_code == 200
    assert response.json()["author_kind"] == "human"


def test_picked_option_alone_becomes_the_answer_body(client, document):
    item_id = ask(client, document["doc_id"], "Which environment goes first?", ["staging", "production"])
    option = items_of(client, document["doc_id"])[0]["options"][0]

    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers",
                           json={"selected_option_ids": [option["id"]]})

    assert response.status_code == 200
    answer = items_of(client, document["doc_id"])[0]["answers"][0]
    assert answer["body"] == "staging" and answer["selected_options"] == [option["id"]]


@pytest.mark.parametrize("payload", [{"body": ""}, {"body": "x", "author_kind": "robot"}, {}])
def test_answer_with_an_invalid_body_is_refused(client, document, payload):
    item_id = ask(client, document["doc_id"], "What is the rollback plan?")

    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers", json=payload)

    assert response.status_code == 422


@pytest.mark.parametrize("selected", [["opt-x"], ["a", "b"]])
def test_answer_with_unusable_option_ids_is_refused(client, document, selected):
    item_id = ask(client, document["doc_id"], "Which queue drains first?", ["fast", "slow"])

    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers",
                           json={"body": "fast", "selected_option_ids": selected})

    assert response.status_code == 400
    assert items_of(client, document["doc_id"])[0]["answers"] == []


def test_answer_without_credentials_is_refused(api_client, client, document):
    item_id = ask(client, document["doc_id"], "Who approves the schema?")

    response = api_client().post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers",
                                 json={"body": "Me."})

    assert response.status_code == 401


def test_answer_without_document_create_permission_is_refused(api_client, client, document):
    item_id = ask(client, document["doc_id"], "Can the index build run online?")
    outsider = seed.users.create_user()

    response = api_client(outsider).post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers",
                                         json={"body": "Yes."})

    assert response.status_code == 403


def test_answer_to_a_document_without_questions_is_not_found(client, document):
    response = client.post(f"/api/v1/q/{document['doc_id']}/items/1/answers", json={"body": "?"})

    assert response.status_code == 404


def test_answer_to_an_item_of_another_document_is_not_found(client, flow, document, admin_user):
    other = seed.documents.create_document(flow, admin_user, type_code="N")
    foreign_item = ask(client, other["doc_id"], "Does the other report need a chart?")
    ask(client, document["doc_id"], "Does this one need a chart?")

    response = client.post(f"/api/v1/q/{document['doc_id']}/items/{foreign_item}/answers",
                           json={"body": "No."})

    assert response.status_code == 404


def test_worker_answer_is_stored_as_the_ai_with_its_run(api_client, client, document, admin_user):
    item_id = ask(client, document["doc_id"], "Which log level should the job use?")
    token = seed.tokens.issue_worker_token(document, admin_user, ai_run_id="run-answer")

    response = api_client(token=token["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers", json={"body": "INFO."})

    assert response.status_code == 200
    answer = items_of(client, document["doc_id"])[0]["answers"][0]
    assert answer["author_kind"] == "ai" and answer["author_id"] is None
    assert answer["author_provider"]["ai_run_id"] == "run-answer"


def test_ai_run_cannot_answer_its_own_question(api_client, client, document, admin_user):
    token = seed.tokens.issue_worker_token(document, admin_user, ai_run_id="run-self")
    worker_client = api_client(token=token["raw_token"])
    asked = worker_client.post(f"/api/v1/q/{document['doc_id']}/questions",
                               json={"questions": [{"body": "Can the report skip the appendix?"}]})
    assert asked.status_code == 200
    item_id = asked.json()["added_item_ids"][0]

    response = worker_client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers",
                                  json={"body": "Yes, skip it."})

    assert response.status_code == 403
    assert items_of(client, document["doc_id"])[0]["answers"] == []


def test_worker_answer_with_corrupted_text_is_refused(api_client, client, document, admin_user):
    item_id = ask(client, document["doc_id"], "Which locale is the default?")
    token = seed.tokens.issue_worker_token(document, admin_user)

    response = api_client(token=token["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers", json={"body": "??? ?????"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "encoding_corrupted"


def test_answer_by_path_registers_on_the_same_item(client, document):
    item_id = ask(client, document["doc_id"], "Should the cache be warmed after deploy?")

    project, module, seq, code = document["doc_id"].split(".")

    response = client.post(f"/api/v1/q/{project}/{module}/{seq}/{code}/items/{item_id}/answers",
                           json={"body": "Yes, warm it."})

    assert response.status_code == 200
    assert response.json()["doc_id"] == document["doc_id"] and response.json()["status"] == "done"
    assert items_of(client, document["doc_id"])[0]["answer_count"] == 1


def test_answer_by_path_refuses_an_outsider_and_an_anonymous_caller(api_client, client, document):
    item_id = ask(client, document["doc_id"], "Is a downtime notice needed?")
    project, module, seq, code = document["doc_id"].split(".")
    path = f"/api/v1/q/{project}/{module}/{seq}/{code}/items/{item_id}/answers"

    assert api_client().post(path, json={"body": "No."}).status_code == 401
    assert api_client(seed.users.create_user()).post(path, json={"body": "No."}).status_code == 403


def test_answer_by_path_with_a_non_canonical_id_is_refused(client):
    response = client.post("/api/v1/q/demo/none/abcd/0001-T/items/1/answers", json={"body": "x"})

    assert response.status_code == 404


def test_answer_by_path_with_an_empty_body_is_refused(client, document):
    item_id = ask(client, document["doc_id"], "Which port does the probe use?")

    project, module, seq, code = document["doc_id"].split(".")

    response = client.post(f"/api/v1/q/{project}/{module}/{seq}/{code}/items/{item_id}/answers",
                           json={"body": "  "})

    assert response.status_code == 422


@pytest.mark.parametrize("as_path", [False, True])
def test_answer_on_an_archived_flow_is_refused(client, flow, document, admin_user, as_path):
    item_id = ask(client, document["doc_id"], "Should the old index be dropped?")
    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])
    project, module, seq, code = document["doc_id"].split(".")
    target = f"{project}/{module}/{seq}/{code}" if as_path else document["doc_id"]

    response = client.post(f"/api/v1/q/{target}/items/{item_id}/answers", json={"body": "Yes."})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_archived"
    assert items_of(client, document["doc_id"])[0]["answers"] == []


def test_worker_answer_by_path_with_corrupted_text_is_refused(api_client, client, document, admin_user):
    item_id = ask(client, document["doc_id"], "Which timezone do the reports use?")
    token = seed.tokens.issue_worker_token(document, admin_user)
    project, module, seq, code = document["doc_id"].split(".")

    response = api_client(token=token["raw_token"]).post(
        f"/api/v1/q/{project}/{module}/{seq}/{code}/items/{item_id}/answers", json={"body": "??? ?????"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "encoding_corrupted"
    assert items_of(client, document["doc_id"])[0]["answers"] == []


@pytest.mark.parametrize("as_path", [False, True])
def test_answer_on_a_disposed_flow_is_refused(client, flow, document, as_path):
    item_id = ask(client, document["doc_id"], "Should the import keep running?")
    assert process.dispose_group(flow["group_id"], "other", "Dropped plan")["status"] == "success"
    project, module, seq, code = document["doc_id"].split(".")
    target = f"{project}/{module}/{seq}/{code}" if as_path else document["doc_id"]

    response = client.post(f"/api/v1/q/{target}/items/{item_id}/answers", json={"body": "No."})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_disposed"
    assert items_of(client, document["doc_id"])[0]["answers"] == []
