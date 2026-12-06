"""The other worker mention builders: token-record hand-off, review, workflow decision, sequence edit, work plan fill."""
import json

import pytest

from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.prompt.mention import service
from testkit.seed.ai_prompt import (
    decision_mention, plan_mention, review_mention, section, sequence_mention, short_id)

BASE = "http://testserver/flowgate/api/v1"
TOKEN = "tok-builder"


# ── build_mention_from_token_rec ───────────────────────────────────────────────────────────────────────────────────

def test_token_record_hand_off_reads_flow_and_document_from_its_records(token_rec, target_doc, flow):
    text = service.build_mention_from_token_rec(token_rec, "T", "pending", target_doc, BASE, raw_token=TOKEN, locale="en")

    info = section(text, "Document information").splitlines()
    number = flow["group_id"].rsplit(".", 1)[1]
    assert f"project: {flow['project_id']}" in info and "module: none" in info and f"group: {number}" in info
    assert f"doc_number: {short_id(target_doc)}" in info and f"title: {target_doc['title']}" in info
    assert f"target_id: {short_id(target_doc)}" in section(text, "Instruction to include next document header")
    assert terminal_prompt.task_kind(text) == "new"


def test_token_record_hand_off_anchors_document_information_at_a_distinct_predecessor(token_rec, target_doc):
    predecessor = {"doc_id": "x.y.z.0001-T", "type_code": "T", "seq": 7, "title": "Previous step"}

    text = service.build_mention_from_token_rec(
        token_rec, "TR", "pending", target_doc, BASE, raw_token=TOKEN, locale="en", head_context_doc=predecessor)

    info = section(text, "Document information").splitlines()
    assert "doc_number: T0007" in info and "title: Previous step" in info
    assert f"target_id: {short_id(target_doc)}" in section(text, "Instruction to include next document header")


def test_token_record_hand_off_keeps_the_parent_when_the_predecessor_is_the_same_object(token_rec, target_doc):
    text = service.build_mention_from_token_rec(
        token_rec, "T", "pending", target_doc, BASE, raw_token=TOKEN, locale="en", head_context_doc=target_doc)

    assert f"title: {target_doc['title']}" in section(text, "Document information").splitlines()


def test_token_record_edit_pins_the_stored_revision(token_rec, target_doc):
    parent = dict(target_doc, revision_no=4)

    text = service.build_mention_from_token_rec(
        token_rec, "", "", parent, BASE, raw_token=TOKEN, action_scope="edit", locale="en")

    body = section(text, "Revision instructions")
    assert f"Revise the existing document {target_doc['doc_id']} in place." in body and "Current revision: 4" in body
    assert terminal_prompt.task_kind(text) == "edit"


@pytest.mark.parametrize("history", [
    [{"reason": "Older", "rejection_id": "rej_1"}, {"reason": "Wrong scope", "rejection_id": "rej_2", "review_id": 5}],
    json.dumps([{"reason": "Older", "rejection_id": "rej_1"},
                {"reason": "Wrong scope", "rejection_id": "rej_2", "review_id": 5}]),
])
def test_token_record_rework_answers_the_latest_history_item(token_rec, target_doc, history):
    parent = dict(target_doc, revision_no=1, rejection_history=history)

    text = service.build_mention_from_token_rec(
        token_rec, "", "", parent, BASE, raw_token=TOKEN, action_scope="edit", edit_reason="rejected", locale="en")

    assert section(text, "Human rejection (latest)") == "Wrong scope\n\nrejection_id: rej_2"
    registration = section(text, "Artifact registration")
    assert '"rejection_id": "rej_2"' in registration and '"review_id": 5' in registration
    assert "rej_1" not in text and terminal_prompt.task_kind(text) == "rework"


@pytest.mark.parametrize("history", ["{not json", [], ["not a dict"], None])
def test_token_record_rework_with_unusable_history_names_no_rejection(token_rec, target_doc, history):
    parent = dict(target_doc, revision_no=1, rejection_history=history)

    text = service.build_mention_from_token_rec(
        token_rec, "", "", parent, BASE, raw_token=TOKEN, action_scope="edit", edit_reason="rejected", locale="en")

    assert "## Human rejection (latest)" not in text
    assert '"rejection_response"' in section(text, "Artifact registration")
    assert '"rejection_id": "' not in text


# ── resolve_current_review_and_row_id ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,expected", [(5, 5), ("7", "7"), (True, None), ("abc", None), (" ", None), (0, None),
                                            (None, None)])
def test_only_a_positive_row_id_is_identifiable(value, expected):
    assert service.identifiable_review_row_id(value) == expected


def test_no_current_review_resolves_to_nothing():
    assert service.resolve_current_review_and_row_id(None, "doc", 1) == (None, None)
    assert service.resolve_current_review_and_row_id({}, "doc", 1) == (None, None)


def test_a_review_that_carries_its_row_id_is_returned_unchanged():
    review = {"id": 12, "verdict": "issues", "comment": "kept"}

    assert service.resolve_current_review_and_row_id(review, "doc", 1) == (review, 12)


