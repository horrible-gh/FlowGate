"""``build_mention``: the worker prompt of a new hand-off, an edit, a rework, a first write and the unmanned modes."""
import json

import pytest

from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.prompt.mention import service

BASE = "http://testserver/flowgate/api/v1"
NEW_SECTIONS = ["## Document information", "## Clarification guide", "## Instruction to include next document header",
                "## Reference documents", "## Artifact registration", "## Scratch directory", "## Reminder"]


def build(args, **over):
    return service.build_mention(**{**args, **over})


def edit(args, **over):
    return build(args, action_scope="edit", parent_revision_no=3, parent_content_state="readable", **over)


def section(text, header):
    """The body of one ``## header`` section (up to the next blank-line-and-heading)."""
    start = text.index(f"## {header}\n---\n") + len(f"## {header}\n---\n")
    end = text.find("\n\n## ", start)
    return text[start:] if end < 0 else text[start:end]


def test_new_mention_lists_its_sections_in_order(mention_args):
    text = build(mention_args, locale="en")

    positions = [text.index(header) for header in NEW_SECTIONS]

    assert positions == sorted(positions)
    assert terminal_prompt.task_kind(text) == "new"


def test_document_information_names_the_parent_document(mention_args):
    body = section(build(mention_args, locale="en"), "Document information")

    for line in (f"project: {mention_args['project']}", "module: none", f"group: {mention_args['group']}",
                 "type: T", "doc_number: T0004", "title: Approve the plan"):
        assert line in body.splitlines()
    assert any(line.startswith("type_detail: ") for line in body.splitlines())


@pytest.mark.parametrize("head_type,head_status,expected", [
    ("", "pending", "next_type: <Sequence undecided>"),
    ("TR", "in_progress", "next_type: <In progress: TR>"),
    ("TR", "pending", "next_type: TR"),
])
def test_next_type_follows_the_head_state(mention_args, head_type, head_status, expected):
    text = build(mention_args, head_type=head_type, head_status=head_status, locale="en")

    assert expected in section(text, "Instruction to include next document header").splitlines()


def test_next_header_is_one_fenced_block_that_targets_the_parent(mention_args):
    body = section(build(mention_args, locale="en"), "Instruction to include next document header")

    lines = body.splitlines()
    assert lines[0] == "```text" and lines[-1] == "```"
    assert "title: <Title here>" in lines and "target_id: T0004" in lines


def test_predecessor_override_changes_document_information_but_not_the_target(mention_args):
    text = build(mention_args, head_doc_type="T", head_doc_number="T0002", head_doc_title="Plan", locale="en")

    info = section(text, "Document information").splitlines()
    assert "doc_number: T0002" in info and "title: Plan" in info and "type: T" in info
    assert "target_id: T0004" in section(text, "Instruction to include next document header")


def test_report_predecessor_adds_one_identity_warning_line(mention_args):
    plain = section(build(mention_args, head_doc_type="T", head_doc_number="T0002", head_doc_title="Plan"),
                    "Document information")
    warned = section(build(mention_args, head_doc_type="TR", head_doc_number="TR0002", head_doc_title="Plan"),
                     "Document information")

    assert plain.splitlines()[-1] == "title: Plan"
    assert warned.splitlines()[-1] != "title: Plan" and len(warned.splitlines()) == len(plain.splitlines()) + 1


def test_reference_documents_carry_the_credential_and_each_link_once(mention_args):
    refs = ["flowgate.demo.0001.0001-N", "flowgate.demo.0001.0001-N", "flowgate.demo.0001.0002-T"]

    body = section(build(mention_args, ref_doc_ids=refs), "Reference documents")

    assert body.startswith("Note: All GET requests require an Authorization: Bearer tok-mention header")
    assert body.count("flowgate.demo.0001.0001-N: GET ") == 1
    assert f"flowgate.demo.0001.0002-T: GET {BASE}/document/flowgate.demo.0001.0002-T" in body


def test_new_artifact_registration_points_at_the_submit_help_and_names_changed_files_for_tr(mention_args):
    body = section(build(mention_args, locale="en"), "Artifact registration")

    assert body.startswith(f"Artifact registration: POST {BASE}/inbox\nAuthorization: Bearer tok-mention")
    assert f"{BASE}/help/items/submit/format" in body
    assert f"{BASE}/help/items/submit/changed_files" in body
    assert "change_summary" in body


