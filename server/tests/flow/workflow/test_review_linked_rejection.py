"""A rejection made from a review keeps the review's id and no copy of its text: what the rejection stores, what is read back
from the review, how often the rework prompt gives a finding, and how the rejections are counted."""
import json

import pytest

from flowgate.account.identity.tokens import routes as token_routes
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke.engine import review_reject
from flowgate.ai.prompt import invoke_mention, terminal_prompt
from flowgate.flow.card.documents import document_access
from flowgate.flow.card.settings.runtime import auto_approval
from flowgate.flow.workflow.pipeline import service
from flowgate.workspace.document.core import body_recovery
from flowgate.workspace.document.repository import documents
from testkit.seed import ai_prompt, flow_workflow
from testkit.seed import flow_workflow_history as history

BASE = "http://testserver/flowgate/api/v1"
COMMENT, LOCUS, NOTE = "The totals are wrong.", "billing/tax.py:10", "The tax rule is missing."
FINDINGS = json.dumps([{"locus": LOCUS, "note": NOTE}])


@pytest.fixture
def pending(flow, admin_user):
    """``pending(type_code)``: a document of the Flow that waits for its review."""
    return lambda type_code="N": flow_workflow.filed_document(
        flow, admin_user, type_code=type_code, doc_review_status="pending_review")


@pytest.fixture
def auto_reject(admin_user):
    """``auto_reject(document)``: an ``issues`` review of the document and the rejection the engine makes of it."""
    def reject(document, *, comment=COMMENT, findings=FINDINGS):
        revision = documents.get_by_id(document["doc_id"])["revision_no"] or 0
        review = ai_prompt.add_review(document, admin_user, revision_no=revision, comment=comment, findings=findings)
        rejected(document, review, admin_user)
        return review

    return reject


def rejected(document, review, user):
    slot = {"doc_id": document["doc_id"], "rejection_history": history.history_of(document)}
    result = review_reject._auto_reject(slot, review, {"issued_to": user["user_id"], "api_base_url": BASE})
    assert result == {"ok": True}


def rework_text(document, user, **over):
    """The rework prompt as the worker reads it (the builder's own record left out)."""
    issued = invoke_mention.issue_rework_request(
        doc_id=document["doc_id"], issued_to=user["user_id"], api_base_url=BASE, locale="en", **over)
    return terminal_prompt.split(issued["mention"])[0]


def edit_mention(document, user):
    """The edit mention of the document, before the rejection is added to it."""
    row = documents.get_by_id(document["doc_id"])
    issued = token_service.issue(project=row["project_id"], group_id=row["group_id"], action_scope="edit",
                                 doc_ref=row["doc_id"], issued_to=user["user_id"])
    return token_routes._build_mention_for_token(
        doc_ref=row["doc_id"], group_id=row["group_id"], project_id=row["project_id"], scratch_dir=issued["scratch_dir"],
        raw_token=issued["raw_token"], action_scope="edit", locale="en", api_base_url=BASE)


def with_rejection(base, document):
    """The text of ``base`` with the rejections the document has now."""
    return terminal_prompt.split(
        invoke_mention.compose_rework_mention(base, documents.get_by_id(document["doc_id"]), None))[0]


def counts(document):
    row = documents.get_by_id(document["doc_id"])
    reviews = document_access.review_counts([row["doc_id"]]).get(row["doc_id"], 0)
    return reviews, document_access.rejection_count(row), document_access.history_count(row, reviews)


# ── what the rejection stores ──

def test_an_automatic_rejection_names_its_review_and_stores_no_text(pending, auto_reject):
    document = pending()

    review = auto_reject(document)

    item, = history.history_of(document)
    assert item["reason"] == "" and item["review_id"] == review["id"] and item["rejection_id"]
    row = documents.get_by_id(document["doc_id"])
    assert row["rejection_reason"] is None and row["doc_review_status"] == "rejected"


def test_the_reason_of_an_earlier_person_does_not_stay_in_the_latest_reason(client, pending, auto_reject):
    document = pending()
    history.reject(client, document, "A person's reason")
    history.reopen(document)

    auto_reject(document)

    assert [item["reason"] for item in history.history_of(document)] == ["A person's reason", ""]
    assert documents.get_by_id(document["doc_id"])["rejection_reason"] is None


def test_a_review_without_a_row_id_keeps_its_text_in_the_rejection(pending, admin_user):
    document = pending()

    rejected(document, {"comment": COMMENT, "findings": FINDINGS}, admin_user)

    item, = history.history_of(document)
    assert "review_id" not in item and COMMENT in item["reason"] and f"- {LOCUS}: {NOTE}" in item["reason"]
    assert documents.get_by_id(document["doc_id"])["rejection_reason"] == item["reason"]


@pytest.mark.parametrize("review_id", [None, "", "abc", True, 0])
def test_a_rejection_that_names_no_review_needs_a_reason(pending, admin_user, review_id):
    document = pending()

    with pytest.raises(ValueError, match="Comment required"):
        service.transition_document_review(
            doc_id=document["doc_id"], action="reject", actor_user_id=admin_user["user_id"],
            user_permissions={"document.reject"}, review_id=review_id)

    assert history.history_of(document) == []


@pytest.mark.parametrize("comment", [None, "A written reason"])
@pytest.mark.parametrize("target", ["missing", "other_document"])
def test_only_a_review_of_the_document_stands_for_a_reason(pending, admin_user, target, comment):
    document = pending()
    review_id = 999999 if target == "missing" else ai_prompt.add_review(pending(), admin_user, comment=COMMENT)["id"]

    def reject():
        service.transition_document_review(
            doc_id=document["doc_id"], action="reject", actor_user_id=admin_user["user_id"],
            user_permissions={"document.reject"}, comment=comment, review_id=review_id)

    if comment is None:
        with pytest.raises(ValueError, match="Comment required"):
            reject()
        assert history.history_of(document) == []
        assert documents.get_by_id(document["doc_id"])["doc_review_status"] == "pending_review"
    else:
        reject()
        item, = history.history_of(document)
        assert item["reason"] == comment and "review_id" not in item


def test_one_review_is_rejected_once(pending, auto_reject, admin_user):
    document = pending()
    review = auto_reject(document)
    slot = {"doc_id": document["doc_id"], "rejection_history": history.history_of(document)}

    other = ai_prompt.add_review(document, admin_user, comment=COMMENT, findings=FINDINGS)

    assert review_reject._review_already_rejected(review, slot, BASE) is True
    assert review_reject._review_already_rejected(other, slot, BASE) is False


# ── what is read back ──

def test_the_last_rejection_is_read_from_the_review(pending, auto_reject):
    document = pending()
    auto_reject(document)

    assert auto_approval.last_rejection(document["doc_id"]) == f"{COMMENT}\n\n- {LOCUS}: {NOTE}"


def test_a_review_that_wrote_nothing_still_counts_as_a_last_rejection(pending, auto_reject):
    document = pending()
    auto_reject(document, comment=None, findings="[]")

    assert auto_approval.last_rejection(document["doc_id"])


@pytest.mark.parametrize("fields, expected", [
    ({"reason": "Copied text"}, f"{COMMENT}\n\n- {LOCUS}: {NOTE}"),
    ({"reason": "Corrected", "corrections": [{"previous_reason": ""}]}, "Corrected"),
    ({"reason": "Copied text", "review_id": 999999}, "Copied text"),
], ids=["copied", "corrected", "review_gone"])
def test_the_reason_of_an_item_follows_its_correction_then_its_review_then_its_text(pending, admin_user, fields, expected):
    review = ai_prompt.add_review(pending(), admin_user, comment=COMMENT, findings=FINDINGS)

    assert service.rejection_reason({"review_id": review["id"], **fields}) == expected


# ── the rework prompt ──

