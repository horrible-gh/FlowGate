"""``build_mention`` stages for the task instructions, the work scope and the authoring guides."""
from __future__ import annotations

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.ai.prompt.mention.section_helpers import _INVESTIGATION_ONLY_TYPES, _section
from flowgate.ai.prompt.mention.submit_copy import _WORK_INSTRUCTION_LABEL, _authoring_guide_pointer_section
from flowgate.ai.prompt.mention.authoring_guides import _NT_AUTHORING_TYPES, _TS_AUTHORING_TYPES
from flowgate.ai.prompt.mention.build_mode import MentionMode


def _task_instructions(
    *,
    mode: MentionMode,
    first_write: bool,
    spec_rewrite: bool,
    parent_canonical_doc_id: str,
    parent_doc_id: str,
    parent_revision_no: int,
    head_type: str,
    project: str,
    module: str,
    group: str,
    locale: str,
    human_rejection_section: str,
) -> tuple[str, str]:
    """Return the header and body of section 2."""
    is_edit, first_work, redo = mode.is_edit, mode.first_work, mode.redo
    review_continuous, current_review = mode.review_continuous, mode.current_review
    next_type_value, snapshot_identity = mode.next_type_value, mode.snapshot_identity
    # ── Section 2: creation or in-place revision instructions ────────────────
    if is_edit and first_write and spec_rewrite:
        target_doc_id = parent_canonical_doc_id or parent_doc_id
        s2_header = "Writing instructions"
        s2_body = (
            f"Rewrite the content of the existing document {target_doc_id} in place.\n"
            "This document already has a body, but it is not a test specification this card can approve and run "
            "(a description, or a scenario in the legacy executable form). Read it, then replace the whole body: "
            "this is not a revision and there is no review feedback.\n"
            "Write it as a specification TS: declare `test_contract_version: 2` in the header (front matter) -- add "
            "it when it is missing; this is required and is not a header change to avoid -- and keep the other "
            "header fields as they are. Write the specification section with one or more `### TC-001: <title>` "
            "cases as the TS authoring guide describes.\n"
            "A body in the legacy grammar (a `## Test Cases` section with `cmd` lines, no "
            "`test_contract_version: 2`) is refused for a test card's scenario.\n"
            "Submit the complete document content."
        )
    elif first_work:
        target_doc_id = parent_canonical_doc_id or parent_doc_id
        s2_header = "Work instructions"
        s2_body = (
            "Do the work of the instruction in the source first. Writing only the document does not complete the "
            "card.\n"
            "When the work turns out to need no source change, say so in the report and give the evidence.\n"
            f"Then write the report, from the result of this work, into the existing document {target_doc_id}.\n"
            "This document has no body yet: this is its first write, not a revision, "
            "and there is no review feedback.\n"
            "Keep the document's existing header (front matter) as it is; there is no "
            "next-document header to add.\n"
            "Submit the complete document content."
        )
    elif is_edit and first_write:
        target_doc_id = parent_canonical_doc_id or parent_doc_id
        s2_header = "Writing instructions"
        s2_body = (
            f"Write the content of the existing document {target_doc_id} in place.\n"
            "This document has no body yet: this is its first write, not a revision, "
            "and there is no review feedback.\n"
            "Keep the document's existing header (front matter) as it is; there is no "
            "next-document header to add.\n"
            "Submit the complete document content."
        )
    elif redo:
        target_doc_id = parent_canonical_doc_id or parent_doc_id
        s2_header = "Work instructions"
        s2_body = (
            "This card's earlier work was taken back and is not in the source any more.\n"
            "Do the work of the instruction in the source again. Changing only the document does not complete the "
            "card.\n"
            f"Then write the report anew, from the result of this work, into the existing document {target_doc_id}.\n"
            f"Current revision: {parent_revision_no}\n"
            "The text now in the document reports the work that was taken back: never take it as the state of the "
            "source.\n"
            "Preserve the document identity and submit the complete document content."
        )
    elif is_edit:
        target_doc_id = parent_canonical_doc_id or parent_doc_id
        s2_header = "Revision instructions"
        s2_body = (
            f"Revise the existing document {target_doc_id} in place.\n"
            f"Current revision: {parent_revision_no}\n"
            + ("Read the target document and the review feedback below before editing.\n"
               if current_review or human_rejection_section else "Read the target document before editing.\n")
            + "Preserve the document identity and submit the complete revised content."
        )
    elif review_continuous:
        # Review phase: show WHICH step would be produced (so the worker can scrutinise it)
        # but make clear it must NOT be created yet — this is Q-gathering, not creation.
        s2_header = "Step under review (do NOT create it yet)"
        next_type_detail = f"next_type_detail: {get_type_name(head_type, locale)}\n" if head_type else ""
        s2_body = (
            "The next step that the unmanned run WOULD produce after the go is shown below. "
            "In this review phase, do NOT create it — only review it and register any Q.\n"
            "\n"
            f"next_type: {next_type_value}\n"
            f"{next_type_detail}"
            f"target_id: {parent_doc_id}"
        )
    else:
        s2_header = "Instruction to include next document header"
        next_type_detail = f"next_type_detail: {get_type_name(head_type, locale)}\n" if head_type else ""
        # task 2.5: fence the 7-field block so downstream Markdown viewers
        # (MdViewer and any other renderer of this mention) preserve its line
        # breaks as-is instead of collapsing them as soft line breaks inside a
        # normal paragraph (the earlier change display bug the requirement reported). Only
        # the wrapper is new -- the inner LF-per-field values are unchanged.
        s2_body = (
            "```text\n"
            f"next_type: {next_type_value}\n"
            f"{next_type_detail}"
            f"project: {project}\n"
            f"module: {module}\n"
            f"group: {group}\n"
            "title: <Title here>\n"
            f"target_id: {parent_doc_id}\n"
            "```"
        )

    if snapshot_identity is not None:
        s2_body += "\n" + snapshot_identity + "\nUse this document revision as expected_revision; read again if the body is unreadable."
    return s2_header, s2_body


