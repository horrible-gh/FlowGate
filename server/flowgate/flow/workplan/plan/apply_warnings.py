"""Work-plan apply: the warnings, the comparison and the blockers that a preview and an apply report.

Moved out of ``apply`` unchanged; ``apply`` imports every name back, so callers keep importing from there.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.workspace.document.core.constants import WORK_PLAN_STEP_TYPES
from flowgate.flow.workflow.decision.service import expand_steps_with_reports
from flowgate.flow.workplan.plan.apply_projection import (
    WARNING_SEVERITY,
    _COPY,
    _int,
    _ordered,
    _poured_block,
    _progress,
    _registry,
    _usable_provider,
)


def _warning(code: str, locale: str, keys=(), item_seqs=(), detail=None) -> dict:
    keys = list(dict.fromkeys(str(x) for x in keys if x not in (None, "")))
    item_seqs = list(dict.fromkeys(_int(x) for x in item_seqs if x is not None))
    count = max(len(keys), len(item_seqs), 1 if code in {
        "workflow_not_decided", "nothing_to_fill", "wp_not_approved"
    } else 0)
    lang = locale if locale in _COPY else "ko"
    result = {
        "code": code, "severity": WARNING_SEVERITY[code], "count": count,
        "keys": keys, "item_seqs": item_seqs,
        "message": _COPY[lang][code].format(count=count),
    }
    if detail:
        result["detail"] = detail
    return result


def build_warnings(*, plan_steps: list[dict], step_map: list[dict], provider_registry: Any,
                   projection: dict, sequence_decided: bool, added: list[dict],
                   extra_item_seqs: list[int], unplaceable_keys: list[str],
                   order_differs_keys: list[str], wp_review_status: Optional[str],
                   unmatched_keys: list[str], skipped_done_item_seqs: list[int] = (),
                   locale: str = "ko", card_classification: Optional[dict] = None,
                   legacy_acknowledged: bool = False, order_blocker: Optional[dict] = None,
                   orphan_rows: Optional[list] = None,
                   interleaved_rows: Optional[list] = None) -> list[dict]:
    registry, result = _registry(provider_registry), []
    if not sequence_decided:
        result.append(_warning("workflow_not_decided", locale))
    if added:
        result.append(_warning("steps_added", locale, [row.get("plan_key") for row in added]))
    if extra_item_seqs:
        result.append(_warning("extra_workflow_steps", locale, item_seqs=extra_item_seqs))
    already = [row.get("item_seq") for row in step_map
               if row.get("matched") and row.get("status") != "pending"]
    if already:
        result.append(_warning("steps_already_done", locale, item_seqs=already))
    # A different fact from the line above: those rows are not merely left alone, they were
    # dropped from the position count, so this plan's values land on a row further down.
    if skipped_done_item_seqs:
        result.append(_warning("done_rows_skipped", locale, item_seqs=skipped_done_item_seqs))
    if unplaceable_keys:
        result.append(_warning("type_not_placeable", locale, unplaceable_keys))
    if order_differs_keys:
        result.append(_warning("order_differs", locale, order_differs_keys))
    unset, unavailable, renamed, empty_notes, locked_values = [], [], [], [], []
    for step in plan_steps:
        key = str(step.get("key") or "")
        if step.get("locked") or str(step.get("type") or "").upper() == "TSR":
            if step.get("provider_id") or str(step.get("note") or "").strip():
                locked_values.append(key)
            continue
        provider_id = step.get("provider_id")
        if not provider_id:
            unset.append(key)
        elif _usable_provider(step, registry) is None:
            unavailable.append(key)
        else:
            current = (registry.get(str(provider_id)) or {}).get("name")
            if current and step.get("provider_display_name") and current != step.get("provider_display_name"):
                renamed.append(key)
        if not str(step.get("note") or "").strip():
            empty_notes.append(key)
    for code, keys in (
        ("provider_unset", unset), ("provider_not_registered", unavailable),
        ("provider_renamed", renamed), ("note_empty", empty_notes),
        ("locked_step_has_value", locked_values),
    ):
        if keys:
            result.append(_warning(code, locale, keys))
    if not any(projection.get(key) for key in (
        "provider_overrides",
        "note_overrides",
        "review_count_overrides",
        "pre_instruction_texts",
        "pre_instruction_attachments",
    )):
        result.append(_warning("nothing_to_fill", locale))
    folded = [row.get("from_key") for row in projection.get("folded") or []]
    if folded:
        result.append(_warning("instructions_folded", locale, folded))
    if wp_review_status != "approved":
        result.append(_warning("wp_not_approved", locale))
    if unmatched_keys:
        result.append(_warning("unmatched_plan_steps", locale, unmatched_keys))
    # the same two facts the pour candidates show.
    unresolved = (card_classification or {}).get("unresolved_started") or []
    if unresolved:
        result.append(_warning(
            "legacy_card_unresolved", locale,
            item_seqs=[row.get("item_seq") for row in unresolved],
            detail={
                "rows": unresolved,
                "acknowledge_code": "legacy_card_unresolved",
                "acknowledged": bool(legacy_acknowledged),
            },
        ))
    retired = (card_classification or {}).get("retired_started") or []
    if retired:
        result.append(_warning(
            "retired_plan_rows", locale,
            item_seqs=[row.get("item_seq") for row in retired],
            detail={"rows": retired},
        ))
    if orphan_rows:
        result.append(_warning(
            "orphan_plan_rows", locale,
            item_seqs=[row.get("item_seq") for row in orphan_rows],
            detail={"rows": [_row_view(row) for row in orphan_rows]},
        ))
    if order_blocker:
        cards = order_blocker.get("cards") or []
        result.append(_warning(
            order_blocker["code"], locale, keys=[card.get("key") or card.get("card_id") for card in cards],
            detail={key: value for key, value in order_blocker.items() if key != "code"},
        ))
    if interleaved_rows:
        result.append(_warning(
            "foreign_rows_interleaved", locale,
            item_seqs=[row.get("item_seq") for row in interleaved_rows],
            detail={"rows": [_row_view(row) for row in interleaved_rows]},
        ))
    return result


def _row_view(row: dict) -> dict:
    return {
        "item_id": row.get("id"), "item_seq": row.get("item_seq"),
        "type": str(row.get("type") or "").upper(), "label": row.get("label") or "",
        "source_wp_card_id": row.get("source_wp_card_id"),
    }


def _label(code: str, locale: str) -> str:
    return get_type_name(code, locale) or code


def _missing_items(plan_steps: list[dict], items: list[dict], locale: str,
                   plan_doc_id: Optional[str] = None) -> tuple[list[dict], list[str]]:
    # the same rule as _slot_pool, or the two disagree and the fix breaks
    # pouring outright. Only rows this plan may fill count towards "the plan already has an
    # Nth row of type X" — otherwise a sequence holding nothing but another plan's finished
    # rows counts them, proposes no new row, and every plan step stays unmatched forever.
    poured = _poured_block(items, plan_doc_id) or []
    fillable = {_int(x.get("item_seq")) for x in poured}
    counts: dict[str, int] = {}
    for item in items:
        if _progress(item) != "pending" and _int(item.get("item_seq")) not in fillable:
            continue
        code = str(item.get("type") or "").upper()
        counts[code] = counts.get(code, 0) + 1
    # Positions stay whole-sequence: a new row is always appended after everything present.
    next_seq = max((_int(x.get("item_seq")) for x in items), default=0)
    next_order = max((_int(x.get("sort_order"), -1) for x in items), default=-1) + 1
    # a row created for a plan step records that step's card. A set's
    # result step carries the same card id as its instruction, so the report row gets it too.
    card_of_key = {
        str(step.get("key")): step.get("card_id")
        for step in plan_steps
        if isinstance(step, dict) and step.get("key")
    }
    added, unplaceable = [], []
    for step in plan_steps:
        code, ordinal = str(step.get("type") or "").upper(), _int(step.get("ordinal"))
        if counts.get(code, 0) >= ordinal:
            continue
        if code not in WORK_PLAN_STEP_TYPES:
            unplaceable.append(str(step.get("key") or ""))
            continue
        # Reuse the workflow-decision draft rule; it is idempotent for an attached report.
        draft = expand_steps_with_reports([{"type": code, "label": _label(code, locale)}], locale)
        for row in draft:
            row_code = str(row.get("type") or "").upper()
            if counts.get(row_code, 0) >= ordinal:
                continue
            next_seq += 1
            added.append({
                "item_seq": next_seq, "type": row_code,
                "label": row.get("label") or _label(row_code, locale),
                "status": "pending", "sort_order": next_order, "result_doc_id": None,
                "plan_key": f"{row_code}#{ordinal}", "position": next_seq,
                "source_wp_card_id": card_of_key.get(f"{row_code}#{ordinal}"),
            })
            next_order += 1
            counts[row_code] = counts.get(row_code, 0) + 1
    return added, unplaceable


def _extra_items(plan_steps: list[dict], items: list[dict]) -> list[int]:
    wanted = {(str(x.get("type") or "").upper(), _int(x.get("ordinal"))) for x in plan_steps}
    seen, extra = {}, []
    for item in _ordered(items):
        code = str(item.get("type") or "").upper()
        seen[code] = seen.get(code, 0) + 1
        if code in WORK_PLAN_STEP_TYPES and (code, seen[code]) not in wanted:
            extra.append(_int(item.get("item_seq")))
    return extra


def _order_differs(rows: list[dict]) -> list[str]:
    matched = [row for row in rows if row.get("matched")]
    seqs = [_int(row.get("item_seq")) for row in matched]
    return [] if seqs == sorted(seqs) else [str(row.get("key")) for row in matched]


def _sequence(owner_doc_id: str) -> tuple[Optional[dict], list[dict]]:
    sequence = db_wfseq.get_sequence_by_doc_id(owner_doc_id)
    return (sequence, _ordered(db_wfseq.get_sequence_items(sequence["id"]) or [])) if sequence else (None, [])


def _classify_cards(doc: dict, plan: dict, items: list[dict]) -> Optional[dict]:
    """O0 card classification of this plan's rows (read-only); None when it never poured.

    apply is a reflecting path like the pour, so an unresolved
    started legacy row blocks it until acknowledged, and the backfill is written in the
    apply's own transaction.
    """
    wp_doc_id = str(doc.get("doc_id") or "")
    if not any(
        str(item.get("source_doc_id") or "") == wp_doc_id and item.get("id") is not None
        for item in items or []
    ):
        return None
    from flowgate.flow.workplan.plan import card_identity as work_plan_card_identity

    return work_plan_card_identity.classify_rows(wp_doc=doc, plan=plan, items=items)


def _legacy_acknowledged(acknowledged_codes: Optional[Iterable[str]]) -> bool:
    from flowgate.flow.workplan.plan import card_identity as work_plan_card_identity

    return work_plan_card_identity.acknowledged(acknowledged_codes)


def _comparison(plan_steps: list[dict], current: list[dict], added: list[dict]) -> dict:
    extra = _extra_items(plan_steps, current)
    return {
        "kept": {"count": len(current), "done_count": sum(_progress(x) != "pending" for x in current)},
        "added": {"count": len(added), "items": [{
            "position": x.get("position"), "type": x.get("type"),
            "label": x.get("label"), "plan_key": x.get("plan_key"),
        } for x in added]},
        "not_deleted": {"count": len(extra), "items": extra},
    }


def _preview_apply_blocker(*, sequence_decided: bool, target_seq: Optional[int],
                           projection: dict, has_unmatched_steps: bool) -> Optional[str]:
    if not sequence_decided:
        return "workflow_not_decided"
    if target_seq is None:
        return "unmatched_plan_steps" if has_unmatched_steps else "no_target"
    if not any(projection.get(key) for key in (
        "provider_overrides",
        "note_overrides",
        "review_count_overrides",
        "pre_instruction_texts",
        "pre_instruction_attachments",
    )):
        return "nothing_to_fill"
    return None