@pytest.mark.parametrize("type_code", ["N", "TS"])
@pytest.mark.parametrize("copied", ["", f"{COMMENT}\n- {LOCUS}: {NOTE}"], ids=["linked", "copied"])
@pytest.mark.parametrize("revision", [0, 1], ids=["review_printed", "review_of_an_older_revision"])
def test_the_rework_prompt_gives_a_finding_once(pending, auto_reject, admin_user, type_code, copied, revision):
    document = pending(type_code)
    review = auto_reject(document)
    item, = history.history_of(document)
    documents.update(document["doc_id"], {
        "revision_no": revision, "rejection_reason": copied or None,
        "rejection_history": json.dumps([{**item, "reason": copied}])})

    text = rework_text(document, admin_user, reject_reason=copied or None)

    assert text.count(NOTE) == 1 and text.count(COMMENT) == 1
    assert item["rejection_id"] in text and str(review["id"]) in text


@pytest.mark.parametrize("type_code", ["N", "TS"])
def test_a_review_filed_after_the_mention_does_not_repeat_the_printed_one(pending, auto_reject, admin_user, type_code):
    document = pending(type_code)
    auto_reject(document)
    base = edit_mention(document, admin_user)
    ai_prompt.add_review(document, admin_user, comment="A later comment")

    text = with_rejection(base, document)

    assert text.count(NOTE) == 1 and text.count(COMMENT) == 1 and "A later comment" not in text


@pytest.mark.parametrize("type_code", ["N", "TS"])
def test_a_rejection_made_after_the_mention_gives_its_own_review(pending, auto_reject, admin_user, type_code):
    document = pending(type_code)
    auto_reject(document)
    base = edit_mention(document, admin_user)
    history.reopen(document)
    auto_reject(document, comment="A later comment", findings="[]")

    text = with_rejection(base, document)

    assert text.count("A later comment") == 1 and text.count(NOTE) == 1 and text.count(COMMENT) == 1


@pytest.mark.parametrize("type_code", ["N", "TS"])
@pytest.mark.parametrize("revision", [0, 1], ids=["review_printed", "review_of_an_older_revision"])
def test_an_unsaved_reason_that_begins_like_the_review_is_given(pending, auto_reject, admin_user, type_code, revision):
    document = pending(type_code)
    auto_reject(document, comment="Fix tax and shipping", findings="[]")
    documents.update(document["doc_id"], {"revision_no": revision})

    text = rework_text(document, admin_user, reject_reason="Fix tax")

    assert text.splitlines().count("Fix tax") == 1 and text.count("Fix tax and shipping") == 1


@pytest.mark.parametrize("type_code", ["N", "TS"])
def test_the_prior_history_gives_the_text_of_an_earlier_review(client, pending, auto_reject, admin_user, type_code):
    document = pending(type_code)
    auto_reject(document)
    documents.update(document["doc_id"], {"revision_no": 1})
    history.reopen(document)
    history.reject(client, document, "A person's reason")

    text = rework_text(document, admin_user)

    assert "A person's reason" in text
    assert text.count(NOTE) == 1 and text.index("rejection history") < text.index(NOTE)


def test_a_corrected_reason_reaches_the_rework_next_to_its_review(client, pending, auto_reject, admin_user):
    document = pending()
    auto_reject(document)
    response = client.patch(f"/api/v1/documents/{document['doc_id']}/rejection_reason", json={"reason": "Only the tax rule"})
    assert response.status_code == 200, response.text

    text = rework_text(document, admin_user)

    assert "Only the tax rule" in text and text.count(NOTE) == 1


# ── the counts ──

def test_a_review_and_its_rejection_are_one_history_entry(client, pending, auto_reject):
    document = pending()
    auto_reject(document)
    assert counts(document) == (1, 1, 1)

    history.reopen(document)
    history.reject(client, document, "A person's reason")

    assert counts(document) == (1, 2, 2)
    assert body_recovery._rejections(documents.get_by_id(document["doc_id"])) == 2
