"""Derived views of a work plan body (totals, title, assignment and change summaries); computed on read, never stored."""
from __future__ import annotations

from typing import Any, Optional

from flowgate.workspace.document.core.constants import (
    WORK_PLAN_TYPE_UNITS,
)
from flowgate.flow.workplan.plan.plan_constants import TITLE_TEMPLATES
from flowgate.flow.workplan.plan.plan_errors import normalize_locale
from flowgate.flow.workplan.plan.service import instruction_omitted


def totals(body: dict) -> dict:
    quantities = body.get("quantities") or {}
    design_sheets = sum(
        q.get("count") or 0
        for code, q in quantities.items()
        if WORK_PLAN_TYPE_UNITS.get(code) == "sheet"
    )
    work_sets = sum(
        q.get("count") or 0
        for code, q in quantities.items()
        if WORK_PLAN_TYPE_UNITS.get(code) == "set"
    )
    return {
        "design_sheets": design_sheets,
        "work_sets": work_sets,
        "steps": sum(1 for step in (body.get("steps") or []) if not instruction_omitted(step)),
    }


def derived_title(body: dict, locale: str) -> str:
    """Build the server-owned title from validated canonical totals only."""
    locale = normalize_locale(locale)
    summary = totals(body)
    return TITLE_TEMPLATES[locale].format(
        design_sheets=summary["design_sheets"],
        work_sets=summary["work_sets"],
    )


def unassigned_step_count(body: dict) -> int:
    return sum(
        1
        for step in (body.get("steps") or [])
        if not step.get("locked") and not step.get("provider_id") and not instruction_omitted(step)
    )


def assignment_summary(body: dict, providers: Optional[list[dict]] = None) -> list[dict]:
    """Per-provider step counts, named with the CURRENT display name when known.

    a non-candidate (merely registered) provider can now be assigned to a step.
    Name resolution runs registered list → candidate snapshot → id, so such a provider is
    counted under its current name rather than a raw id — this function has always counted steps, not the candidate list.
    """
    current = {p["id"]: p.get("name") for p in (providers or [])}
    snapshot = {
        entry.get("provider_id"): entry.get("display_name")
        for entry in (body.get("provider_candidates") or [])
    }
    counts: dict[str, int] = {}
    order: list[str] = []
    for step in body.get("steps") or []:
        if instruction_omitted(step):
            continue
        provider_id = step.get("provider_id")
        if not provider_id:
            continue
        if provider_id not in counts:
            order.append(provider_id)
        counts[provider_id] = counts.get(provider_id, 0) + 1
    return [
        {
            "provider_id": provider_id,
            "display_name": current.get(provider_id) or snapshot.get(provider_id) or provider_id,
            "step_count": counts[provider_id],
        }
        for provider_id in order
    ]


# ── Change summary (decision 10 / decision 11) ───────────────

_QUANTITY_SET_TEMPLATES = {
    "ko": "{code} {count}세트",
    "en": "{code} {count} sets",
    "ja": "{code} {count}セット",
}
_NOTE_CHANGED_TEMPLATES = {
    "ko": "steps[{key}].note 변경",
    "en": "steps[{key}].note changed",
    "ja": "steps[{key}].note 変更",
}


def _quantities_line(body: dict, locale: str = "ko") -> str:
    template = _QUANTITY_SET_TEMPLATES.get(locale) or _QUANTITY_SET_TEMPLATES["ko"]
    parts = []
    for code in body.get("counted_types") or []:
        quantity = (body.get("quantities") or {}).get(code) or {}
        count = quantity.get("count")
        if WORK_PLAN_TYPE_UNITS.get(code) == "set":
            parts.append(template.format(code=code, count=count))
        else:
            parts.append(f"{code} {count}")
    return " · ".join(parts)


def change_summary(after: dict, before: Optional[dict] = None, locale: str = "ko") -> dict:
    """The work-plan flavour of the inbox change summary.

    A prose document is summarized by "how many lines landed in which section"; a
    work plan has neither. What an unattended worker needs to know is whether the
    counts and assignments it sent are the ones now stored — and, on an edit,
    whether it overwrote someone else's values.
    """
    steps = after.get("steps") or []
    # Both examples in the plan and satisfy assigned_steps + unassigned_steps == steps.
    # "Unassigned" counts only cells a human has not chosen yet (a locked TSR cannot be chosen,
    # so it is not unassigned), and "assigned" is the remainder. Putting locked cells in
    # neither would make the two sum to less than the step count, leaving an unmanned worker
    # unable to verify by arithmetic that everything it sent was saved.
    unassigned = unassigned_step_count(after)
    summary: dict[str, Any] = {
        "kind": "work_plan",
        "quantities": _quantities_line(after, locale),
        "steps": len(steps),
        "assigned_steps": len(steps) - unassigned,
        "unassigned_steps": unassigned,
    }
    if before is None:
        summary["sections"] = ["quantities", "provider_candidates", "defaults", "steps"]
        return summary

    note_changed_template = _NOTE_CHANGED_TEMPLATES.get(locale) or _NOTE_CHANGED_TEMPLATES["ko"]
    changed: list[str] = []
    before_q = before.get("quantities") or {}
    after_q = after.get("quantities") or {}
    for code in sorted(set(before_q) | set(after_q)):
        old = (before_q.get(code) or {}).get("count")
        new = (after_q.get(code) or {}).get("count")
        if old != new:
            changed.append(f"quantities.{code}.count {old} → {new}")
    if len(before.get("steps") or []) != len(steps):
        changed.append(f"steps {len(before.get('steps') or [])} → {len(steps)}")
    before_steps = {s.get("key"): s for s in (before.get("steps") or [])}
    for step in steps:
        old = before_steps.get(step.get("key"))
        if old is None:
            continue
        if old.get("provider_id") != step.get("provider_id"):
            changed.append(
                f"steps[{step.get('key')}].provider_id "
                f"{old.get('provider_id')} → {step.get('provider_id')}"
            )
        if (old.get("note") or "") != (step.get("note") or ""):
            changed.append(note_changed_template.format(key=step.get("key")))
    summary["changed"] = changed
    return summary
