"""Card materials of the compact card mention: material headers, review materials, task names and start-time
materials.

Moved out of ``service`` unchanged; ``service`` still exports every name defined here.
"""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt

from flowgate.ai.prompt.mention.section_helpers import _section


_CARD_MATERIAL_HEADERS = {
    "ko": ("반려 사유", "검수 내용"),
    "en": ("Rejection reason", "Review findings"),
    "ja": ("差し戻し理由", "レビュー内容"),
}


def _card_review_materials(rejection_target, review, qa_lines, edit_reason):
    reason = (rejection_target or {}).get("reason") if edit_reason == "rejected" else None
    review_lines = []
    if review:
        if review.get("comment"):
            review_lines.append(str(review["comment"]))
        findings = review.get("findings")
        for finding in findings if isinstance(findings, list) else ():
            if isinstance(finding, dict):
                review_lines.append(f"- {finding.get('locus') or ''} {finding.get('note') or ''}".strip())
    return reason, "\n".join(review_lines), "\n".join(qa_lines).strip()


def _first_card_names(flow_id, locale, action):
    from flowgate.flow.graph.ports import first_names_hooks

    request = first_names_hooks.title_request(flow_id, locale, action)
    heading = {"ko": "작업 이름", "en": "Task names", "ja": "作業名"}[locale]
    return _section(heading, request) if request else ""


def add_card_materials(task, materials):
    """Keep start-time material in the template values used by provider finalization."""
    from flowgate.ai.prompt.blocks.mention import render_body

    data = task["mention"]
    data["values"]["materials"] = "\n\n".join(filter(None, (materials, data["values"].get("materials"))))
    text = render_body(data["template"], data["spec"], data["values"], data["routes"])
    return terminal_prompt._with_spec(text, task)
