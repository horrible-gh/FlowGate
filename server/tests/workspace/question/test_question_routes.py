"""Registering questions on a document and reading its Q&A tree and the open-question list."""
import pytest

from flowgate.infra.events.event_types import EventType
from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups, projects
from testkit import questions, seed
from testkit.seed import flow_graph, question_attempts as attempts
from testkit.seed.graph_test_cards import make_graph


@pytest.fixture
def flow(admin_user):
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="T", title="Deploy instruction")


@pytest.fixture
def outsider(store):
    return seed.users.create_user()


@pytest.fixture
def put_on_card(admin_user, store, storage_root):
    """``put_on_card(flow, document)``: the Flow gets a run whose card ``work`` shows the document; returns its cards."""
    def put(flow, document):
        cards = make_graph(flow, admin_user, store)
        attempts.shown(cards, "work", result=document)
        return cards

    return put


@pytest.fixture
def carded(put_on_card, flow, document):
    """``document``, shown by a card of its Flow."""
    put_on_card(flow, document)
    return document


def open_numbers(client, flow):
    response = client.get(f"/api/v1/q?project_id={flow['project_id']}")
    assert response.status_code == 200, response.json()
    return [(item["doc_id"], item["seq"]) for item in response.json()["items"]]


def ask(client, doc_id, *bodies):
    response = client.post(f"/api/v1/q/{doc_id}/questions",
                           json={"questions": [{"body": body} for body in bodies]})
    assert response.status_code == 200, response.json()
    return response.json()


def test_human_question_creates_a_pending_container(client, document, admin_user):
    response = client.post(f"/api/v1/q/{document['doc_id']}/questions", json={"questions": [
        {"title": "Target branch", "body": "Which branch should the release merge into?",
         "options": ["main", {"label": "release", "requires": "new_attempt"}]}]})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "registered" and len(body["added_item_ids"]) == 1
    qa = client.get(f"/api/v1/q/{document['doc_id']}").json()["qa"]
    assert qa["status"] == "pending" and qa["created_by"] == admin_user["user_id"]
    item = qa["items"][0]
    assert item["asker_kind"] == "human" and item["answers"] == []
    assert [option["label"] for option in item["options"]] == ["main", "release"]
    assert item["options"][1]["requires"] == "new_attempt"


def test_questions_of_one_request_get_consecutive_numbers(client, document):
    first = ask(client, document["doc_id"], "Which database backs the staging site?")
    second = ask(client, document["doc_id"], "Who owns the nightly import job?",
                 "When does the maintenance window open?")

    assert second["status"] == "batch_processed" and len(second["added_item_ids"]) == 2
    items = client.get(f"/api/v1/q/{document['doc_id']}").json()["qa"]["items"]
    assert [item["seq"] for item in items] == [1, 2, 3]
    assert items[0]["id"] == first["added_item_ids"][0]


def test_add_question_without_credentials_is_refused(api_client, document):
    response = api_client().post(f"/api/v1/q/{document['doc_id']}/questions",
                                 json={"questions": [{"body": "Anything?"}]})

    assert response.status_code == 401


def test_add_question_without_document_create_permission_is_refused(api_client, client, outsider, document):
    response = api_client(outsider).post(f"/api/v1/q/{document['doc_id']}/questions",
                                         json={"questions": [{"body": "May I ask here?"}]})

    assert response.status_code == 403
    assert client.get(f"/api/v1/q/{document['doc_id']}").json()["qa"]["items"] == []


@pytest.mark.parametrize("payload", [
    {"questions": []},
    {"questions": [{"body": "   "}]},
    {"questions": [{"body": "Pick one", "options": [f"o{n}" for n in range(11)]}]},
    {"questions": [{"body": "Who?"}], "asker_kind": "robot"},
])
def test_add_question_with_an_invalid_body_is_refused(client, document, payload):
    response = client.post(f"/api/v1/q/{document['doc_id']}/questions", json=payload)

    assert response.status_code == 422


@pytest.mark.parametrize("options", [["same", "same"], ["   "], [{"label": "x", "requires": "rerun"}]])
def test_add_question_with_unusable_options_is_refused(client, document, options):
    response = client.post(f"/api/v1/q/{document['doc_id']}/questions",
                           json={"questions": [{"body": "Choose a target", "options": options}]})

    assert response.status_code == 400
    assert client.get(f"/api/v1/q/{document['doc_id']}").json()["qa"]["items"] == []


def test_add_question_on_a_missing_document_is_not_found(client, flow):
    response = client.post(f"/api/v1/q/{flow['group_id']}.0099-T/questions",
                           json={"questions": [{"body": "Is anyone there?"}]})

    assert response.status_code == 404


def test_conversation_document_takes_no_questions(client, flow, admin_user):
    chat = seed.conversations.create_conversation(flow, admin_user, title="Planning chat")

    response = client.post(f"/api/v1/q/{chat['doc_id']}/questions",
                           json={"questions": [{"body": "Should I ask here?"}]})

    assert response.status_code == 400
    assert "conversation" in response.json()["error_message"]


