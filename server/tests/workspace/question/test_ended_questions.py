"""Open questions that ended without an answer: those of a card that was started again leave the open-question list and
are marked in the document's Q&A tree; those of an archived Flow leave the list until it is restored."""
import pytest

from flowgate.flow.graph.store import run_store
from flowgate.workspace.project.repository import groups, module_archive
from flowgate.workspace.question.repository import ended_questions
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
def report(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="TR", title="Report")


@pytest.fixture
def next_report(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="TR", title="Next report")


@pytest.fixture
def cards(flow, admin_user, store, storage_root, document, report, next_report):
    """A Flow with a run; its card ``next`` was never opened. The three documents were there before its cards: a Flow
    with cards takes such a document through a card only."""
    return make_graph(flow, admin_user, store)


def open_items(client, flow):
    response = client.get(f"/api/v1/q?project_id={flow['project_id']}")
    assert response.status_code == 200, response.json()
    return {(item["doc_id"], item["seq"]) for item in response.json()["items"]}


def ended_marks(client, doc_id):
    return [item["ended"] for item in client.get(f"/api/v1/q/{doc_id}").json()["qa"]["items"]]


def test_a_question_of_an_earlier_attempt_ends_when_the_card_is_started_again(client, cards, admin_user, document):
    doc_id = document["doc_id"]
    attempts.opened(cards, "next", "att_1", ai_run_id="aiv_1")
    first, answered = [flow_graph.ai_question(doc_id, admin_user, "aiv_1", body)[0] for body in ("Port?", "Host?")]
    client.post(f"/api/v1/q/{doc_id}/items/{answered}/answers", json={"body": "db-1"})
    attempts.invalidated(cards, "att_1", "user_stop")
    assert open_items(client, cards.flow) == {(doc_id, 1)} and ended_marks(client, doc_id) == [False, False]

    attempts.opened(cards, "next", "att_2", ai_run_id="aiv_2")
    assert open_items(client, cards.flow) == set() and ended_marks(client, doc_id) == [True, False]

    flow_graph.ai_question(doc_id, admin_user, "aiv_2", "Which user?")
    assert open_items(client, cards.flow) == {(doc_id, 3)} and ended_marks(client, doc_id) == [True, False, False]

    attempts.invalidated(cards, "att_2", "user_stop")
    assert open_items(client, cards.flow) == {(doc_id, 3)}            # the first one does not come back
    assert client.post(f"/api/v1/q/{doc_id}/items/{first}/answers", json={"body": "9100"}).status_code == 200


def test_a_question_of_an_earlier_run_of_the_flow_ends_too(client, cards, admin_user, document):
    attempts.opened(cards, "next", "att_1", ai_run_id="aiv_1", run_id=attempts.earlier_run(cards))
    flow_graph.ai_question(document["doc_id"], admin_user, "aiv_1")
    attempts.invalidated(cards, "att_1", "stage_reopen")
    attempts.opened(cards, "next", "att_2", ai_run_id="aiv_2")

    assert open_items(client, cards.flow) == set() and ended_marks(client, document["doc_id"]) == [True]


@pytest.mark.parametrize("reason", run_store.KEPT_DOCUMENT_REASONS)
def test_a_question_on_a_document_the_new_attempt_took_over_stays_open(client, cards, admin_user, document, report,
                                                                       reason):
    attempts.opened(cards, "next", "att_1", ai_run_id="aiv_1")
    attempts.wrote(cards, "next", "att_1", report)
    for doc in (report, document):                                    # ``document`` is none of the card's
        flow_graph.ai_question(doc["doc_id"], admin_user, "aiv_1")
    questions.ask(report, admin_user, "Is the table complete?")
    attempts.invalidated(cards, "att_1", reason)
    attempts.opened(cards, "next", "att_2", ai_run_id="aiv_2")

    assert ended_questions.KEPT_DOCUMENT_REASONS == run_store.KEPT_DOCUMENT_REASONS
    assert open_items(client, cards.flow) == {(report["doc_id"], 1), (report["doc_id"], 2)}
    assert ended_marks(client, document["doc_id"]) == [True]


def test_a_persons_question_ends_with_the_report_that_left_the_card(client, cards, admin_user, document, report):
    attempts.opened(cards, "next", "att_1", ai_run_id="aiv_1")
    attempts.wrote(cards, "next", "att_1", report)
    questions.ask(report, admin_user, "Is the table complete?")
    questions.ask(document, admin_user, "Who reads this?")            # no attempt wrote it
    attempts.invalidated(cards, "att_1", "user_stop")
    assert open_items(client, cards.flow) == {(report["doc_id"], 1), (document["doc_id"], 1)}

    attempts.opened(cards, "next", "att_2", ai_run_id="aiv_2")
    assert open_items(client, cards.flow) == {(document["doc_id"], 1)}
    assert ended_marks(client, report["doc_id"]) == [True]

    attempts.wrote(cards, "next", "att_2", report)                    # the card's again
    assert open_items(client, cards.flow) == {(report["doc_id"], 1), (document["doc_id"], 1)}


def test_a_persons_question_stays_open_while_the_card_still_shows_the_earlier_report(client, cards, admin_user, report,
                                                                                     next_report):
    doc_id = report["doc_id"]
    attempts.opened(cards, "next", "att_1", ai_run_id="aiv_1")
    attempts.wrote(cards, "next", "att_1", report)
    attempts.bound(cards, "next", report)
    questions.ask(report, admin_user, "Is the table complete?")
    attempts.invalidated(cards, "att_1", "user_stop")
    attempts.opened(cards, "next", "att_2", ai_run_id="aiv_2")
    questions.ask(report, admin_user, "Is the second table complete?")   # asked while the new attempt is at work
    assert open_items(client, cards.flow) == {(doc_id, 1), (doc_id, 2)} and ended_marks(client, doc_id) == [False, False]

    attempts.wrote(cards, "next", "att_2", next_report)
    attempts.bound(cards, "next", next_report)
    assert open_items(client, cards.flow) == set() and ended_marks(client, doc_id) == [True, True]


def test_a_question_whose_ai_run_no_attempt_knows_stays_open(client, cards, admin_user, document, report):
    attempts.opened(cards, "next", "att_1", ai_run_id="aiv_1")
    attempts.wrote(cards, "next", "att_1", report)
    attempts.invalidated(cards, "att_1", "user_stop")
    attempts.opened(cards, "next", "att_2", ai_run_id="aiv_2")
    for doc in (document, report):                                    # the report left the card with its attempt
        flow_graph.ai_question(doc["doc_id"], admin_user, "aiv_conversation")

    assert open_items(client, cards.flow) == {(document["doc_id"], 1), (report["doc_id"], 1)}
    assert ended_marks(client, report["doc_id"]) == [False]


@pytest.mark.parametrize("set_archive", [
    lambda flow, on: groups.set_archive(flow["group_id"], on, None),
    lambda flow, on: module_archive.set_archive(flow["project_id"], flow.get("module") or "none", on, None),
], ids=["the Flow", "its module"])
def test_open_list_leaves_out_an_archived_flow_until_it_is_restored(client, admin_user, flow, document, set_archive):
    questions.ask(document, admin_user, "Which team signs off the rollout?")

    set_archive(flow, True)
    assert open_items(client, flow) == set() and ended_marks(client, document["doc_id"]) == [False]

    set_archive(flow, False)
    assert open_items(client, flow) == {(document["doc_id"], 1)}
