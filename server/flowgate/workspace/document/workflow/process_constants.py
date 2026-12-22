"""FlowGate — Type messages, bug template and group reason constants of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations


# ── Type → display-name mapping (locale-aware, DB-backed) ────────────────────
# Remove hardcoding: query the document_type_names table (T471)
# Use get_type_name(type_code, locale) or get_type_names_map(locale)

TYPE_ACTION_MESSAGES: dict[str, str] = {
    "R": "A requirements definition has been submitted.",
    "B": "A bug report has been submitted.",
    "Q": "A question has been submitted.",
    "A": "This is a response to the question.",
    "AR": "Approval request. Please review.",
    "DS": "The instruction document has been approved. Please begin work.",
    "D": "The design document has been submitted.",
    "DB": "The DB design document has been submitted.",
    "P": "The protocol document has been submitted.",
    "L": "The logic design document has been submitted.",
    "DC": "Design completion has been declared.",
    "N": "The instruction document has been approved. Please begin work.",
    "NR": "The investigation report has been submitted.",
    "T": "The instruction document has been approved. Please begin work.",
    "TR": "The task report has been submitted.",
    "V": "Review requested.",
    "VR": "The review report has been submitted.",
    "M": "The memo has been delivered.",
    "CH": "The conversation has been updated.",
    "AC": "Approved.",
    "RJ": "Rejected. Please check the reason.",
}

WORKFLOW_ROOT_TYPES = {"R", "B"}

# Locale-aware section headings for the default B (bug) template body.
# Previously these were hardcoded in Korean, so a B created under any locale
# always emitted Korean headings. Fallback order: requested locale → en → ko.
_BUG_TEMPLATE_SECTIONS: dict[str, list[str]] = {
    "ko": ["재현 절차", "기대 동작", "실제 동작", "환경 및 영향 범위"],
    "en": ["Steps to Reproduce", "Expected Behavior", "Actual Behavior", "Environment & Impact Scope"],
    "ja": ["再現手順", "期待する動作", "実際の動作", "環境および影響範囲"],
}


def _build_bug_template_body(locale: str = "en") -> str:
    """Build the default B template body with locale-aware section headings."""
    sections = (
        _BUG_TEMPLATE_SECTIONS.get(locale)
        or _BUG_TEMPLATE_SECTIONS.get((locale or "").split("-")[0])
        or _BUG_TEMPLATE_SECTIONS["en"]
    )
    lines: list[str] = []
    for idx, section in enumerate(sections):
        lines.append(f"## {section}")
        if idx < len(sections) - 1:
            lines.append("")
    return "\n".join(lines)


GROUP_ACTION_REASON_OPTIONS: list[dict[str, str]] = [
    {"value": "goal_completed", "label": "Goal achieved"},
    {"value": "scope_changed", "label": "Requirements/scope changed"},
    {"value": "duplicate_or_merged", "label": "Duplicate/merged"},
    {"value": "blocked_or_on_hold", "label": "On hold/blocked"},
    {"value": "other", "label": "Other"},
]
