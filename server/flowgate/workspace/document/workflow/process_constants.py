"""FlowGate — Type, action and next-action constants of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os
from typing import Any

from flowgate.infra import db
from flowgate.workspace.document.repository.document_type_labels import get_type_names_map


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

# InBox action mapping by type (P002 §8-7, plus revision-request support from D004 §3.1)
TYPE_ACTIONS: dict[str, list[str]] = {
    "Q": ["answer"],
    "AR": ["approve", "reject"],
    "DS": ["approve", "reject", "clipboard"],
    "N": ["approve", "reject", "clipboard"],
    "T": ["approve", "reject", "clipboard"],
    "D": ["review_request", "revision_request"],
    "P": ["review_request", "revision_request"],
    "L": ["review_request", "revision_request"],
    "DB": ["review_request", "revision_request"],
    "DC": ["approve", "reject", "review_request"],
    "NR": ["review_request", "revision_request", "approve", "reject"],
    "TR": ["review_request", "revision_request", "approve", "reject"],
    "VR": ["approve_batch", "reject_batch"],
    "M": [],
    "CH": [],  # : conversation — no review actions (non-gate, like M)
    # a work plan uses the EXISTING review lifecycle — no new states and
    # no plan-only review procedure. It is reviewable and approvable like a design sheet;
    # what the reviewer reads is a table instead of prose, which changes nothing here.
    "WP": ["review_request", "approve", "reject"],
}

# Types eligible for review requests
REVIEW_REQUEST_TYPES = {"D", "DB", "P", "L", "DC", "NR", "TR", "WP"}

# Types that can be approved/rejected
APPROVABLE_TYPES = {"AR", "DS", "N", "T", "DC", "VR", "TR", "NR", "WP"}

# Types eligible for revision requests (D004 §3.1)
REVISION_REQUEST_TYPES = {"D", "DB", "P", "L", "NR", "TR"}

# Type mapping for auto-generating result drafts in inbox after approval
AUTO_RESULT_DRAFT_TYPES = {"N": "NR", "T": "TR"}

# Targets collected for bulk VR transfer
VR_MIGRATION_TARGET_TYPES = {"D", "DB", "P", "L", "NR", "TR", "VR"}

PREFIX_SUFFIX_MAX = 99

LOCATION_LABELS: dict[str, str] = {
    "inbox": "InBox",
    "processed": "Processed",
    "outbox": "OutBox",
    "accept": "Accept",
    "reject": "Reject",
    "cancelled": "Cancelled",
    "missing": "File not found",
}

# Review scope — for parsing ## headings in NR/TR templates
_RULE_TEMPLATE_DIRS: list[str] = [
    os.path.join(db.STORAGE_DIR, "_rule", "templates"),
    os.path.normpath(os.path.join(db.STORAGE_DIR, "..", "_documents", "_rule", "templates")),
]

_REPORT_TEMPLATE_MAP: dict[str, str] = {
    "NR": "template_inv_report.md",
    "TR": "template_task_report.md",
}

# Next-step document type → template mapping (T014)
NEXT_TYPE_TEMPLATE_MAP: dict[str, str] = {
    "N": "template_investigation.md",
    "NR": "template_inv_report.md",
    "T": "template_mini_task.md",
    "TR": "template_task_report.md",
    "D": "template_design.md",
    "P": "template_protocol_design.md",
    "L": "template_logic.md",
}

# DC review preset
DC_REVIEW_PRESETS: list[dict[str, Any]] = [
    {"label": "Full review", "targets": ["D", "DB", "P", "L"]},
    {"label": "Exclude D", "targets": ["DB", "P", "L"]},
    {"label": "Focus on DB + L", "targets": ["DB", "L"]},
    {"label": "Quick review (D only)", "targets": ["D"]},
]

GROUP_ACTION_REASON_OPTIONS: list[dict[str, str]] = [
    {"value": "goal_completed", "label": "Goal achieved"},
    {"value": "scope_changed", "label": "Requirements/scope changed"},
    {"value": "duplicate_or_merged", "label": "Duplicate/merged"},
    {"value": "blocked_or_on_hold", "label": "On hold/blocked"},
    {"value": "other", "label": "Other"},
]
# AC (final approval) and DC (group discard) are file-less action records, not workflow
# step documents. Excluding them keeps current-stage/last-action computation honest
# (a discarded group must not show the dormant "Design Completed" DC stage label).
GROUP_HISTORY_EXCLUDED_TYPES: tuple[str, ...] = ("AC", "DC")
GROUP_HISTORY_EXCLUDED_STATUSES: tuple[str, ...] = ("cancelled",)
CANCEL_FOLLOWUP_ACTION_LABELS: dict[str, str] = {
    "resubmit": "Resubmit (re-register in InBox)",
    "discard": "Discard (move to cancelled)",
    "user_edit": "User edits directly (keep file)",
}

# Types for which cancellation is allowed in D005 (T035: cancellation only within D005 scope)
D005_CANCEL_TYPES: frozenset[str] = frozenset({
    "N", "T", "TR", "NR", "D", "DS", "R", "M", "P", "L",
})

# Next-step guidance label (T040) — dynamically generated from locale data (T471)
def _get_next_label(type_code: str, locale: str = "en") -> str:
    """Build the next-step guidance message with locale-aware type names."""
    type_name = get_type_names_map(locale).get(type_code, type_code)
    return f"{type_code} {type_name} document is required"

GROUP_NEXT_ACTION_FLOW: dict[str, tuple[str, ...]] = {
    "R": ("DS", "N", "T"),
    "DS": ("D", "P", "L", "DB", "DC"),
    "DC": ("N", "T"),
    "N": ("NR",),
    "T": ("TR",),
}

GROUP_NEXT_ACTION_STAGE_BY_TYPE: dict[str, str] = {
    "R": "R",
    "AR": "R",
    "DS": "DS",
    "D": "DS",
    "DB": "DS",
    "P": "DS",
    "L": "DS",
    "DC": "DC",
    "N": "N",
    "NR": "N",
    "T": "T",
    "TR": "T",
    "TV": "T",
    "TVR": "T",
}

GROUP_NEXT_ACTION_SOURCE_TYPES: dict[str, tuple[str, ...]] = {
    "R": ("R", "AR"),
    "DS": ("DS", "D", "DB", "P", "L"),
    "DC": ("DC",),
    "N": ("N", "NR"),
    "T": ("T", "TR", "TV", "TVR"),
}

# Canonical prefixes allowed to be exposed through the next_action path (T051)
_ALLOWED_PATH_PREFIXES: frozenset[str] = frozenset({
    "_rule", "accept", "inbox", "outbox", "reject",
})
