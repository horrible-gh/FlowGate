"""Writes on a root an R <-> B conversion succeeded: every one answers 409 ``root_superseded`` and stores nothing."""
import pytest

from testkit import seed
from testkit.fakes.flow_card import (  # noqa: F401  (fixtures)
    before_guarded_save, card_flow, card_project, chat_runs, chat_session)
from testkit.seed import flow_card, flow_graph

OLD_BODY = "# Requirement\n\nThe body before the conversion.\n"
NEW_BODY = "# Requirement\n\nWritten after the conversion.\n"


def convert(client, doc, new_type="B"):
    return client.patch(f"/api/v1/documents/{doc['doc_id']}/root-type", json={"new_type": new_type})


def edit_request(doc, **fields):
    return {"action": "edit", "project": doc["project_id"], "module": doc["module"], "group_name": doc["group_id"],
            "doc_id": doc["doc_id"], "edit_reason": "user_comment", "content": NEW_BODY, **fields}


def review_request(doc, **fields):
    return {"action": "review", "project": doc["project_id"], "doc_id": doc["doc_id"], "verdict": "issues",
            "findings": [{"locus": "Body", "note": "The scope is not stated."}], "comment": "One gap.", **fields}


def register_review(reviewer, doc):
    """A review registered for real: the dry run gives the receipt, the submission carries it."""
    checked = reviewer.post("/api/v1/inbox", json=review_request(doc, dry_run=True))
    assert checked.status_code == 200, checked.text
    return reviewer.post("/api/v1/inbox", json=review_request(doc, receipt=checked.json()["receipt"]))


def stored(doc):
    """What a refused write must leave alone: the row (review state included), the body and the review rows."""
    from flowgate.workspace.document.repository import document_reviews

    return flow_card.document(doc["doc_id"]), flow_card.body_text(doc["doc_id"]), document_reviews.list_by_doc(doc["doc_id"])


def live_root(flow):
    (doc_id,) = flow_card.root_documents(flow)
    return doc_id


def assert_refused(response, old, live_doc_id):
    assert response.status_code == 409, response.text
    answer = response.json()
    assert (answer["error"], answer["doc_id"], answer["live_root_doc_id"]) == (
        "root_superseded", old["doc_id"], live_doc_id)
    assert answer["detail"]


def assert_save_refused(response, old, live_doc_id):
    """The same refusal in the envelope of the chat and Designer document routes."""
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert (error["code"], error["params"]) == (
        "root_superseded", {"doc_id": old["doc_id"], "live_root_doc_id": live_doc_id})


@pytest.fixture
def plain_root(card_flow, admin_user):
    """A filed requirement root no card shows, with a child document: its conversion is a succession."""
    root = flow_card.standalone_document(card_flow, admin_user, title="Requirement", type_code="R", body=OLD_BODY)
    seed.documents.create_document(card_flow, admin_user, type_code="N", seq=90, triggered_by=root["doc_id"])
    return root


@pytest.fixture(params=["outside_a_card", "on_a_card"])
def root(request, card_flow, admin_user, plain_root):
    """``plain_root``, once as it is and once shown by the requirement card of the Flow's draft."""
    if request.param == "on_a_card":
        flow_graph.save_draft(card_flow, admin_user, [flow_graph.root("r")])
        assert plain_root["doc_id"] in [row["doc_id"] for row in flow_card.stored_lines(card_flow)]
    return plain_root


@pytest.fixture
def worker(api_client, admin_user):
    """``worker(doc, scope)``: a client holding a token for ``doc``; take it before the conversion."""
    return lambda doc, scope: api_client(
        token=seed.tokens.issue_worker_token(doc, admin_user, action_scope=scope)["raw_token"])


@pytest.fixture
def converted(client, card_flow):
    """``converted(root)``: convert the root by succession; returns the live root's id."""
    def run(doc):
        response = convert(client, doc)
        assert response.status_code == 200, response.text
        live = live_root(card_flow)
        assert live != doc["doc_id"] and flow_card.document(doc["doc_id"])["superseded_by"] == live
        return live
    return run


@pytest.fixture
def chat_save(api_client, chat_session):
    """``chat_save(doc)``: a chat run in edit mode saves ``doc`` by its document id."""
    return lambda doc: api_client(token=chat_session("edit")["raw"]).post(
        f"/api/v2/chat/documents/{doc['doc_id']}/revisions",
        json={"expected_revision": doc["revision_no"], "content": NEW_BODY, "idempotency_key": "chat-1"})


@pytest.mark.parametrize("fields", [{}, {"expected_revision": 0}, {"dry_run": True}],
                         ids=["plain", "with_revision", "dry_run"])
def test_a_worker_edit_of_a_converted_root_is_refused(root, worker, converted, fields):
    editor = worker(root, "edit")
    live = converted(root)
    before = stored(root)

    response = editor.post("/api/v1/inbox", json=edit_request(root, **fields))

    assert_refused(response, root, live)
    assert stored(root) == before


def test_a_review_of_a_converted_root_is_refused(root, worker, converted):
    reviewer = worker(root, "review")
    preflight = reviewer.post("/api/v1/inbox", json=review_request(root, dry_run=True))
    assert preflight.status_code == 200, preflight.text
    live = converted(root)
    before = stored(root)

    checked = reviewer.post("/api/v1/inbox", json=review_request(root, dry_run=True))
    submitted = reviewer.post("/api/v1/inbox", json=review_request(root, receipt=preflight.json()["receipt"]))

    for response in (checked, submitted):
        assert_refused(response, root, live)
        assert response.json()["ok"] is False and response.json()["error_message"]
    assert stored(root) == before