def test_non_mutating_head_has_no_changed_files_pointer(mention_args):
    body = section(build(mention_args, head_type="N", locale="en"), "Artifact registration")

    assert "submit/changed_files" not in body


def test_scratch_section_names_the_scratch_variable_and_the_format_help(mention_args):
    body = section(build(mention_args, locale="en"), "Scratch directory")

    assert "FLOWGATE_SCRATCH" in body and f"{BASE}/help/items/submit/format" in body


def test_reminder_repeats_the_question_rule(mention_args):
    body = section(build(mention_args, locale="en"), "Reminder")

    assert body.startswith("Register necessary questions through Q; do not ask interactive questions.")
    assert f"{BASE}/help/items/question/register" in body


@pytest.mark.parametrize("head_type,header", [
    ("TS", "Test scenario authoring (TS)"),
    ("T", "Instruction authoring (T)"),
    ("N", "Instruction authoring (N)"),
])
def test_authoring_pointer_follows_the_step_type(mention_args, head_type, header):
    assert f"## {header}\n---\n" in build(mention_args, head_type=head_type, locale="en")


def test_other_step_types_get_no_authoring_pointer(mention_args):
    text = build(mention_args, head_type="TR", locale="en")

    assert "authoring (" not in text and "Test scenario authoring" not in text


@pytest.mark.parametrize("head_type", ["N", "NR"])
def test_investigation_types_are_told_to_report_findings_only(mention_args, head_type):
    body = section(build(mention_args, head_type=head_type, locale="en"), "Work scope")

    assert f"This is an investigation document ({head_type})." in body
    assert "Do NOT modify, create, or implement any source code or files." in body


def test_implementation_types_have_no_work_scope(mention_args):
    assert "## Work scope" not in build(mention_args, head_type="T", locale="en")


def test_edit_mention_revises_the_parent_in_place_and_pins_the_revision(mention_args):
    text = edit(mention_args, locale="en")
    canonical = mention_args["parent_canonical_doc_id"]

    body = section(text, "Revision instructions")
    assert f"Revise the existing document {canonical} in place." in body
    assert "Current revision: 3" in body and "Read the target document before editing." in body
    assert "doc_id=" + canonical + ", revision_no=3, content_state=readable" in body
    assert "## Instruction to include next document header" not in text
    assert terminal_prompt.task_kind(text) == "edit"


def test_edit_registration_is_a_complete_edit_context(mention_args):
    body = section(edit(mention_args, locale="en"), "Artifact registration")

    context = json.loads(body.split("Submission context (send complete document content):\n", 1)[1]
                         .split("\nInspect change_summary", 1)[0])
    assert context["action"] == "edit" and context["edit_reason"] == "user_comment"
    assert context["doc_id"] == mention_args["parent_canonical_doc_id"] and context["expected_revision"] == 3
    assert context["group_name"] == mention_args["group_id"] and "rejection_response" not in context
    assert "Inspect change_summary after a successful save; report refusals honestly." in body


def test_edit_without_a_known_content_state_sends_no_expected_revision(mention_args):
    text = build(mention_args, action_scope="edit", parent_revision_no=3, locale="en")

    assert "expected_revision" not in section(text, "Artifact registration")
    assert "content_state=" not in text


def test_edit_reads_the_target_document_and_then_review_feedback(mention_args):
    review = {"revision_no": 3, "verdict": "issues", "comment": "Too vague",
              "findings": [{"locus": "Intro", "note": "Add scope"}]}

    text = edit(mention_args, current_review=review, locale="en")

    body = section(text, "Automated review feedback")
    assert "Verdict: issues" in body and "Overall comment: Too vague" in body
    assert "- Intro: Add scope" in body
    assert f"GET {BASE}/document/{mention_args['parent_canonical_doc_id']}/reviews" in body
    assert "Read the target document and the review feedback below before editing." in text


def test_rejected_edit_answers_the_named_rejection(mention_args):
    target = {"reason": "Wrong scope", "rejection_id": "rej_01ABC", "review_id": 9}

    text = edit(mention_args, edit_reason="rejected", rejection_target=target, locale="en")

    assert section(text, "Human rejection (latest)") == "Wrong scope\n\nrejection_id: rej_01ABC"
    registration = section(text, "Artifact registration")
    assert '"edit_reason": "rejected"' in registration and '"rejection_id": "rej_01ABC"' in registration
    assert '"review_id": 9' in registration and '"rejection_response"' in registration
    assert terminal_prompt.task_kind(text) == "rework"