def test_archived_flow_takes_no_questions(client, flow, document, admin_user):
    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    response = client.post(f"/api/v1/q/{document['doc_id']}/questions",
                           json={"questions": [{"body": "Can this still change?"}]})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_archived"


def test_flow_with_cards_takes_questions_on_its_documents(client, flow, document, admin_user):
    cards = seed.cards.add_cards(flow, admin_user, ["Plan the release", "Ship the release"])
    assert len(cards) == 2

    asked = ask(client, document["doc_id"], "Which card owns the rollback plan?")

    items = client.get(f"/api/v1/q/{document['doc_id']}").json()["qa"]["items"]
    assert [item["id"] for item in items] == asked["added_item_ids"]


def test_disposed_flow_takes_no_questions(client, flow, document):
    assert process.dispose_group(flow["group_id"], "other", "Dropped plan")["status"] == "success"

    response = client.post(f"/api/v1/q/{document['doc_id']}/questions",
                           json={"questions": [{"body": "Is this still open?"}]})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_disposed"
    assert client.get(f"/api/v1/q/{document['doc_id']}").json()["qa"]["items"] == []


def test_worker_question_is_stored_as_the_ai_and_announced(api_client, document, admin_user, event_sink):
    token = seed.tokens.issue_worker_token(document, admin_user, ai_run_id="run-asker")
    event_sink.subscribe(admin_user["user_id"])

    response = api_client(token=token["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/questions",
        json={"questions": [{"title": "Scope", "body": "Does the cleanup include archived logs?"}],
              "asker_kind": "human"})

    assert response.status_code == 200
    item = api_client(admin_user).get(f"/api/v1/q/{document['doc_id']}").json()["qa"]["items"][0]
    assert item["asker_kind"] == "ai"
    assert item["asker_provider"]["ai_run_id"] == "run-asker"
    assert EventType.QNA_Q_REGISTERED in event_sink.types()


def test_human_question_is_announced_to_the_person_who_asked(client, document, admin_user, event_sink):
    event_sink.subscribe(admin_user["user_id"])

    ask(client, document["doc_id"], "Which release carries the fix?")

    announced = [event for event in event_sink.drain() if event.event_type == EventType.QNA_Q_REGISTERED]
    assert [(event.group_id, event.doc_id) for event in announced] == [(document["group_id"], document["doc_id"])]


def test_worker_token_for_another_document_is_refused(api_client, flow, document, admin_user):
    other = seed.documents.create_document(flow, admin_user, type_code="N")
    token = seed.tokens.issue_worker_token(other, admin_user)

    response = api_client(token=token["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/questions", json={"questions": [{"body": "Mine?"}]})

    assert response.status_code == 403


def test_worker_question_with_corrupted_text_is_refused(api_client, document, admin_user):
    token = seed.tokens.issue_worker_token(document, admin_user)

    response = api_client(token=token["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/questions", json={"questions": [{"body": "?? ???? ?????"}]})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "encoding_corrupted"
    assert api_client(admin_user).get(f"/api/v1/q/{document['doc_id']}").json()["qa"]["items"] == []


def test_detail_of_a_document_without_questions_is_empty(client, document):
    response = client.get(f"/api/v1/q/{document['doc_id']}")

    assert response.status_code == 200
    assert response.json()["qa"]["status"] is None and response.json()["qa"]["items"] == []


@pytest.mark.parametrize("as_path", [False, True])
def test_detail_refuses_an_outsider_and_an_anonymous_caller(api_client, outsider, document, as_path):
    project, module, seq, code = document["doc_id"].split(".")
    path = f"/api/v1/q/{project}/{module}/{seq}/{code}" if as_path else f"/api/v1/q/{document['doc_id']}"

    assert api_client().get(path).status_code == 401
    assert api_client(outsider).get(path).status_code == 403


def test_detail_of_a_missing_document_is_not_found(client, flow):
    # The access boundary resolves the document of {doc_id} before the route and answers first.
    response = client.get(f"/api/v1/q/{flow['group_id']}.0099-T")

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_detail_by_path_returns_the_same_tree(client, document):
    ask(client, document["doc_id"], "Which region hosts the backup bucket?")
    project, module, seq, code = document["doc_id"].split(".")

    response = client.get(f"/api/v1/q/{project}/{module}/{seq}/{code}")

    assert response.status_code == 200
    assert response.json()["qa"] == client.get(f"/api/v1/q/{document['doc_id']}").json()["qa"]


def test_detail_by_path_with_a_non_canonical_id_is_refused(client):
    response = client.get("/api/v1/q/demo/none/abcd/0001-T")

    assert response.status_code == 404


def test_detail_by_path_of_a_missing_document_is_not_found(client, flow):
    project, module, seq = flow["group_id"].split(".")

    response = client.get(f"/api/v1/q/{project}/{module}/{seq}/0099-T")

    assert response.status_code == 404


def test_open_list_shows_unanswered_items_of_the_project(client, flow, document, put_on_card):
    asked = ask(client, document["doc_id"], "Which team signs off the rollout?")
    other_flow = seed.flows.create_flow(seed.projects.create_project(client.user))
    elsewhere = seed.documents.create_document(other_flow, client.user, type_code="T")
    ask(client, elsewhere["doc_id"], "Is the other project frozen this week?")
    put_on_card(flow, document)
    put_on_card(other_flow, elsewhere)

    response = client.get(f"/api/v1/q?project_id={flow['project_id']}")

    assert response.status_code == 200
    items = response.json()["items"]
    assert [(item["doc_id"], item["seq"]) for item in items] == [(document["doc_id"], 1)]
    client.post(f"/api/v1/q/{document['doc_id']}/items/{asked['added_item_ids'][0]}/answers",
                json={"body": "Release management"})
    assert client.get(f"/api/v1/q?project_id={flow['project_id']}").json()["items"] == []


def test_open_list_leaves_out_a_question_until_a_card_shows_it(client, flow, document, admin_user, put_on_card):
    summary = f"/api/v1/projects/{flow['project_id']}/dashboard/summary"
    feed = f"/api/v1/projects/{flow['project_id']}/notifications"

    def counted():
        return (len(client.get(summary).json()["open_queries"]["items"]),
                client.get(feed).json()["open_questions"]["total"])

    ask(client, document["doc_id"], "Which folder keeps the logs?")
    assert open_numbers(client, flow) == [] and counted() == (0, 0)          # a Flow without cards

    other = seed.documents.create_document(flow, admin_user, type_code="T", title="On a card")
    questions.ask(other, admin_user, "Which port serves metrics?")
    cards = put_on_card(flow, other)
    assert open_numbers(client, flow) == [(other["doc_id"], 1)] and counted() == (1, 1)

    attempts.shown(cards, "next", instruction=document)
    assert set(open_numbers(client, flow)) == {(document["doc_id"], 1), (other["doc_id"], 1)} and counted() == (2, 2)


def test_open_list_shows_the_question_an_open_card_waits_for_wherever_it_hangs(client, flow, document, admin_user,
                                                                               put_on_card):
    other = seed.documents.create_document(flow, admin_user, type_code="T", title="On a card")
    cards = put_on_card(flow, other)
    attempts.opened(cards, "next", "att_1", ai_run_id="aiv_1")
    flow_graph.ai_question(document["doc_id"], admin_user, "aiv_1")
    questions.ask(document, admin_user, "Who reads this?")                   # no card waits for this one
    assert open_numbers(client, flow) == []

    cards.store._execute("UPDATE graph_node_runs SET status = 'open' WHERE run_id = ? AND node_key = ?",
                         [cards.run_id, cards.keys["next"]])
    assert open_numbers(client, flow) == [(document["doc_id"], 1)]


def test_open_list_gives_the_body_of_an_untitled_question_only(client, document, put_on_card, flow):
    registered = client.post(f"/api/v1/q/{document['doc_id']}/questions", json={"questions": [
        {"body": "Which team signs off the rollout?"},
        {"title": "Target branch", "body": "Which branch should the release merge into?"}]})
    assert registered.status_code == 200, registered.json()
    put_on_card(flow, document)

    response = client.get("/api/v1/q")

    assert response.status_code == 200
    items = {item["seq"]: item for item in response.json()["items"] if item["doc_id"] == document["doc_id"]}
    assert {seq: (item["title"], item["body"]) for seq, item in items.items()} == {
        1: (None, "Which team signs off the rollout?"), 2: ("Target branch", None)}


def test_open_list_without_a_project_covers_the_readable_projects_only(api_client, client, flow, document,
                                                                       put_on_card):
    hidden_project = seed.projects.create_project(client.user)
    hidden_flow = seed.flows.create_flow(hidden_project)
    hidden = seed.documents.create_document(hidden_flow, client.user, type_code="T")
    ask(client, document["doc_id"], "Which region hosts the backup?")
    ask(client, hidden["doc_id"], "Is the merger public yet?")
    put_on_card(flow, document)
    put_on_card(hidden_flow, hidden)
    reader = seed.users.create_user(project_roles=[{"project_id": flow["project_id"], "role_id": "role_viewer"}])

    readable = api_client(reader).get("/api/v1/q")
    everything = client.get("/api/v1/q")

    assert readable.status_code == 200 and everything.status_code == 200
    project_name = projects.get_by_id(flow["project_id"])["project_name"]
    assert [(item["doc_id"], item["project_id"], item["project_name"], item["flow_title"])
            for item in readable.json()["items"]] == [
        (document["doc_id"], flow["project_id"], project_name, flow["title"])]
    assert hidden_project["project_name"] not in [item["project_name"] for item in readable.json()["items"]]
    assert {item["doc_id"] for item in everything.json()["items"]} >= {document["doc_id"], hidden["doc_id"]}


def test_open_list_without_a_project_is_empty_for_a_person_without_any_role(api_client, outsider, carded, admin_user):
    questions.ask(carded, admin_user, "Who approves the budget?")

    response = api_client(outsider).get("/api/v1/q")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "items": []}


def test_open_list_refuses_an_outsider_and_an_anonymous_caller(api_client, outsider, flow):
    assert api_client().get("/api/v1/q").status_code == 401
    assert api_client(outsider).get(f"/api/v1/q?project_id={flow['project_id']}").status_code == 403
