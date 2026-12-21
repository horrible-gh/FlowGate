"""Work-plan apply in card mode: plan steps matched to rows by card id, and the card-mode preview.

Moved out of ``apply`` unchanged; ``apply`` imports every name back, so callers keep importing from there.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from flowgate.flow.workflow.repository.workflow_sequences import protected_row_ids
from flowgate.workspace.document.core.constants import WORK_PLAN_STEP_TYPES
from flowgate.flow.workflow.decision.service import AUTO_REPORT_MAP
from flowgate.flow.workplan.plan.apply_projection import (
    _int,
    _progress,
    build_workflow_tag,
    project,
    suggest_target_seq,
)
from flowgate.flow.workplan.plan.apply_warnings import (
    _label,
    _preview_apply_blocker,
    _row_view,
    build_warnings,
)


# ── card mode ─────────────────────────────────────
# Once this plan has rows in the sequence, a plan step is matched to the row that serves
# its card (``source_wp_card_id``, classified by work_plan_card_identity for legacy rows),
# never to "the N-th row of type X". Keep projects onto those rows and refuses an order
# other than the plan's; change rewrites the plan's unprotected rows in card order through
# edit_workflow_pending. A plan that never poured keeps the positional rules above.

def _card_mode(doc: dict, items: list[dict]) -> bool:
    wp_doc_id = str(doc.get("doc_id") or "")
    return any(
        str(item.get("source_doc_id") or "") == wp_doc_id and item.get("id") is not None
        for item in items or []
    )


def _map_entry(step: dict, row: Optional[dict], *, card_id: Optional[str]) -> dict:
    code = str(step.get("type") or "").upper()
    return {
        "key": step.get("key"), "card_id": card_id, "type": code,
        "ordinal": _int(step.get("ordinal")),
        "matched": row is not None,
        "item_seq": _int(row.get("item_seq")) if row else None,
        "status": _progress(row) if row else "unmatched",
        **({"label": row.get("label") or ""} if row else {}),
    }


def build_card_step_map(plan_steps: Iterable[dict], rows_by_card: dict[str, dict]) -> list[dict]:
    """Plan step -> the row serving its card: ``rows_by_card[card] = {"row", "report"}``."""
    result = []
    for step in plan_steps or []:
        card_id = step.get("card_id")
        placed = rows_by_card.get(card_id) or {}
        row = placed.get("report") if step.get("pair_role") == "result" else placed.get("row")
        result.append(_map_entry(step, row, card_id=card_id))
    return result


def _current_rows_by_card(items: list[dict], layout: dict, classification: Optional[dict]) -> dict:
    from flowgate.flow.workplan.plan import card_order as _order

    placed = dict(_order.started_card_rows(items, classification))
    for card_id, picked in (layout.get("cards") or {}).items():
        placed[card_id] = {"row": picked.get("row"), "report": picked.get("report")}
    return placed


def _rewrite_rows(doc: dict, current: list[dict], layout: dict, locale: str,
                  current_revision: int) -> list[dict]:
    """The rows a change-apply writes after the protected rows, with their future item_seq.

    edit_workflow_pending numbers a payload ``max(item_seq) + 1 + index`` and places it after
    the last protected row, so the numbers are known before the write: the projection runs
    on these virtual rows and the payload carries its result.
    """
    protected = protected_row_ids(current)
    next_seq = max((_int(x.get("item_seq")) for x in current), default=0)
    sort_base = max(
        (_int(x.get("sort_order")) for x in current if x.get("id") in protected), default=-1,
    ) + 1
    rows: list[dict] = []

    def add(row: dict) -> None:
        nonlocal next_seq
        next_seq += 1
        row.update({"item_seq": next_seq, "sort_order": sort_base + len(rows),
                    "status": "pending", "result_doc_id": None})
        rows.append(row)

    for entry in layout.get("entries") or []:
        if entry["kind"] == "foreign":
            stored = entry["row"]
            add({**{k: v for k, v in stored.items() if k not in ("item_seq", "sort_order")},
                 "kind": "foreign", "from_item_seq": _int(stored.get("item_seq"))})
            continue
        card = entry["card"]
        existing, report = entry.get("row"), entry.get("report")
        code = card["type"]
        add({
            "kind": "card", "role": "instruction", "card_id": card["card_id"],
            "plan_key": card["key"], "type": code,
            "label": (existing or {}).get("label") or _label(code, locale),
            "id": (existing or {}).get("id"), "from_item_seq": _int((existing or {}).get("item_seq")) if existing else None,
            "source_doc_id": doc.get("doc_id"), "source_revision_no": current_revision,
            "source_wp_card_id": card["card_id"],
        })
        report_code = AUTO_REPORT_MAP.get(code)
        if report_code:
            result_step = card.get("result_step") or {}
            add({
                "kind": "card", "role": "result", "card_id": card["card_id"],
                "plan_key": result_step.get("key") or f"{report_code}#{_int(card['step'].get('ordinal'))}",
                "type": report_code,
                "label": (report or {}).get("label") or _label(report_code, locale),
                "id": (report or {}).get("id"), "from_item_seq": _int((report or {}).get("item_seq")) if report else None,
                "source_doc_id": doc.get("doc_id"), "source_revision_no": current_revision,
                "source_wp_card_id": card["card_id"],
            })
    return rows


def _change_rows_by_card(current: list[dict], rewrite: list[dict],
                         layout: dict, classification: Optional[dict]) -> dict:
    from flowgate.flow.workplan.plan import card_order as _order

    placed = dict(_order.started_card_rows(current, classification))
    for row in rewrite:
        if row.get("kind") != "card":
            continue
        slot = placed.setdefault(row["card_id"], {"row": None, "report": None})
        slot["row" if row["role"] == "instruction" else "report"] = row
    return placed


def _card_plan_state(doc: dict, plan: dict, current: list[dict], classification: Optional[dict],
                     locale: str, current_revision: int) -> dict:
    """Everything keep and change need to decide and to show, computed once."""
    from flowgate.flow.workplan.plan import card_order as _order

    wp_doc_id = str(doc.get("doc_id") or "")
    layout = _order.reorder_layout(plan, current, wp_doc_id, classification)
    order_blocker = _order.check_started_prefix(plan, classification, current)
    rewrite = _rewrite_rows(doc, current, layout, locale, current_revision)
    protected = protected_row_ids(current)
    projected = [dict(x) for x in current if x.get("id") in protected] + [
        {**row, "id": None} for row in rewrite
    ]
    added = [
        {
            "item_seq": row["item_seq"], "type": row["type"], "label": row["label"],
            "status": "pending", "sort_order": row["sort_order"], "result_doc_id": None,
            "plan_key": row["plan_key"], "position": row["item_seq"],
            "source_wp_card_id": row["card_id"],
        }
        for row in rewrite if row.get("kind") == "card" and row.get("id") is None
    ]
    moved = [
        row for row in rewrite
        if row.get("kind") == "card" and row.get("role") == "instruction" and row.get("id") is not None
    ]
    before_rank = {
        row["id"]: rank for rank, row in enumerate(
            sorted(moved, key=lambda r: _int(r.get("from_item_seq")))
        )
    }
    reordered = [
        {"card_id": row["card_id"], "plan_key": row["plan_key"],
         "position_before": row.get("from_item_seq"), "position_after": row["item_seq"]}
        for rank, row in enumerate(moved) if before_rank.get(row["id"]) != rank
    ]
    return {
        "layout": layout, "order_blocker": order_blocker, "rewrite": rewrite,
        "projected": projected, "added": added, "reordered": reordered,
        "removed": layout.get("removed") or [],
        "structural": bool(added or reordered or layout.get("removed")),
        "keep_rows": _current_rows_by_card(current, layout, classification),
        "change_rows": _change_rows_by_card(current, rewrite, layout, classification),
    }


def _card_blockers(state: dict, legacy_blocker: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """(keep, change) refusals that come from the card order itself (O2-O4)."""
    order_code = (state.get("order_blocker") or {}).get("code")
    layout = state["layout"]
    keep = (
        legacy_blocker or order_code
        or ("order_differs" if layout.get("order_differs") else None)
        or ("orphan_plan_rows" if layout.get("removed") else None)
    )
    change = (
        legacy_blocker or order_code
        or ("foreign_rows_interleaved" if layout.get("interleaved") else None)
    )
    return keep, change


def _started_prefix_blocker(state: dict) -> Optional[str]:
    return (state.get("order_blocker") or {}).get("code")


def _card_apply_blockers(state: dict, steps: list[dict], current: list[dict], mode: str,
                         providers: Any, legacy_blocker: Optional[str]) -> dict:
    """(keep, change) refusals of a card-mode apply, with the maps they were judged on.

    The preview shows and the apply enforces this one answer, so an apply never succeeds
    where its preview said it could not (no target, nothing to fill, plan steps left
    without a row, or the card-order refusals).
    """
    keep_map = build_card_step_map(steps, state["keep_rows"])
    keep_projection = project(steps, keep_map, current, mode, providers, work_plan_backed=True)
    keep_target = suggest_target_seq(steps, keep_map, keep_projection["folded"], providers)
    change_map = build_card_step_map(steps, state["change_rows"])
    projection = project(steps, change_map, state["projected"], mode, providers, work_plan_backed=True)
    target_seq = suggest_target_seq(steps, change_map, projection["folded"], providers)
    # The acknowledgement comes first: until it is given the unresolved rows are what every
    # other answer below would be about.
    # A started card the plan moved or removed outranks everything after it too: no fill
    # value or row count changes that answer.
    card_keep, card_change = _card_blockers(state, None)
    keep = legacy_blocker or _started_prefix_blocker(state) or _preview_apply_blocker(
        sequence_decided=True, target_seq=keep_target, projection=keep_projection,
        has_unmatched_steps=bool(state["added"]),
    ) or card_keep
    base_change = _preview_apply_blocker(
        sequence_decided=True, target_seq=target_seq, projection=projection,
        has_unmatched_steps=False,
    )
    # Reordering, adding or removing rows is itself what a change-apply is for, so "nothing
    # to fill" does not stop it then.
    if base_change in {"nothing_to_fill", "no_target"} and state["structural"]:
        base_change = None
    change = legacy_blocker or _started_prefix_blocker(state) or base_change or card_change
    return {
        "keep": keep, "change": change, "keep_map": keep_map, "change_map": change_map,
        "projection": projection, "target_seq": target_seq,
    }


def _card_comparison(current: list[dict], state: dict) -> dict:
    return {
        "kept": {"count": len(current), "done_count": sum(_progress(x) != "pending" for x in current)},
        "added": {"count": len(state["added"]), "items": [{
            "position": x.get("position"), "type": x.get("type"),
            "label": x.get("label"), "plan_key": x.get("plan_key"),
            "card_id": x.get("source_wp_card_id"),
        } for x in state["added"]]},
        "not_deleted": {"count": 0, "items": []},
        "reordered": {"count": len(state["reordered"]), "items": state["reordered"]},
        "removed": {"count": len(state["removed"]), "items": [_row_view(r) for r in state["removed"]]},
    }


def _payload_item(row: dict, projection: dict, provider_registry: dict) -> dict:
    """One edit_workflow_pending item for a rewritten row (O3)."""
    if row.get("kind") == "foreign":
        item = {
            key: row.get(key) for key in (
                "type", "label", "note", "source_doc_id", "source_revision_no",
                "provider_id", "provider_display_name", "review_count",
                "reviewer_provider_id", "reviewer_provider_display_name",
                "pre_instruction_text", "source_wp_card_id",
            )
        }
        item["item_id"] = row.get("id")
        item["review_count"] = _int(item.get("review_count"))
        return item
    key = str(row["item_seq"])
    provider_id = projection["provider_overrides"].get(key)
    provider = provider_registry.get(str(provider_id)) if provider_id else None
    item = {
        "type": row["type"], "label": row["label"],
        "note": projection["note_overrides"].get(key, ""),
        "source_doc_id": row["source_doc_id"], "source_revision_no": row["source_revision_no"],
        "provider_id": provider_id,
        "provider_display_name": (
            str(provider.get("display_name") or provider.get("name") or provider_id)
            if provider is not None else None
        ),
        "review_count": projection["review_count_overrides"].get(key, 0),
        "reviewer_provider_id": projection["reviewer_overrides"].get(key),
        "reviewer_provider_display_name": projection["reviewer_display_names"].get(key),
        "pre_instruction_text": projection["pre_instruction_texts"].get(key),
        "pre_instruction_attachment": projection["pre_instruction_attachments"].get(key),
        "source_wp_card_id": row["card_id"],
    }
    if row.get("id") is not None:
        item["item_id"] = row["id"]
    return item


def _card_preview(*, doc: dict, plan: dict, providers: Any, mode: str, locale: str,
                  sequence: dict, current: list[dict], card_classification: Optional[dict],
                  legacy_blocker: Optional[str], legacy_acknowledged: bool) -> dict:
    """preview once this plan has rows in the sequence."""
    steps = list(plan.get("steps") or [])
    revision = _int(doc.get("revision_no"))
    state = _card_plan_state(doc, plan, current, card_classification, locale, revision)
    unplaceable = [
        str(step.get("key") or "") for step in steps
        if str(step.get("type") or "").upper() not in WORK_PLAN_STEP_TYPES
    ]
    checked = _card_apply_blockers(state, steps, current, mode, providers, legacy_blocker)
    keep_map, change_map = checked["keep_map"], checked["change_map"]
    projection, target_seq = checked["projection"], checked["target_seq"]
    keep_blocker, change_blocker = checked["keep"], checked["change"]
    after = {
        row.get("plan_key"): row["item_seq"]
        for row in state["rewrite"] if row.get("kind") == "card"
    }
    preview_map = []
    for row in keep_map:
        view = {**row, "position_after_apply": row.get("item_seq")}
        if row.get("status") in (None, "pending", "unmatched") and row.get("key") in after:
            view["position_after_apply"] = after[row["key"]]
        if not row.get("matched") and row.get("key") in after:
            view["status"] = "to_be_added"
        preview_map.append(view)
    warnings = build_warnings(
        plan_steps=steps, step_map=keep_map, provider_registry=providers,
        projection=projection, sequence_decided=True, added=state["added"],
        extra_item_seqs=[], unplaceable_keys=unplaceable,
        order_differs_keys=state["layout"].get("order_differs_keys") or [],
        wp_review_status=doc.get("doc_review_status"), unmatched_keys=[],
        locale=locale, card_classification=card_classification,
        legacy_acknowledged=legacy_acknowledged, order_blocker=state["order_blocker"],
        orphan_rows=state["removed"], interleaved_rows=state["layout"].get("interleaved"),
    )
    target = next((x for x in state["projected"] if x.get("item_seq") == target_seq), None)
    unresolved = (card_classification or {}).get("unresolved_started") or []
    return {
        "ok": True, "wp_doc_id": doc.get("doc_id"),
        "wp_revision_no": revision,
        "wp_review_status": doc.get("doc_review_status"), "instruction_mode": mode,
        "workflow": {
            "owner_doc_id": doc.get("target_id") or doc.get("triggered_by"),
            "sequence_id": sequence.get("id"),
            "decided": True, "workflow_tag": build_workflow_tag(sequence, current),
            "current_items": current,
        },
        "comparison": _card_comparison(current, state), "step_map": preview_map,
        "fill_preview": {
            "target_seq": target_seq,
            "target_key": next((x.get("key") for x in change_map if x.get("item_seq") == target_seq), None),
            "target_label": (target or {}).get("label"), **projection,
            "default_note": str((plan.get("defaults") or {}).get("note") or "").strip(),
        },
        "warnings": warnings,
        "can_apply": change_blocker is None,
        "can_apply_without_workflow": keep_blocker is None,
        "can_apply_with_workflow": change_blocker is None,
        "can_change_workflow": True,
        "apply_blockers": {"keep_workflow": keep_blocker, "change_workflow": change_blocker},
        "acknowledgement_required": ["legacy_card_unresolved"] if unresolved else [],
        "started_card_ids": list((card_classification or {}).get("started_card_ids") or []),
    }
