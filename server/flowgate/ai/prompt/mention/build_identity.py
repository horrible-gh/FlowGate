"""``build_mention`` stages for the document information and the human rejection."""
from __future__ import annotations

from typing import Optional

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.ai.prompt.mention.section_helpers import _section
from flowgate.ai.prompt.mention.submit_copy import _PREDECESSOR_IDENTITY_WARNING_TEXT
from flowgate.ai.prompt.mention.review_rows import rejection_rules, review_printed
from flowgate.ai.prompt.mention.build_context import _legacy_card_labels
from flowgate.ai.prompt.mention.build_mode import MentionMode


def _document_information(
    *,
    mode: MentionMode,
    head_doc_type: Optional[str],
    head_doc_number: Optional[str],
    head_doc_title: Optional[str],
    head_canonical_doc_id: Optional[str],
    parent_type: str,
    parent_doc_number: str,
    parent_title: str,
    parent_canonical_doc_id: str,
    project: str,
    module: str,
    group: str,
    group_id: str,
    locale: str,
) -> tuple[str, str, str]:
    """Return the section 1 body, and the type and title of the document it shows."""
    is_edit = mode.is_edit
    # ── Section 1: document information ──────────────────────────────────────
    # Anchor at the step's predecessor (head_doc_*) when supplied for a new hand-off;
    # otherwise fall back to the sequence-owning parent (also the correct value for
    # the first step and for in-place edits). See the head_doc_* param docs above.
    if head_doc_type and not is_edit:
        s1_type = head_doc_type
        s1_doc_number = head_doc_number or parent_doc_number
        s1_title = head_doc_title if head_doc_title is not None else parent_title
    else:
        s1_type = parent_type
        s1_doc_number = parent_doc_number
        s1_title = parent_title
    if head_doc_type and not is_edit:
        s1_canonical_doc_id = head_canonical_doc_id or ""
    else:
        s1_canonical_doc_id = parent_canonical_doc_id or ""
    # The card holding this document, next to its doc_number, so the worker calls it by card (F11-2(Task A)
    # Instruction), not by the document number. No line when no numbered card holds it.
    s1_card_label = _legacy_card_labels(group_id, [s1_canonical_doc_id], locale).get(s1_canonical_doc_id)
    s1_body = (
        f"project: {project}\n"
        f"module: {module}\n"
        f"group: {group}\n"
        f"type: {s1_type}\n"
        f"type_detail: {get_type_name(s1_type, locale)}\n"
        f"doc_number: {s1_doc_number}\n"
        + (f"card: {s1_card_label}\n" if s1_card_label else "")
        + f"title: {s1_title}"
    )
    # workflow_decision_service imports mention_service, so importing its constant at
    # module load time creates a cycle before AUTO_REPORT_MAP has been defined.
    from flowgate.flow.workflow.decision.service import AUTO_REPORT_MAP

    if head_doc_type and not is_edit and s1_type.upper() in AUTO_REPORT_MAP.values():
        loc = template_provision.normalize_locale(locale)
        s1_body += f"\n{_PREDECESSOR_IDENTITY_WARNING_TEXT[loc]}"
    return s1_body, s1_type, s1_title


def _human_rejection(*, mode: MentionMode, edit_reason: str, rejection_target: Optional[dict]) -> tuple[str, str]:
    """Return the human rejection section and the rejection text it carries."""
    is_edit, review_row_id = mode.is_edit, mode.review_row_id
    # ── Edit-only human rejection feedback ──────────────────────
    # Rendered only for a rejection rework (action_scope="edit", edit_reason="rejected"),
    # from the SAME rejection_target object that fills the POST's rejection_id/review_id
    # below — the display here and the answered target can never name different
    # rejections. Malformed/absent history already surfaces as an empty
    # rejection_target (build_mention_from_token_rec), so no reason means no section,
    # never a failed mention. A rejection made from the review printed below adds no
    # section; one whose review is not printed gives that review's text here.
    human_rejection_section = ""
    rejection_text = ""
    if is_edit and edit_reason == "rejected" and rejection_target:
        if not review_printed(rejection_target, review_row_id):
            rejection_text = rejection_rules().rejection_reason(rejection_target)
        if rejection_text.strip():
            human_rejection_lines = [rejection_text]
            human_rejection_id = rejection_target.get("rejection_id")
            if isinstance(human_rejection_id, str) and human_rejection_id.strip():
                human_rejection_lines.extend(["", f"rejection_id: {human_rejection_id.strip()}"])
            human_rejection_section = _section(
                "Human rejection (latest)", "\n".join(human_rejection_lines)
            )
    return human_rejection_section, rejection_text