def test_rejected_edit_without_a_reason_has_no_human_section_but_still_asks_for_a_response(mention_args):
    text = edit(mention_args, edit_reason="rejected", rejection_target={}, locale="en")

    assert "## Human rejection (latest)" not in text
    assert '"rejection_response"' in section(text, "Artifact registration")
    assert '"rejection_id"' not in text


def test_rejected_edit_finds_the_review_row_id_itself_when_given_no_rejection_target(mention_args, add_review):
    add_review({"doc_id": mention_args["parent_canonical_doc_id"]}, revision_no=3, verdict="issues")
    review = {"revision_no": 3, "verdict": "issues", "findings": []}

    text = edit(mention_args, edit_reason="rejected", current_review=review, locale="en")

    assert '"review_id": ' in section(text, "Artifact registration")


def test_first_write_names_the_empty_document_and_keeps_its_header(mention_args):
    text = edit(mention_args, first_write=True, locale="en")

    body = section(text, "Writing instructions")
    assert "This document has no body yet: this is its first write, not a revision" in body
    assert "Keep the document's existing header (front matter) as it is" in body
    assert "## Revision instructions" not in text
    assert terminal_prompt.task_kind(text) == "first_write"


def test_first_write_of_a_work_report_asks_for_the_work_in_the_source_first(mention_args):
    text = edit(mention_args, first_write=True, parent_type="TR", locale="en")

    body = section(text, "Work instructions")
    assert body.index("Do the work of the instruction in the source first") < body.index("Then write the report")
    assert "Writing only the document does not complete the card" in body
    assert "need no source change, say so in the report" in body
    assert "This document has no body yet" in body and "existing header (front matter) as it is" in body
    assert "## Writing instructions" not in text and "## Revision instructions" not in text
    assert terminal_prompt.task_kind(text) == "first_work"


@pytest.mark.parametrize("parent_type", ["N", "NR", "T", "D"])
def test_first_write_of_any_other_document_asks_for_the_document_only(mention_args, parent_type):
    text = edit(mention_args, first_write=True, parent_type=parent_type, locale="en")

    assert "## Work instructions" not in text and "## Writing instructions" in text
    assert terminal_prompt.task_kind(text) == "first_write"


def test_spec_rewrite_requires_the_contract_declaration(mention_args):
    body = section(edit(mention_args, first_write=True, spec_rewrite=True, parent_type="TS", locale="en"),
                   "Writing instructions")

    assert "declare `test_contract_version: 2` in the header" in body
    assert "Write it as a specification TS" in body


def test_first_write_is_ignored_by_a_new_mention(mention_args):
    assert build(mention_args, first_write=True, locale="en") == build(mention_args, locale="en")


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_every_locale_keeps_the_machine_fields_in_english(mention_args, locale):
    text = build(mention_args, locale=locale)

    assert "\n## Document information\n---\nproject: " in "\n" + text
    assert f"Artifact registration: POST {BASE}/inbox" in text


def test_continuous_mention_replaces_the_question_guide_and_reminder_with_the_unmanned_block(mention_args):
    plain = build(mention_args, locale="en")
    unmanned = build(mention_args, continuous=True, locale="en")

    assert "## Continuous work\n---\n" in unmanned and "## Continuous work" not in plain
    assert section(unmanned, "Reminder") != section(plain, "Reminder")
    assert "## Artifact registration" in unmanned


def test_review_phase_registers_questions_and_never_creates_the_document(mention_args):
    canonical = mention_args["parent_canonical_doc_id"]

    text = build(mention_args, continuous=True, continuous_review_mode=True, locale="en")

    assert f"POST {BASE}/q/{canonical}/questions" in section(text, "Review phase (pre-flight Q registration)")
    assert "## Step under review (do NOT create it yet)" in text and "next_type: TR" in text
    assert "## Artifact registration" not in text and "## Instruction to include next document header" not in text
    assert section(text, "Reminder").startswith("⚠️ Review phase — do NOT create a new document.")
    assert terminal_prompt.task_kind(text) == "preflight"


def test_an_edit_ignores_the_unmanned_modes(mention_args):
    assert edit(mention_args, continuous=True, continuous_review_mode=True, locale="en") == edit(
        mention_args, locale="en")
