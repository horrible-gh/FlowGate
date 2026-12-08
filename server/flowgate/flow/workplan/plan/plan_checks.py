"""Shape checks of the parts of a work plan body (v1 upgrade, notes, candidates, defaults, structure)."""
from __future__ import annotations

import unicodedata
from typing import Any, Iterable, Optional

from flowgate.flow.workplan.plan.plan_constants import (
    CANDIDATE_FIELD_ORDER, CARD_ID_MAX_CHARS, CARD_ID_PATTERN, CARD_ID_RESERVED_PREFIX, CONTROL_CHARS,
    DEFAULTS_FIELD_ORDER, NOTE_MAX_CHARS, PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER,
    PRE_INSTRUCTION_CONTROL_CHARS, PRE_INSTRUCTION_TEXT_MAX_CHARS, PROVIDER_CANDIDATES_MAX,
    PROVIDER_ID_PATTERN, SHA256_PATTERN,
)
from flowgate.flow.workplan.plan.plan_errors import _error


def upgrade_v1_to_v2(body: dict) -> dict:
    """Return a non-mutating v2 view of a stored/imported v1 plan."""

    if body.get("wp_version") != 1:
        return body
    upgraded = dict(body)
    upgraded["wp_version"] = 2
    upgraded_steps = []
    for raw_step in body.get("steps") or []:
        if not isinstance(raw_step, dict):
            upgraded_steps.append(raw_step)
            continue
        step = dict(raw_step)
        step.setdefault("review_count", 0)
        step.setdefault("reviewer_provider_id", None)
        step.setdefault("reviewer_provider_display_name", None)
        step.setdefault("pre_instruction_text", None)
        step.setdefault("pre_instruction_attachment", None)
        upgraded_steps.append(step)
    upgraded["steps"] = upgraded_steps
    return upgraded


def _pre_instruction_text_errors(value: Any, loc: str, key: Optional[str]) -> list[dict]:
    if value is None or value == "":
        return []
    if not isinstance(value, str):
        return [_error("type_invalid", loc, key, field=loc)]
    if PRE_INSTRUCTION_CONTROL_CHARS.search(value):
        return [_error("pre_instruction_control_char", loc, key)]
    if len(unicodedata.normalize("NFC", value)) > PRE_INSTRUCTION_TEXT_MAX_CHARS:
        return [_error(
            "pre_instruction_too_long", loc, key, max=PRE_INSTRUCTION_TEXT_MAX_CHARS,
        )]
    return []


def _pre_instruction_attachment_shape_errors(
    value: Any, loc: str, key: Optional[str],
) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, dict):
        return [_error("type_invalid", loc, key, field=loc)]
    errors = _unknown_fields(value, PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER, loc)
    for field in PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER:
        field_loc = f"{loc}.{field}"
        if field not in value:
            errors.append(_error("missing_field", field_loc, key, field=field_loc))
        elif not isinstance(value.get(field), str) or not value.get(field):
            errors.append(_error("type_invalid", field_loc, key, field=field_loc))
    digest = value.get("content_sha256")
    if isinstance(digest, str) and not SHA256_PATTERN.fullmatch(digest):
        errors.append(_error("pre_instruction_attachment_digest_invalid",
                             f"{loc}.content_sha256", key))
    return errors


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _unknown_fields(obj: dict, known: Iterable[str], prefix: str) -> list[dict]:
    known_set = set(known)
    errors = []
    for name in obj:
        if name in known_set or str(name).startswith("x_"):
            continue
        loc = f"{prefix}.{name}" if prefix else str(name)
        errors.append(_error("unknown_field", loc, field=loc))
    return errors


def _note_errors(note: Any, loc: str, key: Optional[str]) -> list[dict]:
    if note is None:
        return []
    if not isinstance(note, str):
        return [_error("type_invalid", loc, key, field=loc)]
    if CONTROL_CHARS.search(note):
        return [_error("note_has_control_char", loc, key)]
    if len(unicodedata.normalize("NFC", note)) > NOTE_MAX_CHARS:
        return [_error("note_too_long", loc, key, max=NOTE_MAX_CHARS)]
    return []


