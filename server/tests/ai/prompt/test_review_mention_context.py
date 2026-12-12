"""Review feedback and rejection answers inside edit mentions, and the review-request mention."""

import pytest

from flowgate.ai.prompt.mention import service
from testkit.seed.ai_prompt import context, review_mention, section

BASE = "http://testserver/flowgate/api/v1"
TOKEN = "tok-review-context"
REVIEW_AT = "2026-01-01T00:00:00+09:00"


def edit(args, **over):
    """An edit of revision 3 of the Flow's document (the caller-side review bundle is passed as ``current_review``)."""
    return service.build_mention(**{**args, "action_scope": "edit", "parent_revision_no": 3,
                                    "parent_content_state": "readable", "locale": "en", **over})


def bundle(**over):
    return {"revision_no": 3, "verdict": "issues", "comment": "caller", "findings": [], **over}


def rework_from_token_record(token_rec, target_doc, history, **over):
    parent = dict(target_doc, revision_no=1, rejection_history=history)
    return service.build_mention_from_token_rec(
        token_rec, "", "", parent, BASE, raw_token=TOKEN, action_scope="edit", edit_reason="rejected",
        locale="en", **over)


# -- the answer a rejected edit owes -----------------------------------------------------------------------------

@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
def test_rejected_edit_states_the_required_response_in_every_locale(mention_args, locale):
    target = {"reason": "Add tests.", "rejection_id": "rej_1"}

    text = edit(mention_args, edit_reason="rejected", rejection_target=target, locale=locale)

    registration = section(text, "Artifact registration")
    assert "422" in registration and "`rejection_response`" in registration and "`content`" in registration
    assert "`rejection_id`/`review_id`" in registration
    assert context(text)["rejection_id"] == "rej_1" and "rejection_response" in context(text)


def test_ordinary_edit_has_no_notice_and_no_rejection_fields(mention_args):
    target = {"reason": "Add tests.", "rejection_id": "rej_1", "review_id": 5}

    text = edit(mention_args, edit_reason="user_comment", rejection_target=target)

    assert "422" not in section(text, "Artifact registration")
    assert not {"rejection_response", "rejection_id", "review_id"} & set(context(text))
    assert "## Human rejection (latest)" not in text


@pytest.mark.parametrize("reason", [None, "", "   ", 123])
def test_rejection_without_a_renderable_reason_asks_for_no_feedback_but_keeps_its_id(mention_args, reason):
    text = edit(mention_args, edit_reason="rejected", current_review=None,
                rejection_target={"rejection_id": "r1", "reason": reason})

    assert "## Human rejection (latest)" not in text and "review feedback below" not in text
    assert "Read the target document before editing." in text
    assert context(text)["rejection_id"] == "r1"


# -- which review row a rejected edit answers ---------------------------------------------------------------------

def test_stored_row_is_printed_and_named_together_not_the_stale_bundle(mention_args, document, add_review):
    add_review(document, revision_no=3, verdict="pass", comment="older row")
    newest = add_review(document, revision_no=3, verdict="issues", comment="stored row")

    text = edit(mention_args, edit_reason="rejected",
                current_review=bundle(verdict="pass", comment="stale display"))

    assert "Overall comment: stored row" in text and "Verdict: issues" in text
    assert "stale display" not in text and "older row" not in text
    assert context(text)["review_id"] == newest["id"]


@pytest.mark.parametrize("shown_at", [None, REVIEW_AT, "2025-12-31T00:00:00+09:00"])
def test_row_is_named_whatever_review_time_the_bundle_displayed(mention_args, document, add_review, shown_at):
    row = add_review(document, revision_no=3, comment="stored row")
    shown = bundle() if shown_at is None else bundle(reviewed_at=shown_at)

    text = edit(mention_args, edit_reason="rejected", current_review=shown)

    assert context(text)["review_id"] == row["id"]


@pytest.mark.parametrize("bad_id", [None, "", "   ", True, "abc", "244a", 3.5, -1, 0])
def test_an_id_that_cannot_be_a_row_id_is_replaced_by_the_stored_row(mention_args, document, add_review, bad_id):
    row = add_review(document, revision_no=3, comment="stored row")

    text = edit(mention_args, edit_reason="rejected", current_review=bundle(id=bad_id))

    assert context(text)["review_id"] == row["id"] and "Overall comment: stored row" in text


def test_an_id_the_caller_carries_outranks_the_stored_row(mention_args, document, add_review):
    add_review(document, revision_no=3, comment="stored row")

    text = edit(mention_args, edit_reason="rejected", current_review=bundle(id=9999))

    assert context(text)["review_id"] == 9999 and "Overall comment: caller" in text


def test_a_row_of_another_revision_is_not_answered_and_the_bundle_is_kept(mention_args, document, add_review):
    add_review(document, revision_no=2, comment="old revision")

    text = edit(mention_args, edit_reason="rejected", current_review=bundle())

    assert "review_id" not in context(text) and "rejection_response" in context(text)
    assert "Overall comment: caller" in text and "old revision" not in text


def test_document_without_any_review_row_still_gets_its_mention(mention_args):
    text = edit(mention_args, edit_reason="rejected", current_review=bundle())

    assert "review_id" not in context(text) and "rejection_response" in context(text)
    assert "## Automated review feedback" in text


def test_ordinary_edit_prints_the_bundle_without_asking_for_a_stored_row(mention_args, document, add_review):
    add_review(document, revision_no=3, comment="stored row")

    text = edit(mention_args, current_review=bundle())

    assert "Overall comment: caller" in text and "stored row" not in text
    assert "review_id" not in context(text)


# -- history items of the token-record builder ---------------------------------------------------------------------

def test_latest_manual_rejection_ignores_the_current_automatic_review_id(token_rec, target_doc):
    history = [{"rejection_id": "rej_auto", "review_id": 244}, {"rejection_id": "rej_manual"}]

    text = rework_from_token_record(token_rec, target_doc, history, current_review=bundle(id=244, revision_no=1))

    assert context(text)["rejection_id"] == "rej_manual" and "review_id" not in context(text)


def test_automatic_rejection_carries_both_ids_of_its_own_history_item(token_rec, target_doc):
    history = [{"rejection_id": "rej_auto", "review_id": 244}]

    text = rework_from_token_record(token_rec, target_doc, history, current_review=bundle(id=999, revision_no=1))

    assert context(text)["rejection_id"] == "rej_auto" and context(text)["review_id"] == 244


def test_human_rejection_and_automated_review_are_two_separate_sections(token_rec, target_doc):
    history = [{"rejection_id": "rej_manual", "reason": "Please add a rollback test."}]
    review = bundle(id=501, revision_no=1, comment="Automated notes.",
                    findings=[{"locus": "server/x.py:10", "note": "Missing guard."}])

    text = rework_from_token_record(token_rec, target_doc, history, current_review=review)

    human, automated = section(text, "Human rejection (latest)"), section(text, "Automated review feedback")
    assert text.index("## Human rejection (latest)") < text.index("## Automated review feedback")
    assert human == "Please add a rollback test.\n\nrejection_id: rej_manual"
    assert "Automated notes." in automated and "- server/x.py:10: Missing guard." in automated
    assert "rollback" not in automated and "Automated notes." not in human


def test_human_rejection_alone_still_asks_to_read_the_feedback(token_rec, target_doc):
    history = [{"rejection_id": "rej_manual", "reason": "Human-only reason."}]

    text = rework_from_token_record(token_rec, target_doc, history)

    assert "## Automated review feedback" not in text
    assert "Read the target document and the review feedback below before editing." in text
    assert context(text)["rejection_id"] == "rej_manual"


def test_automated_review_alone_renders_without_a_human_section(token_rec, target_doc):
    text = rework_from_token_record(token_rec, target_doc, [], current_review=bundle(id=501, revision_no=1))

    assert "## Automated review feedback" in text and "## Human rejection (latest)" not in text


# -- first write ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("first_write,present,absent", [
    (True, "## Writing instructions", "## Revision instructions"),
    (False, "## Revision instructions", "## Writing instructions"),
])
def test_token_record_builder_forwards_first_write(token_rec, target_doc, first_write, present, absent):
    parent = dict(target_doc, revision_no=0)

    text = service.build_mention_from_token_rec(
        token_rec, "T", "pending", parent, BASE, raw_token=TOKEN, action_scope="edit", first_write=first_write,
        locale="en")

    assert present in text and absent not in text


# -- the review-request mention ------------------------------------------------------------------------------------

def test_review_mention_is_not_a_hand_off_to_a_next_document(token_rec, target_doc):
    text = review_mention(token_rec, target_doc, TOKEN)

    for absent in ("next_type", "<Sequence undecided>", "## Instruction to include next document header",
                   '"action": "review"'):
        assert absent not in text
    assert f"{BASE}/help/items/submit/format" in section(text, "Review submission")


def test_review_mention_names_the_placeholder_not_the_server_scratch_path(token_rec, target_doc):
    token_rec = {**token_rec, "scratch_dir": "/srv/flowgate/work/tok_review_x"}

    text = review_mention(token_rec, target_doc, TOKEN)

    assert "/srv/flowgate/work/tok_review_x" not in text
    assert section(text, "Scratch directory").startswith("`{SCRATCH}` means this token's scratch directory.")


def test_review_mention_describes_the_document_under_review(token_rec, target_doc):
    text = review_mention(token_rec, target_doc, TOKEN)

    info = section(text, "Document information").splitlines()
    assert f"type: {target_doc['type_code']}" in info and f"title: {target_doc['title']}" in info
    assert f"{target_doc['doc_id']}: GET {BASE}/document/{target_doc['doc_id']}" in section(
        text, "Reference documents")
    assert f"Authorization: Bearer {TOKEN}" in section(text, "Reference documents")
