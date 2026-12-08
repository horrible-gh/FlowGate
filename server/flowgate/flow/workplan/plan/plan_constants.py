"""Thresholds, field orders, locale tables and the step schema (``step_contract``) of the work plan."""
from __future__ import annotations

import re

from flowgate.flow.workplan.plan import card_stages
from flowgate.workspace.document.core.constants import (
    STEP_NOTE_MAX_CHARS,
    WORK_PLAN_LOCKED_TYPES,
    WORK_PLAN_PAIR_MAP,
    WORK_PLAN_SHEET_TYPES,
)


# ── the earlier implementation thresholds — single source of truth ───────────────────────────
WP_VERSION_SUPPORTED = 2
COUNT_MIN = 0
COUNT_MAX = 20
STEPS_MAX = 100
# documents.constants is the sole source of truth for the one-line note
# cap. A separate 200 written here grew into three copies with the sequence's and the screen's.
NOTE_MAX_CHARS = STEP_NOTE_MAX_CHARS
PRE_INSTRUCTION_TEXT_MAX_CHARS = 20_000
PROVIDER_CANDIDATES_MAX = 50
ERRORS_REPORTED_MAX = 50

BINDING_ADVISORY = "advisory"
LOCKED_REASON_SERVER_ASSEMBLED = "server_assembled"

# a card's identity survives renumbering and revisions. A set's
# instruction and result share one value; single cards have their own. The ``retired:``
# prefix is reserved for sequence rows whose card no longer exists (O0 backfill), so a live
# card can never carry it and can never be matched to such a row.
CARD_ID_MAX_CHARS = 64
CARD_ID_RESERVED_PREFIX = "retired:"
CARD_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_#.:-]{0,63}$")
# Fields a step may omit. ``card_id`` is optional on the wire: a new card is sent without
# one and the server assigns it (assign_card_ids), and a legacy body without any card_id is
# filled with ``card_id = key`` in memory when read.
OPTIONAL_STEP_FIELDS = frozenset({"card_id", "instruction_mode"})


PROVIDER_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
# note_forbidden_chars: C0 controls plus DEL. Newlines and tabs are
# included on purpose — a one-line note never legitimately holds them, and
# silently replacing them would tell the AI its body was stored verbatim.
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
# Pre-instructions are multiline: CR/LF and tab are intentional, while the remaining
# C0 controls and DEL are never valid document text.
PRE_INSTRUCTION_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")

PAIR_ROLES = ("instruction", "result", "single")
ORIGINS = ("human", "ai_suggested", "system")

TOP_LEVEL_ORDER = (
    "wp_version",
    "card_stage_model",
    "binding",
    "counted_types",
    "quantities",
    "provider_candidates",
    "defaults",
    "steps",
)
STEP_FIELD_ORDER = (
    "key",
    "card_id",
    "type",
    "ordinal",
    "pair_key",
    "pair_role",
    "provider_id",
    "provider_display_name",
    "note",
    "review_count",
    "reviewer_provider_id",
    "reviewer_provider_display_name",
    "pre_instruction_text",
    "pre_instruction_attachment",
    "locked",
    "locked_reason",
    "origin",
    "instruction_mode",
)
CANDIDATE_FIELD_ORDER = ("provider_id", "display_name", "group_label")
DEFAULTS_FIELD_ORDER = ("provider_id", "note")
PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER = (
    "doc_id",
    "filename",
    "original_filename",
    "content_sha256",
)

LOCALES = ("ko", "en", "ja")
FALLBACK_LOCALE = "ko"

TITLE_TEMPLATES = {
    "ko": "작업계획 — 설계 {design_sheets}장 · 작업 {work_sets}세트",
    "en": "Work plan — {design_sheets} design sheet(s) · {work_sets} work set(s)",
    "ja": "作業計画 — 設計{design_sheets}枚 · 作業{work_sets}セット",
}
_TITLE_PREFIXES = {
    "ko": "작업계획 — ",
    "en": "Work plan — ",
    "ja": "作業計画 — ",
}

DOCUMENT_FILENAME = "document.json"
HELP_TEMPLATE_PATH = "/help/items/design_template/WP"

# locked_reason has exactly two legal values: unset, or the one reason the server ever
# assigns. A tuple (not a set) so step_contract() can publish it in a stable order.
LOCKED_REASON_VALUES = (None, LOCKED_REASON_SERVER_ASSEMBLED)


def step_contract() -> dict:
    """The canonical steps schema, as data.

    validate() and the design_template/WP help item must never carry two separately
    typed-out copies of the same field list / enums / pair map — that drift is exactly
    what the review reported. Both now read this function instead of restating the values.
    """
    return {
        "step_fields": list(STEP_FIELD_ORDER),
        "pair_roles": list(PAIR_ROLES),
        "origins": list(ORIGINS),
        "locked_reason_values": list(LOCKED_REASON_VALUES),
        "pair_map": dict(WORK_PLAN_PAIR_MAP),
        "single_types": list(WORK_PLAN_SHEET_TYPES),  # legacy v0.1 shape only
        "card_stage_model": {"value": "paired", "design_types": list(card_stages.DESIGN_TYPES),
                             "instruction_type": "DS", "instruction_key": "DS{design_type}#{ordinal}",
                             "roles": ["instruction", "result"], "shared_card_id": True,
                             "result_pre_instruction_types": list(card_stages.DESIGN_TYPES)},
        "locked_types": sorted(WORK_PLAN_LOCKED_TYPES),
        "review_count_choices": list(review_count_choices()),
        "pre_instruction_text_max_chars": PRE_INSTRUCTION_TEXT_MAX_CHARS,
        "pre_instruction_attachment_fields": list(PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER),
        "optional_step_fields": sorted(OPTIONAL_STEP_FIELDS),
        "card_id_max_chars": CARD_ID_MAX_CHARS,
        "card_id_reserved_prefix": CARD_ID_RESERVED_PREFIX,
    }


# ── Validation ──────────────────────────────────────────────────

def review_count_choices() -> tuple[int, ...]:
    """Current selectable review counts, in the UI/API display order."""

    from flowgate.ai.providers import execution_policy as ai_execution_policy_service

    values = ai_execution_policy_service.repeat_count_choices(allow_zero=True)
    return tuple(value for value in values if value != -1) + ((-1,) if -1 in values else ())


def review_count_absolute_max() -> int:
    from flowgate.ai.providers import execution_policy as ai_execution_policy_service

    return ai_execution_policy_service.REPEAT_COUNT_HARD_MAX