def _check_provider_candidates(candidates: Any) -> list[dict]:
    errors: list[dict] = []
    if not isinstance(candidates, list):
        return [_error("type_invalid", "provider_candidates", field="provider_candidates")]
    if len(candidates) > PROVIDER_CANDIDATES_MAX:
        errors.append(_error("provider_candidates_too_many", "provider_candidates",
                             max=PROVIDER_CANDIDATES_MAX))
    seen: set[str] = set()
    for index, entry in enumerate(candidates):
        loc = f"provider_candidates[{index}]"
        if not isinstance(entry, dict):
            errors.append(_error("type_invalid", loc, field=loc))
            continue
        errors.extend(_unknown_fields(entry, CANDIDATE_FIELD_ORDER, loc))
        provider_id = entry.get("provider_id")
        if not isinstance(provider_id, str) or not PROVIDER_ID_PATTERN.match(provider_id):
            errors.append(_error("provider_id_format_invalid", f"{loc}.provider_id",
                                 value=provider_id))
            continue
        if provider_id in seen:
            errors.append(_error("duplicate_provider_candidate", loc, value=provider_id))
        seen.add(provider_id)
        for name in ("display_name", "group_label"):
            value = entry.get(name)
            if value is not None and not isinstance(value, str):
                errors.append(_error("type_invalid", f"{loc}.{name}", field=f"{loc}.{name}"))
    return errors


def _candidate_ids(candidates: Any) -> set[str]:
    if not isinstance(candidates, list):
        return set()
    return {
        entry.get("provider_id")
        for entry in candidates
        if isinstance(entry, dict) and isinstance(entry.get("provider_id"), str)
    }


def _check_defaults(
    defaults: Any,
    candidates: Any,
    registered_ids: Optional[set[str]] = None,
    enforce_scope: bool = True,
) -> list[dict]:
    if not isinstance(defaults, dict):
        return [_error("type_invalid", "defaults", field="defaults")]
    errors = _unknown_fields(defaults, DEFAULTS_FIELD_ORDER, "defaults")
    provider_id = defaults.get("provider_id")
    if provider_id is not None:
        # a candidate, or any currently registered provider, is enough (option B).
        allowed_ids = _candidate_ids(candidates) | (registered_ids or set())
        if not isinstance(provider_id, str) or not PROVIDER_ID_PATTERN.match(provider_id):
            errors.append(_error("provider_id_format_invalid", "defaults.provider_id",
                                 value=provider_id))
        elif enforce_scope and provider_id not in allowed_ids:
            errors.append(_error("provider_not_candidate", "defaults.provider_id",
                                 value=provider_id))
    note = defaults.get("note", "")
    errors.extend(_note_errors(note, "defaults.note", None))
    return errors


def card_id_is_valid(value: Any) -> bool:
    """Format rule for a live card id: non-empty, bounded, not reserved."""
    return (
        isinstance(value, str)
        and len(value) <= CARD_ID_MAX_CHARS
        and not value.startswith(CARD_ID_RESERVED_PREFIX)
        and CARD_ID_PATTERN.match(value) is not None
    )


def _structure_errors(steps: list[dict], expected_by_key: dict[str, dict]) -> list[dict]:
    """Layer 6 structure rules for a mixed-order body (rules 2-3 and card ids).

    Roles are read from the expected step of the same key, not from the submitted step, so
    a step that lies about its own pair_role is reported once — by layer 7 as
    step_shape_mismatch — instead of also derailing the adjacency walk here.
    """
    errors: list[dict] = []
    seen_ordinals: dict[str, int] = {}
    for index, step in enumerate(steps):
        expected = expected_by_key[step["key"]]
        code = expected["key"].split("#")[0]
        ordinal = expected["ordinal"]
        if ordinal != seen_ordinals.get(code, 0) + 1:
            errors.append(_error("ordinal_order_invalid", f"steps[{index}]", step["key"]))
        seen_ordinals[code] = max(seen_ordinals.get(code, 0), ordinal)

    card_owner: dict[str, int] = {}
    for index, step in enumerate(steps):
        expected = expected_by_key[step["key"]]
        role = expected["pair_role"]
        loc = f"steps[{index}]"
        if role == "instruction":
            nxt = steps[index + 1] if index + 1 < len(steps) else None
            if nxt is None or nxt.get("key") != expected["pair_key"]:
                errors.append(_error("pair_not_adjacent", loc, step["key"]))
            elif nxt.get("card_id") != step.get("card_id"):
                errors.append(_error(
                    "card_id_pair_mismatch", f"steps[{index + 1}].card_id", nxt.get("key"),
                ))
        elif role == "result":
            prev = steps[index - 1] if index > 0 else None
            if prev is None or prev.get("key") != expected["pair_key"]:
                errors.append(_error("pair_not_adjacent", loc, step["key"]))
            continue
        card_id = step.get("card_id")
        if card_id in card_owner:
            errors.append(_error(
                "card_id_duplicate", f"{loc}.card_id", step["key"], value=card_id,
            ))
        else:
            card_owner[card_id] = index
    return errors
