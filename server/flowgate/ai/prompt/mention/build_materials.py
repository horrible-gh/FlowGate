"""``build_mention`` stages for the reference documents and the automated review feedback."""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.ai.prompt.mention.section_helpers import _section
from flowgate.ai.prompt.mention.build_context import _legacy_card_labels, _reference_doc_lines
from flowgate.ai.prompt.mention.build_mode import MentionMode

logger = logging.getLogger("flowgate.ai.prompt.mention.service")


def _reference_materials(
    *,
    mode: MentionMode,
    ref_doc_ids: Optional[list],
    parent_canonical_doc_id: str,
    parent_doc_id: str,
    group_id: str,
    raw_token: str,
    locale: str,
) -> tuple[str, list, list[str], str]:
    """Return the target document id, the reference ids, the Q&A lines and the section 3 body."""
    is_edit, base = mode.is_edit, mode.base
    # ── Section 3: reference documents ───────────────────────────────────────
    # Format: {dot-dash-path}: GET {url}  (use only the new format)
    s3_lines = []
    effective_ref_ids = list(ref_doc_ids or [])
    target_doc_id = parent_canonical_doc_id or parent_doc_id
    qa_lines: list[str] = []
    if is_edit and target_doc_id:
        effective_ref_ids.insert(0, target_doc_id)
        from flowgate.workspace.question import q as q_service
        from flowgate.flow.workflow.pipeline.prompt_copy import _append_qa_block

        try:
            effective_ref_ids.extend(q_service.qa_context_doc_ids(target_doc_id))
        except Exception:
            logger.warning("edit Q&A reference lookup failed for %s", target_doc_id, exc_info=True)
        _append_qa_block(qa_lines, target_doc_id, include_context=True)
    seen_ref_ids: set[str] = set()
    ref_card_labels = _legacy_card_labels(group_id, effective_ref_ids, locale)
    for doc_dot_dash_path in effective_ref_ids:
        if not doc_dot_dash_path or doc_dot_dash_path in seen_ref_ids:
            continue
        seen_ref_ids.add(doc_dot_dash_path)
        s3_lines.extend(_reference_doc_lines(doc_dot_dash_path, base, locale,
                                             ref_card_labels.get(doc_dot_dash_path)))
    s3_body = f"Note: All GET requests require an Authorization: Bearer {raw_token} header\n\n" + "\n".join(s3_lines)
    return target_doc_id, effective_ref_ids, qa_lines, s3_body


def _automated_review(*, mode: MentionMode, parent_revision_no: int, target_doc_id: str) -> str:
    """Return the automated review feedback section, or an empty string."""
    is_edit, current_review, base = mode.is_edit, mode.current_review, mode.base
    # ── Edit-only automated review feedback for the current document revision ──
    # Renamed from "Review feedback": header and lead line now say
    # AUTOMATED so a worker cannot mistake this for the human rejection section
    # above — the two feedback sources render as separate, adjacent sections and are
    # never merged into one body.
    review_section = ""
    if is_edit and current_review:
        findings = current_review.get("findings")
        if not isinstance(findings, list):
            findings = []
        review_lines = [
            "Automated AI review of this revision (not a human rejection):",
            f"Target revision: {current_review.get('revision_no', parent_revision_no)}",
            f"Verdict: {current_review.get('verdict', '')}",
        ]
        comment = current_review.get("comment")
        if comment:
            review_lines.extend(["", f"Overall comment: {comment}"])
        if findings:
            review_lines.extend(["", "Findings to address:"])
            for finding in findings:
                if not isinstance(finding, dict):
                    continue
                locus = str(finding.get("locus") or "Unspecified location")
                note = str(finding.get("note") or "")
                review_lines.append(f"- {locus}: {note}")
        if target_doc_id:
            review_lines.extend([
                "",
                f"Full review history: GET {base}/document/{target_doc_id}/reviews",
            ])
        review_section = _section("Automated review feedback", "\n".join(review_lines))

    # Recent documents are available via help, not rendered inline.
    # The list is now the `group_documents` help item, always visible in the index — a
    # worker never needs a pointer line for it. group_recent_docs stays accepted for caller compatibility but is no
    # longer rendered.
    return review_section