def _scope_and_authoring(*, mode: MentionMode, locale: str) -> tuple[str, str, str]:
    """Return the work scope, TS authoring and N/T authoring sections; each is empty when it does not apply."""
    scope_type, base = mode.scope_type, mode.base
    # ── Work scope guard ──────────────
    # When the worker is asked to produce (or revise) an investigation document
    # (N investigation-instruction / NR investigation-report), state that the task is investigation-only.
    # This prevents workers from implementing code while writing a report —
    # implementation is carried out separately in a T (work-instruction) document.
    scope_section = ""
    if scope_type in _INVESTIGATION_ONLY_TYPES:
        scope_section = _section(
            "Work scope",
            f"This is an investigation document ({scope_type}). Investigate and report "
            "findings ONLY.\n"
            "Do NOT modify, create, or implement any source code or files. Implementation "
            "is performed\n"
            "separately in a T "
            f"({_WORK_INSTRUCTION_LABEL[template_provision.normalize_locale(locale)]}) "
            "document.",
        )

    # ── TS authoring guidance ────────────────────────────────────────────────
    # A worker whose head/target is a TS must be told to fetch the 3-section case-block
    # grammar before writing one. The mention carries
    # only the pointer — the full grammar lives behind the authoring_guide help item.
    ts_authoring_section = ""
    if scope_type in _TS_AUTHORING_TYPES:
        ts_authoring_section = _authoring_guide_pointer_section(
            "Test scenario authoring (TS)", "TS", locale, base
        )

    # ── N/T instruction authoring guidance ────
    # Only reached when the run chose ai_direct: in auto_approved mode N/T are
    # auto-completed server-side and never arrive here as a worker mention.
    # Pointer only, same reduction as TS above.
    nt_authoring_section = ""
    if scope_type in _NT_AUTHORING_TYPES:
        nt_authoring_section = _authoring_guide_pointer_section(
            f"Instruction authoring ({scope_type})", scope_type, locale, base
        )
    return scope_section, ts_authoring_section, nt_authoring_section