def test_a_console_save_of_a_converted_root_is_refused(client, root, converted):
    live = converted(root)
    before = stored(root)

    by_path = client.patch(f"/api/v1/documents/{root['doc_id']}/content", json={"content": NEW_BODY})
    by_body = client.patch("/api/v1/documents/content", json={"doc_id": root["doc_id"], "content": NEW_BODY})
    imported = client.post("/api/v1/documents/import-url",
                           json={"doc_id": root["doc_id"], "url": "http://127.0.0.1:9/never-fetched"})

    for response in (by_path, by_body, imported):
        assert_refused(response, root, live)
    assert stored(root) == before


def test_a_designer_or_chat_save_of_a_converted_root_is_refused(client, root, converted, chat_save):
    live = converted(root)
    before = stored(root)

    designer = client.post(f"/api/v2/documents/{root['doc_id']}/revisions", json={
        "expected_revision": before[0]["revision_no"], "content": NEW_BODY, "idempotency_key": "doc-1"})
    chat = chat_save(root)

    for response in (designer, chat):
        assert_save_refused(response, root, live)
    assert stored(root) == before


def test_a_worker_edit_is_refused_when_the_conversion_commits_before_its_guard(root, card_flow, worker, converted,
                                                                               before_guarded_save):
    on_a_card = root["doc_id"] in [row["doc_id"] for row in flow_card.stored_lines(card_flow)]
    fields = {"expected_revision": root["revision_no"]} if on_a_card else {}      # only a card document takes it
    editor, seen = worker(root, "edit"), []
    before_guarded_save(lambda: seen.extend((converted(root), stored(root))))

    response = editor.post("/api/v1/inbox", json=edit_request(root, **fields))

    live, before = seen
    assert_refused(response, root, live)
    assert response.json()["ok"] is False and response.json()["error_message"]
    assert stored(root) == before


def test_a_chat_save_is_refused_when_the_conversion_commits_before_its_guard(root, converted, chat_save,
                                                                             before_guarded_save):
    seen = []
    before_guarded_save(lambda: seen.extend((converted(root), stored(root))))

    response = chat_save(root)

    live, before = seen
    assert_save_refused(response, root, live)
    assert stored(root) == before


def test_a_field_update_of_a_converted_root_is_refused(client, root, converted):
    """``meta`` holds the conversion mark: a field update could take the root out of every other refusal."""
    live = converted(root)
    before = stored(root)
    fields = {"title": "Renamed", "meta": "{}"}

    by_path = client.patch(f"/api/v1/documents/{root['doc_id']}", json=fields)
    by_body = client.patch("/api/v1/documents/update", json={"doc_id": root["doc_id"], **fields})

    for response in (by_path, by_body):
        assert_refused(response, root, live)
    assert stored(root) == before


@pytest.mark.parametrize("new_type", ["R", "B"], ids=["same_type", "other_type"])
def test_a_conversion_request_on_a_converted_root_is_refused(client, card_flow, plain_root, converted, new_type):
    live = converted(plain_root)
    before = stored(plain_root)

    response = convert(client, plain_root, new_type)

    assert_refused(response, plain_root, live)
    assert stored(plain_root) == before and live_root(card_flow) == live


def test_the_live_root_takes_the_writes_its_old_root_refuses(client, plain_root, worker, converted):
    live = flow_card.document(converted(plain_root))

    edited = worker(live, "edit").post("/api/v1/inbox", json=edit_request(live))
    reviewed = register_review(worker(live, "review"), live)
    renamed = client.patch(f"/api/v1/documents/{live['doc_id']}", json={"title": "Renamed"})

    assert [r.status_code for r in (edited, reviewed, renamed)] == [200, 201, 200], (
        edited.text, reviewed.text, renamed.text)
    row, body, reviews = stored(live)
    assert "Written after the conversion." in body and row["title"] == "Renamed"
    assert [review["verdict"] for review in reviews] == ["issues"]


def test_a_document_only_replaced_on_its_card_keeps_its_writes(client, card_flow, admin_user, plain_root, worker):
    """A card document replacement also fills ``superseded_by``; without the conversion mark nothing is refused."""
    from flowgate.workspace.document.repository import documents

    other = flow_card.standalone_document(card_flow, admin_user, title="Replacement", type_code="N")
    documents.update(plain_root["doc_id"], {"superseded_by": other["doc_id"]})

    reviewed = register_review(worker(plain_root, "review"), plain_root)
    edited = worker(plain_root, "edit").post("/api/v1/inbox", json=edit_request(plain_root))
    saved = client.patch(f"/api/v1/documents/{plain_root['doc_id']}/content", json={"content": OLD_BODY})
    renamed = client.patch(f"/api/v1/documents/{plain_root['doc_id']}", json={"title": "Renamed"})

    assert [r.status_code for r in (reviewed, edited, saved, renamed)] == [201, 200, 200, 200], (
        reviewed.text, edited.text, saved.text, renamed.text)
    row, body, reviews = stored(plain_root)
    assert "The body before the conversion." in body and row["title"] == "Renamed"
    assert [review["verdict"] for review in reviews] == ["issues"]


def test_a_document_only_replaced_on_its_card_is_judged_for_a_conversion_as_before(client, card_flow, admin_user,
                                                                                   plain_root):
    from flowgate.workspace.document.repository import documents

    other = flow_card.standalone_document(card_flow, admin_user, title="Replacement", type_code="N")
    documents.update(plain_root["doc_id"], {"superseded_by": other["doc_id"]})
    before = stored(plain_root)

    same, changed = convert(client, plain_root, "R"), convert(client, plain_root, "B")

    assert same.status_code == 200, same.text                       # its own type: nothing to do
    assert (changed.status_code, changed.json()["error"]) == (409, "root_superseded")
    assert stored(plain_root) == before