def test_a_review_without_an_id_is_resolved_from_the_stored_row_of_that_revision(document, add_review):
    row = add_review(document, revision_no=2, verdict="issues", findings='[{"locus": "A", "note": "n"}]',
                     comment="stored")

    resolved, row_id = service.resolve_current_review_and_row_id(
        {"verdict": "pass", "comment": "stale display"}, document["doc_id"], 2)

    assert row_id == row["id"]
    assert resolved["comment"] == "stored" and resolved["verdict"] == "issues"
    assert resolved["findings"] == [{"locus": "A", "note": "n"}] and resolved["revision_no"] == 2


def test_the_newest_row_of_the_revision_is_the_one_named(document, add_review):
    add_review(document, revision_no=2, comment="first")
    second = add_review(document, revision_no=2, comment="second")

    resolved, row_id = service.resolve_current_review_and_row_id({"verdict": "issues"}, document["doc_id"], 2)

    assert row_id == second["id"] and resolved["comment"] == "second"


def test_a_row_of_another_revision_is_never_borrowed(document, add_review):
    add_review(document, revision_no=1)

    assert service.resolve_current_review_and_row_id({"verdict": "issues"}, document["doc_id"], 2) == (None, None)


def test_a_document_without_reviews_resolves_to_nothing(document):
    assert service.resolve_current_review_and_row_id({"verdict": "issues"}, document["doc_id"], 0) == (None, None)


# ── build_review_mention ───────────────────────────────────────────────────────────────────────────────────────────

def test_review_mention_asks_for_a_verdict_and_forbids_edits(token_rec, target_doc):
    text = review_mention(token_rec, target_doc, TOKEN)

    assert f"Review the target document ({target_doc['doc_id']})." in section(text, "Review instructions")
    assert "Do NOT modify the document" in section(text, "Review instructions")
    assert "## Instruction to include next document header" not in text
    assert terminal_prompt.task_kind(text) == "review"


def test_review_submission_is_the_inbox_address_with_the_credential(token_rec, target_doc):
    body = section(review_mention(token_rec, target_doc, TOKEN), "Review submission")

    assert body.startswith(f"Submit your review: POST {BASE}/inbox\nAuthorization: Bearer {TOKEN}")
    assert f"{BASE}/help/items/submit/format" in body


def test_review_verdict_guide_names_the_three_verdicts_and_the_question_cause(token_rec, target_doc):
    body = section(review_mention(token_rec, target_doc, TOKEN), "Verdict guide")

    for verdict in ("- pass   :", "- issues :", "- hold   :"):
        assert verdict in body
    assert '"cause": "question"' in body


def test_review_references_list_the_target_first_and_the_target_is_not_repeated(token_rec, target_doc):
    extra = "flowgate.demo.0001.0009-T"

    body = section(review_mention(token_rec, target_doc, TOKEN, ref_doc_ids=[target_doc["doc_id"], extra]),
                   "Reference documents")

    lines = [line for line in body.splitlines() if ": GET " in line and "Authorization" not in line]
    assert lines[0].endswith(f"{target_doc['doc_id']}: GET {BASE}/document/{target_doc['doc_id']}")
    assert sum(target_doc["doc_id"] in line for line in lines) == 1 and sum(extra in line for line in lines) == 1


# ── build_workflow_decision_mention ────────────────────────────────────────────────────────────────────────────────

def test_decision_mention_asks_for_a_sequence_and_submits_to_the_decide_route(token_rec, target_doc):
    text = decision_mention(token_rec, target_doc, TOKEN)

    assert f"Read and analyze the workflow-root document {target_doc['doc_id']}." in section(
        text, "Workflow decision instructions")
    assert f"POST {BASE}/workflow/decide\nAuthorization: Bearer {TOKEN}" in section(text, "Workflow decision submission")
    assert f"{target_doc['doc_id']}: GET {BASE}/document/{target_doc['doc_id']}" in section(text, "Reference documents")
    assert terminal_prompt.task_kind(text) == "workflow"


def test_decision_mention_of_an_unmanned_chain_tells_the_worker_to_continue(token_rec, target_doc):
    plain = decision_mention(token_rec, target_doc, TOKEN)
    unmanned = decision_mention(token_rec, target_doc, TOKEN, continuous=True)
    review = decision_mention(token_rec, target_doc, TOKEN, continuous=True, continuous_review_mode=True)

    assert "UNMANNED continuous run" not in plain
    assert "This is an UNMANNED continuous run started before the workflow was decided." in unmanned
    assert "PRE-FLIGHT REVIEW phase" in review and "UNMANNED continuous run started before" not in review


# ── build_sequence_edit_mention ────────────────────────────────────────────────────────────────────────────────────

def test_sequence_edit_splits_locked_from_pending_steps_by_status(token_rec, target_doc):
    items = [{"type": "N", "label": "Investigate", "status": "done"},
             {"type": "T", "label": "Implement", "status": "in_progress"},
             {"type": "TS", "label": "Specify", "status": "pending"}]

    body = section(sequence_mention(token_rec, target_doc, TOKEN, items), "Current sequence")

    locked, pending = body.split("Pending steps")
    assert "1. [N] Investigate" in locked and "2. [T] Implement" in locked and "[TS]" not in locked
    assert "1. [TS] Specify" in pending


