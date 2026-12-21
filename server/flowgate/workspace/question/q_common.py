"""Constants and input normalization shared by the Q&A service modules.

``q`` re-exports every name defined here.
"""
from __future__ import annotations

import json
from typing import Any, Optional, Union

from fastapi import HTTPException

# Reserved system user (DB0006 §4.1 seed). Used as the container created_by for paths
# with no human subject (AI registration / artifact-accompanied) to satisfy the
# created_by FK and NOT NULL constraints.
AI_SYSTEM_USER = "u-system"

QuestionInput = Union[str, dict]

# ── Option limits ─────────────────────────────────────────────────────
# question_items.options / answers.selected_options carry no DB-level CHECK — JSON
# validation has no common syntax across the three dialects — so the
# validation below is the ONLY enforcement of every invariant in DB0007 §5.
MAX_OPTIONS = 10          # hard cap on options per question item (abuse guard)
MAX_OPTION_LABEL = 200    # max label length (after strip); long proposals go in the question body
# what an option may require before the asking card goes on when an answer selects it
# (``flowgate.flow.card.settings.wait.action_guard``): ``new_attempt`` — the card's work cannot go on in the attempt that asked.
OPTION_REQUIREMENTS = ("new_attempt",)
MAX_SELECTED = 1          # v1 is single-select


# ── Input normalization ──────────────────────────────────────────────────────────

def _option_entries(raw_options: Any) -> list[tuple[str, Optional[str]]]:
    """Validate a query item's raw options payload → [(stripped label, requires or None)].

    The request carries plain label strings; ids are always server-assigned
    (_assign_option_ids), so the request surface never accepts one.
    an option may also be ``{"label": ..., "requires": "new_attempt"}`` — the asking card does
    not go on after an answer selects it until that action happened (``OPTION_REQUIREMENTS``). No other key is taken.
    """
    if not isinstance(raw_options, list):
        raise HTTPException(status_code=400, detail="options must be an array of strings")
    if len(raw_options) > MAX_OPTIONS:
        raise HTTPException(
            status_code=400, detail=f"options must contain at most {MAX_OPTIONS} items"
        )
    labels: list[str] = []
    entries: list[tuple[str, Optional[str]]] = []
    for item in raw_options:
        requires: Optional[str] = None
        if isinstance(item, dict):
            if set(item) - {"label", "requires"} or not isinstance(item.get("label"), str):
                raise HTTPException(
                    status_code=400,
                    detail='each option must be a string label or {"label", "requires"}',
                )
            requires = item.get("requires")
            if requires is not None and requires not in OPTION_REQUIREMENTS:
                raise HTTPException(
                    status_code=400,
                    detail=f"option requires must be one of: {', '.join(OPTION_REQUIREMENTS)}",
                )
            item = item["label"]
        elif not isinstance(item, str):
            raise HTTPException(status_code=400, detail="each option must be a string label")
        label = item.strip()
        if not label:
            raise HTTPException(status_code=400, detail="option label must not be empty")
        if len(label) > MAX_OPTION_LABEL:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"option label must be {MAX_OPTION_LABEL} characters or fewer; "
                    "describe a long alternative in the question body instead"
                ),
            )
        if label in labels:
            raise HTTPException(status_code=400, detail=f"duplicate option label: {label}")
        labels.append(label)
        entries.append((label, requires))
    return entries


def _validate_options(raw_options: Any) -> list[str]:
    """The stripped labels of a valid options payload (``_option_entries``)."""
    return [label for label, _requires in _option_entries(raw_options)]


def _assign_option_ids(labels: list[str], requires: Optional[list[Optional[str]]] = None) -> list[dict]:
    """Labels → [{"id": "o1", "label": ...}, ...].

    An id only has to be unique within its item (an answer references it in item scope),
    and the 1-based position makes that structural. Options are immutable once registered
    — v1 has no edit/delete API — so ids are never reassigned and selected_options keeps
    referential integrity over time.
    """
    out: list[dict] = []
    for n, label in enumerate(labels, start=1):
        option = {"id": f"o{n}", "label": label}
        need = requires[n - 1] if requires and n - 1 < len(requires) else None
        if need:
            option["requires"] = need              # only when set — other options stay byte-identical
        out.append(option)
    return out


def _dump_json(value: Any) -> str:
    """Serialize to compact JSON, keeping non-ASCII as-is so a stored label matches its
    original text byte for byte."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _normalize_questions(
    questions: list[QuestionInput],
) -> list[tuple[Optional[str], str, list[dict]]]:
    """[{title?, body, options?}|str, ...] → [(title, body, options), ...]. body is required.

    Options are normalized HERE rather than at the call site: the tuple this returns is the
    only thing add_questions writes, so an option normalized anywhere else would be dropped
    silently instead of raising. A plain-string question (legacy worker payload)
    normalizes to options=[] — byte-identical behaviour to before this extension.
    """
    out: list[tuple[Optional[str], str, list[dict]]] = []
    for q in questions:
        if isinstance(q, str):
            title, body, raw_options = None, q, []
        elif isinstance(q, dict):
            title = (q.get("title") or None)
            body = q.get("body") or ""
            raw_options = q.get("options") or []
        else:
            raise HTTPException(
                status_code=400, detail="question must be a string or {title, body, options}"
            )
        if not body or not body.strip():
            raise HTTPException(status_code=400, detail="question body must not be empty")
        entries = _option_entries(raw_options)
        out.append((title, body, _assign_option_ids([label for label, _ in entries],
                                                    [need for _, need in entries])))
    return out


def _parse_options(item: dict) -> list[dict]:
    """Stored options JSON → [{"id", "label"}]. Unparseable →.

    Unreachable on the live path (the single write gate validates before storing), but a
    malformed row must not take down a read.
    """
    raw = item.get("options")
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []

