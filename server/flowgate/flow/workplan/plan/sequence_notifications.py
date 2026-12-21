"""Work-plan to sequence: the notifications the edit dialog shows before a save, in their fixed order.

Moved out of ``sequence`` unchanged; ``sequence`` imports every name back, so callers keep importing from there.
"""
from __future__ import annotations

from typing import Optional

# ① — one envelope per code; the order below is the order the dialog
# reads them in, so it is fixed here rather than left to the caller.
# approval status is deliberately absent from this list. A plan still under review is
# poured exactly like an approved one; whether that is acceptable is decided by whoever presses [save].
_NOTIFICATION_ORDER = (
    "type_not_placeable",
    "provider_not_registered",
    "rows_truncated",
    "type_overlap",
    "notes_discarded",
    "note_missing",
    "paired_note_dropped",
    "server_assembled_note",
    # legacy rows whose card is settled by the continuity check.
    "legacy_card_unresolved",
    "retired_plan_rows",
    # started cards must lead the plan; an append may not keep
    # this plan's earlier pending rows; started cards are not poured again.
    "order_conflicts_started",
    "started_card_removed",
    "card_identity_mismatch",
    "plan_rows_pending",
    "steps_already_done",
    "foreign_rows_before",
)
_SEVERITY = {
    "type_not_placeable": "warning",
    "provider_not_registered": "warning",
    "rows_truncated": "warning",
    "type_overlap": "warning",
    "notes_discarded": "warning",
    "note_missing": "warning",
    "paired_note_dropped": "info",
    "server_assembled_note": "info",
    # Blocks the save until acknowledged (acknowledged_codes) — never silently resolved.
    "legacy_card_unresolved": "blocker",
    "retired_plan_rows": "info",
    # the first four block the save outright (the server answers 409 too).
    "order_conflicts_started": "blocker",
    "started_card_removed": "blocker",
    "card_identity_mismatch": "blocker",
    "plan_rows_pending": "blocker",
    "steps_already_done": "info",
    "foreign_rows_before": "info",
}

# blockers no acknowledgement can lift.
BLOCKING_CODES = frozenset({
    "order_conflicts_started", "started_card_removed", "card_identity_mismatch",
    "plan_rows_pending",
})


# ── the earlier implementation ──────────────────────────────────────────────────────────────

def _envelope(code: str, count: int, **extra) -> dict:
    return {"code": code, "severity": _SEVERITY[code], "count": count, **extra}


def build_notifications(
    *,
    rows: list[dict],
    overlap: list[str],
    deleted_rows: list[dict],
    dropped: list[dict],
    truncated_count: int,
    card_classification: Optional[dict] = None,
    order_blocker: Optional[dict] = None,
    plan_rows_pending: Optional[list] = None,
    already_done: Optional[list] = None,
    foreign_before: int = 0,
) -> list[dict]:
    """Everything the person should know before saving.

    the codes in:data:`BLOCKING_CODES` (and ``legacy_card_unresolved`` until it
    is acknowledged) block the save; everything else is information.

    ``note_missing`` is recomputed here every time rather than carried along, because the
    person may have filled a note in since the last time it was asked.
    """
    found: dict[str, dict] = {}

    unplaceable = [d for d in dropped if d.get("reason") == "type_not_placeable"]
    if unplaceable:
        found["type_not_placeable"] = _envelope(
            "type_not_placeable", len(unplaceable),
            items=[{"plan_key": d.get("plan_key"), "type": d.get("type")} for d in unplaceable],
        )

    unregistered = [d for d in dropped if d.get("reason") == "provider_not_registered"]
    if unregistered:
        found["provider_not_registered"] = _envelope(
            "provider_not_registered", len(unregistered),
            items=[
                {"plan_key": d.get("plan_key"), "provider_id": d.get("provider_id")}
                for d in unregistered
            ],
        )

    if truncated_count > 0:
        found["rows_truncated"] = _envelope("rows_truncated", truncated_count)

    if overlap:
        found["type_overlap"] = _envelope("type_overlap", len(overlap), types=list(overlap))

    discarded = [row for row in deleted_rows if row.get("note")]
    if discarded:
        found["notes_discarded"] = _envelope(
            "notes_discarded", len(discarded),
            items=[
                {"type": row["type"], "label": row["label"], "note": row["note"]}
                for row in discarded
            ],
        )

    missing = [
        index for index, row in enumerate(rows)
        if not row.get("is_auto") and not row.get("locked") and row.get("note") == ""
    ]
    if missing:
        found["note_missing"] = _envelope("note_missing", len(missing), row_indexes=missing)

    paired = [d for d in dropped if d.get("reason") == "paired_note_dropped"]
    if paired:
        found["paired_note_dropped"] = _envelope(
            "paired_note_dropped", len(paired),
            items=[{"plan_key": d.get("plan_key"), "note": d.get("note")} for d in paired],
        )

    assembled = [d for d in dropped if d.get("reason") == "server_assembled_note"]
    if assembled:
        found["server_assembled_note"] = _envelope(
            "server_assembled_note", len(assembled),
            items=[{"plan_key": d.get("plan_key"), "type": d.get("type")} for d in assembled],
        )

    # started legacy rows whose card cannot be proven block the save
    # until the person acknowledges them; retired rows (a deleted card's history) are shown.
    unresolved = (card_classification or {}).get("unresolved_started") or []
    if unresolved:
        found["legacy_card_unresolved"] = _envelope(
            "legacy_card_unresolved", len(unresolved),
            items=unresolved, acknowledge_code="legacy_card_unresolved",
        )
    retired = (card_classification or {}).get("retired_started") or []
    if retired:
        found["retired_plan_rows"] = _envelope("retired_plan_rows", len(retired), items=retired)

    # the started cards (current key and id) that the plan breaks.
    if order_blocker:
        cards = order_blocker.get("cards") or []
        found[order_blocker["code"]] = _envelope(
            order_blocker["code"], len(cards), cards=cards,
            **({"plan_head": order_blocker["plan_head"]} if "plan_head" in order_blocker else {}),
        )
    if plan_rows_pending:
        found["plan_rows_pending"] = _envelope(
            "plan_rows_pending", len(plan_rows_pending), items=plan_rows_pending,
            suggested_mode="replace_after",
        )
    if already_done:
        found["steps_already_done"] = _envelope(
            "steps_already_done", len(already_done), items=already_done,
        )
    if foreign_before:
        found["foreign_rows_before"] = _envelope("foreign_rows_before", foreign_before)

    return [found[code] for code in _NOTIFICATION_ORDER if code in found]