def test_sequence_edit_trusts_the_protected_mark_over_the_status(token_rec, target_doc):
    items = [{"type": "TR", "label": "Report", "status": "pending", "protected": True},
             {"type": "T", "label": "Implement", "status": "pending", "protected": False}]

    locked, pending = section(sequence_mention(token_rec, target_doc, TOKEN, items), "Current sequence").split("Pending steps")

    assert "[TR] Report" in locked and "[T] Implement" in pending


def test_sequence_edit_of_an_empty_sequence_says_none_twice(token_rec, target_doc):
    body = section(sequence_mention(token_rec, target_doc, TOKEN), "Current sequence")

    assert body.count("  (none)") == 2 and "```json" not in body


def test_sequence_edit_returns_notes_and_providers_as_a_json_block_for_the_pending_tail(token_rec, target_doc):
    items = [{"type": "T", "label": "Implement", "status": "pending", "item_id": 3, "note": "Be brief",
              "provider_id": "aip_1", "provider_display_name": "Claude"}]

    body = section(sequence_mention(token_rec, target_doc, TOKEN, items), "Current sequence")

    assert "(item_id=3)" in body
    payload = json.loads(body.split("```json\n", 1)[1].split("\n```", 1)[0])
    assert payload == [{"item_id": 3, "type": "T", "label": "Implement", "note": "Be brief", "source_doc_id": None,
                        "source_revision_no": None, "provider_id": "aip_1", "provider_display_name": "Claude"}]


def test_sequence_edit_submits_a_patch_and_names_the_current_sequence_read(token_rec, target_doc):
    text = sequence_mention(token_rec, target_doc, TOKEN)

    assert f"Submit the sequence edit: PATCH {BASE}/workflow/sequence\nAuthorization: Bearer {TOKEN}" in text
    assert f"Current sequence: GET {BASE}/workflow/sequence?doc_id={target_doc['doc_id']}" in text
    assert f"The workflow for {target_doc['doc_id']} is already decided." in text
    assert terminal_prompt.task_kind(text) == "sequence"


# ── build_work_plan_fill_mention ───────────────────────────────────────────────────────────────────────────────────

def test_work_plan_fill_embeds_the_canonical_json_and_the_submission_address(token_rec, target_doc):
    body = {"steps": [{"key": "s1", "type": "T"}], "quantities": {"T": {"unit": "set"}}}

    text = plan_mention(token_rec, target_doc, TOKEN, body=body)

    assert f"- target_doc_id: {target_doc['doc_id']}" in text and f"- Authorization: Bearer {TOKEN}" in text
    embedded = text.split("```json\n", 1)[1].split("\n```", 1)[0]
    assert json.loads(embedded) == body
    assert f"POST http://testserver/flowgate/api/v1/inbox (action=edit, doc_id={target_doc['doc_id']})" in text
    assert terminal_prompt.task_kind(text) == "work_plan"


def test_work_plan_fill_lists_the_allowed_scope_as_bullets(token_rec, target_doc):
    scope = {"quantity_type_codes": ["T", "N"], "step_keys": ["s1"], "provider_ids": ["aip_unknown"]}

    text = plan_mention(token_rec, target_doc, TOKEN, scope=scope)

    assert "- T\n- N" in text and "- s1 · " in text and "- aip_unknown · " in text


def test_work_plan_fill_names_none_for_an_empty_scope(token_rec, target_doc):
    text = plan_mention(token_rec, target_doc, TOKEN, scope={})

    assert text.count("- (none)") == 3


@pytest.mark.parametrize("locale,title", [("en", "## Fill a bounded work-plan scope"),
                                          ("ko", "## 작업계획 범위 채우기"),
                                          ("ja", "## 作業計画の指定範囲を入力"),
                                          ("xx", "## 작업계획 범위 채우기")])
def test_work_plan_fill_follows_the_locale_with_korean_fallback(token_rec, target_doc, locale, title):
    assert title in plan_mention(token_rec, target_doc, TOKEN, locale=locale)


# ── build_mention: references and scope ────────────────────────────────────────────────────────────────────────────

def test_a_conversation_reference_is_inlined_next_to_its_link(mention_args, conversation):
    text = service.build_mention(**{**mention_args, "ref_doc_ids": [conversation["doc_id"]], "locale": "en"})

    body = section(text, "Reference documents")
    assert f"{conversation['doc_id']}: GET {BASE}/document/{conversation['doc_id']}" in body
    assert "--- turn " in body or "(this CH document has no turns yet)" in body


def test_a_work_plan_scope_is_read_only_for_a_work_plan_head(mention_args):
    scope = {"quantity_type_codes": ["T"], "step_keys": [], "provider_ids": []}

    def build(head_type, **extra):
        return service.build_mention(**{**mention_args, "head_type": head_type, "locale": "en", **extra})

    assert build("WP", work_plan_scope=scope) != build("WP")
    assert build("T", work_plan_scope=scope) == build("T")
