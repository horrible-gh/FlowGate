"""Work-plan apply/preview service.

Mappings are rebuilt per request; the WP canonical body is never changed by apply.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.flow.workflow.repository.workflow_sequences import is_started_row, protected_row_ids
from flowgate.infra.db.connection import get_store
from flowgate.workspace.document.core.constants import WORK_PLAN_PAIR_MAP, WORK_PLAN_STEP_TYPES

# The definitions below were moved to the apply_* modules of this folder; every name stays importable from here.
from flowgate.flow.workplan.plan.apply_projection import (  # noqa: F401
    APPLICATIONS_DEFAULT_LIMIT, APPLICATIONS_MAX_LIMIT, ApplyConflict, BLOCKER_CODES, INSTRUCTION_MODES,
    WARNING_CODES, WARNING_SEVERITY, WORKFLOW_TAG_DIGEST_MOD, _COPY, _first_pair_after, _int, _ordered, _poured_block,
    _progress, _registry, _slot_pool, _usable_note, _usable_provider, build_step_map, build_workflow_tag, project,
    suggest_target_seq,
)
from flowgate.flow.workplan.plan.apply_warnings import (  # noqa: F401
    _classify_cards, _comparison, _extra_items, _label, _legacy_acknowledged, _missing_items, _order_differs,
    _preview_apply_blocker, _row_view, _sequence, _warning, build_warnings,
)
from flowgate.flow.workplan.plan.apply_cards import (  # noqa: F401
    _card_apply_blockers, _card_blockers, _card_comparison, _card_mode, _card_plan_state, _card_preview,
    _change_rows_by_card, _current_rows_by_card, _map_entry, _payload_item, _rewrite_rows, _started_prefix_blocker,
    build_card_step_map,
)


def preview(*, doc: dict, plan: dict, providers: Any,
            instruction_mode: str, locale: str = "ko",
            acknowledged_codes: Optional[Iterable[str]] = None) -> dict:
    mode = instruction_mode if instruction_mode in INSTRUCTION_MODES else "auto_approved"
    owner = doc.get("target_id") or doc.get("triggered_by")
    sequence, current = _sequence(owner)
    steps = list(plan.get("steps") or [])
    card_classification = _classify_cards(doc, plan, current)
    unresolved = (card_classification or {}).get("unresolved_started") or []
    legacy_acknowledged = _legacy_acknowledged(acknowledged_codes)
    # both apply modes wait for the person's confirmation.
    legacy_blocker = "legacy_card_unresolved" if unresolved and not legacy_acknowledged else None
    if sequence is not None and _card_mode(doc, current):
        return _card_preview(
            doc=doc, plan=plan, providers=providers, mode=mode, locale=locale,
            sequence=sequence, current=current, card_classification=card_classification,
            legacy_blocker=legacy_blocker, legacy_acknowledged=legacy_acknowledged,
        )
    added, unplaceable = _missing_items(steps, current, locale, doc.get("doc_id"))
    current_mapping = build_step_map(steps, current, doc.get("doc_id"))
    current_projection = project(steps, current_mapping, current, mode, providers, work_plan_backed=True)
    current_target_seq = suggest_target_seq(
        steps, current_mapping, current_projection["folded"], providers,
    )
    keep_blocker = _preview_apply_blocker(
        sequence_decided=sequence is not None,
        target_seq=current_target_seq,
        projection=current_projection,
        has_unmatched_steps=bool(added),
    ) or legacy_blocker
    projected_items = current + added
    mapping = build_step_map(steps, projected_items, doc.get("doc_id"))
    projection = project(steps, mapping, projected_items, mode, providers, work_plan_backed=True)
    target_seq = suggest_target_seq(steps, mapping, projection["folded"], providers)
    change_blocker = _preview_apply_blocker(
        sequence_decided=True,
        target_seq=target_seq,
        projection=projection,
        has_unmatched_steps=False,
    ) or legacy_blocker
    by_seq = {_int(x.get("item_seq")): x for x in projected_items}
    current_max = max((_int(x.get("item_seq")) for x in current), default=0)
    preview_map = []
    for row in mapping:
        view = {**row, "position_after_apply": row.get("item_seq")}
        if row.get("matched") and _int(row.get("item_seq")) > current_max:
            view.update({"matched": False, "item_seq": None, "status": "to_be_added"})
        preview_map.append(view)
    warnings = build_warnings(
        plan_steps=steps, step_map=mapping, provider_registry=providers,
        projection=projection, sequence_decided=sequence is not None, added=added,
        extra_item_seqs=_extra_items(steps, current), unplaceable_keys=unplaceable,
        order_differs_keys=_order_differs(mapping),
        wp_review_status=doc.get("doc_review_status"), unmatched_keys=[],
        skipped_done_item_seqs=_slot_pool(projected_items, doc.get("doc_id"))[1],
        locale=locale, card_classification=card_classification,
        legacy_acknowledged=legacy_acknowledged,
    )
    target = by_seq.get(target_seq or -1)
    return {
        "ok": True, "wp_doc_id": doc.get("doc_id"),
        "wp_revision_no": _int(doc.get("revision_no")),
        "wp_review_status": doc.get("doc_review_status"), "instruction_mode": mode,
        "workflow": {
            "owner_doc_id": owner, "sequence_id": sequence.get("id") if sequence else None,
            "decided": sequence is not None, "workflow_tag": build_workflow_tag(sequence, current),
            "current_items": current,
        },
        "comparison": _comparison(steps, current, added), "step_map": preview_map,
        "fill_preview": {
            "target_seq": target_seq,
            "target_key": next((x.get("key") for x in mapping if x.get("item_seq") == target_seq), None),
            "target_label": (target or {}).get("label"), **projection,
            "default_note": str((plan.get("defaults") or {}).get("note") or "").strip(),
        },
        "warnings": warnings,
        "can_apply": change_blocker is None,
        "can_apply_without_workflow": keep_blocker is None,
        "can_apply_with_workflow": change_blocker is None,
        "can_change_workflow": True,
        "apply_blockers": {
            "keep_workflow": keep_blocker,
            "change_workflow": change_blocker,
        },
        # codes the apply request must carry in acknowledged_codes.
        "acknowledgement_required": ["legacy_card_unresolved"] if unresolved else [],
    }


def _apply_conflict_from(exc: Exception, doc: dict) -> Optional[ApplyConflict]:
    """The 409 a change-apply answers when the shared sequence save refuses."""
    from flowgate.flow.workplan.plan import card_identity as _cards
    from flowgate.flow.workplan.plan import card_order as _order
    from flowgate.flow.workflow.decision.service import SequenceChanged

    if isinstance(exc, SequenceChanged):
        return ApplyConflict("workflow_changed", {
            "code": "workflow_changed", "sent_workflow_tag": exc.expected,
            "current_workflow_tag": exc.current,
        })
    if isinstance(exc, _order.PlanOrderBlocked):
        return ApplyConflict(exc.code, {**exc.detail, "code": exc.code, "wp_doc_id": doc.get("doc_id")})
    if isinstance(exc, _order.PlanOrderViolation):
        return ApplyConflict("plan_order_violation", {
            "code": "plan_order_violation", "wp_doc_id": doc.get("doc_id"), "detail": exc.detail,
        })
    if isinstance(exc, _cards.LegacyCardUnresolved):
        return ApplyConflict("legacy_card_unresolved", {
            "code": "legacy_card_unresolved", "wp_doc_id": doc.get("doc_id"),
            "rows": exc.rows, "acknowledge_code": "legacy_card_unresolved",
        })
    return None


def _card_apply(*, doc: dict, owner_doc: dict, plan: dict, plan_path: Path, providers: Any,
                mode: str, change_workflow: bool, applied_by: str, locale: str,
                acknowledged_codes: Optional[Iterable[str]], sequence: dict, current: list[dict],
                before_tag: str, current_revision: int, card_classification: Optional[dict],
                legacy_acknowledged: bool) -> dict:
    """apply once this plan has rows in the sequence.

    keep: refused while the plan's rows are out of card order or a row serves no card (O4);
    otherwise the projection lands on the rows that serve each card, which also record it.
    change: the plan's unprotected rows are rewritten in card order — cards that have a row
    reuse it, new cards get one at their plan position, orphans go — through the shared
    sequence save (protected rows stay, workflow tag CAS, post-write card-order check,
    AC archive, wf_done reopen). A started card the plan moved or removed refuses both.
    """
    from flowgate.flow.workplan.plan import card_identity as _cards
    from flowgate.flow.workplan.plan import card_order as _order

    owner_id = owner_doc.get("doc_id")
    steps = list(plan.get("steps") or [])
    state = _card_plan_state(doc, plan, current, card_classification, locale, current_revision)
    # The same refusals the preview shows (the unresolved legacy rows were refused or
    # acknowledged by the caller).
    checked = _card_apply_blockers(state, steps, current, mode, providers, None)
    blocker = checked["change"] if change_workflow else checked["keep"]
    if blocker:
        order_blocker = state.get("order_blocker") or {}
        detail: dict = {"code": blocker, "wp_doc_id": doc.get("doc_id")}
        if blocker == order_blocker.get("code"):
            detail.update({k: v for k, v in order_blocker.items() if k != "code"})
        elif blocker == "order_differs":
            detail["keys"] = state["layout"].get("order_differs_keys") or []
        elif blocker == "orphan_plan_rows":
            detail["rows"] = [_row_view(row) for row in state["removed"]]
        elif blocker == "foreign_rows_interleaved":
            detail["rows"] = [_row_view(row) for row in state["layout"].get("interleaved") or []]
        elif blocker == "unmatched_plan_steps":
            detail["keys"] = [str(row.get("key")) for row in checked["keep_map"] if not row.get("matched")]
        raise ApplyConflict(blocker, detail)

    provider_registry = _registry(providers)
    backfilled: list = []
    added: list[dict] = []
    if change_workflow:
        mapping = build_card_step_map(steps, state["change_rows"])
        projection = project(steps, mapping, state["projected"], mode, providers, work_plan_backed=True)
        payload = [_payload_item(row, projection, provider_registry) for row in state["rewrite"]]
        # A protected report row (right after a started instruction) is not rewritten; it
        # takes the projected settings in place, as the echo of its own row id.
        protected = protected_row_ids(current)
        for row in current:
            key = str(_int(row.get("item_seq")))
            if row.get("id") not in protected or is_started_row(row):
                continue
            if _int(row.get("item_seq")) not in set(projection["execution_item_seqs"]):
                continue
            provider_id = projection["provider_overrides"].get(key)
            provider = provider_registry.get(str(provider_id)) if provider_id else None
            payload.append({
                "item_id": row["id"], "type": row.get("type"), "label": row.get("label") or "",
                "note": projection["note_overrides"].get(key, ""),
                "provider_id": provider_id,
                "provider_display_name": (
                    str(provider.get("display_name") or provider.get("name") or provider_id)
                    if provider is not None else None
                ),
                "review_count": projection["review_count_overrides"].get(key, 0),
                "reviewer_provider_id": projection["reviewer_overrides"].get(key),
                "reviewer_provider_display_name": projection["reviewer_display_names"].get(key),
            })
        from flowgate.flow.workflow.decision.service import edit_workflow_pending

        try:
            with get_store().transaction():
                if card_classification is not None:
                    backfilled = _cards.record_backfill(
                        sequence["id"], card_classification,
                        wp_doc_id=str(doc.get("doc_id") or ""),
                        acknowledged_codes=acknowledged_codes,
                    )
                edit_workflow_pending(
                    owner_id, payload,
                    expected_workflow_tag=before_tag,
                    expected_plan={
                        "wp_doc_id": doc.get("doc_id"), "wp_revision_no": current_revision,
                        "mode": "apply_change",
                    },
                    applied_by=applied_by, locale=locale,
                    acknowledged_codes=acknowledged_codes,
                    record_application=False,
                )
        except Exception as exc:  # noqa: BLE001 — translated or re-raised as is
            conflict = _apply_conflict_from(exc, doc)
            if conflict is None:
                raise
            raise conflict from exc
        added = state["added"]
        sequence, current = _sequence(owner_id)
        # The run-to-end target of a live continuous run follows the new item_seq values.
        try:
            from flowgate.ai.invoke import service as _ai_invoke

            _ai_invoke.rebase_active_to_end(owner_doc.get("group_id"), owner_id)
        except Exception:  # noqa: BLE001 — best effort, like the approval expansion
            pass
        classification_after = _classify_cards(doc, plan, current)
        layout_after = _order.reorder_layout(plan, current, str(doc.get("doc_id") or ""), classification_after)
        mapping = build_card_step_map(steps, _current_rows_by_card(current, layout_after, classification_after))
        projection = project(steps, mapping, current, mode, providers, work_plan_backed=True)
    else:
        mapping = build_card_step_map(steps, state["keep_rows"])
        projection = project(steps, mapping, current, mode, providers, work_plan_backed=True)
        card_of_seq = {
            _int(row.get("item_seq")): row.get("card_id") for row in mapping if row.get("matched")
        }
        snapshot_seqs = (
            set(projection["execution_item_seqs"])
            | {int(value) for value in projection["provider_overrides"]}
            | {int(value) for value in projection["note_overrides"]}
        )
        protected_ids = protected_row_ids(current)
        with get_store().transaction():
            if card_classification is not None:
                backfilled = _cards.record_backfill(
                    sequence["id"], card_classification,
                    wp_doc_id=str(doc.get("doc_id") or ""),
                    acknowledged_codes=acknowledged_codes,
                )
            for item in current:
                item_seq = _int(item.get("item_seq"))
                if item_seq not in snapshot_seqs or _progress(item) != "pending":
                    continue
                key = str(item_seq)
                provider_id = projection["provider_overrides"].get(key)
                provider = provider_registry.get(str(provider_id)) if provider_id else None
                provider_display_name = (
                    str(provider.get("display_name") or provider.get("name") or provider_id)
                    if provider is not None else None
                )
                if item.get("id") in protected_ids:
                    db_wfseq.update_sequence_item_echo_settings(
                        item["id"], sequence["id"],
                        note=projection["note_overrides"].get(key, ""),
                        provider_id=provider_id,
                        provider_display_name=provider_display_name,
                        review_count=projection["review_count_overrides"].get(key, 0),
                        reviewer_provider_id=projection["reviewer_overrides"].get(key),
                        reviewer_provider_display_name=projection["reviewer_display_names"].get(key),
                    )
                    continue
                db_wfseq.update_sequence_item_plan_snapshot(
                    item["id"],
                    note=projection["note_overrides"].get(key, ""),
                    source_doc_id=doc.get("doc_id"),
                    source_revision_no=current_revision,
                    provider_id=provider_id,
                    provider_display_name=provider_display_name,
                    review_count=projection["review_count_overrides"].get(key, 0),
                    reviewer_provider_id=projection["reviewer_overrides"].get(key),
                    reviewer_provider_display_name=projection["reviewer_display_names"].get(key),
                    pre_instruction_text=projection["pre_instruction_texts"].get(key),
                    pre_instruction_attachment=projection["pre_instruction_attachments"].get(key),
                    source_wp_card_id=card_of_seq.get(item_seq),
                )
        sequence, current = _sequence(owner_id)

    target_seq = suggest_target_seq(steps, mapping, projection["folded"], providers)
    unmatched = [str(x.get("key")) for x in mapping if not x.get("matched")] if not change_workflow else []
    unplaceable = [
        str(step.get("key") or "") for step in steps
        if str(step.get("type") or "").upper() not in WORK_PLAN_STEP_TYPES
    ]
    warnings = build_warnings(
        plan_steps=steps, step_map=mapping, provider_registry=providers,
        projection=projection, sequence_decided=True, added=added,
        extra_item_seqs=[], unplaceable_keys=unplaceable,
        order_differs_keys=[], wp_review_status=doc.get("doc_review_status"),
        unmatched_keys=unmatched, locale=locale, card_classification=card_classification,
        legacy_acknowledged=legacy_acknowledged,
    )
    after_tag = build_workflow_tag(sequence, current)
    target = next((x for x in current if _int(x.get("item_seq")) == target_seq), {})
    applied_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    workflow_changed = after_tag != before_tag and change_workflow
    fill = {
        "source_doc_id": doc.get("doc_id"), "source_revision_no": current_revision,
        "instruction_mode": mode, "target_seq": target_seq,
        "target_type": target.get("type"), "target_label": target.get("label"),
        "provider_overrides": projection["provider_overrides"],
        "note_overrides": projection["note_overrides"],
        "review_count_overrides": projection["review_count_overrides"],
        "reviewer_overrides": projection["reviewer_overrides"],
        "reviewer_display_names": projection["reviewer_display_names"],
        "pre_instruction_texts": projection["pre_instruction_texts"],
        "pre_instruction_attachments": projection["pre_instruction_attachments"],
        "execution_item_seqs": projection["execution_item_seqs"],
        "default_note": str((plan.get("defaults") or {}).get("note") or "").strip(),
        "filled_item_seqs": projection["filled_item_seqs"],
        "folded": projection["folded"], "unfilled": projection["unfilled"],
    }
    history = {
        "applied_at": applied_at, "applied_by": applied_by,
        "wp_revision_no": current_revision, "instruction_mode": mode,
        "workflow_changed": workflow_changed, "workflow_tag_before": before_tag,
        "workflow_tag_after": after_tag,
        "added_item_seqs": [_int(x.get("item_seq")) for x in added],
        "filled_item_seqs": projection["filled_item_seqs"], "target_seq": target_seq,
        "warning_codes": [x["code"] for x in warnings],
    }
    if change_workflow:
        history["reordered"] = state["reordered"]
        history["removed_item_seqs"] = [_int(row.get("item_seq")) for row in state["removed"]]
    if backfilled:
        history["card_backfill"] = [[item_id, value] for item_id, value in backfilled]
    append_application(plan_path, str(doc.get("doc_id")), history)
    return {
        "ok": True, "applied_at": applied_at, "applied_by": applied_by,
        "wp_doc_id": doc.get("doc_id"), "wp_revision_no": current_revision,
        "workflow_changed": workflow_changed,
        "workflow": {"owner_doc_id": owner_id, "sequence_id": sequence.get("id") if sequence else None},
        "workflow_tag": after_tag, "added_items": added, "step_map": mapping,
        "fill": fill, "warnings": warnings,
        "reordered": state["reordered"] if change_workflow else [],
        "removed_items": [_row_view(row) for row in state["removed"]] if change_workflow else [],
    }


def _applications_path(plan_path: Path, doc_id: str) -> Path:
    return Path(plan_path).with_name(f"{str(doc_id).rsplit('.', 1)[-1]}_applications.jsonl")


def append_application(plan_path: Path, doc_id: str, row: dict) -> None:
    path = _applications_path(plan_path, doc_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with document_write_ports.write_paths([path]), path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def read_applications(plan_path: Path, doc_id: str, limit: int = APPLICATIONS_DEFAULT_LIMIT) -> dict:
    limit = max(1, min(_int(limit, APPLICATIONS_DEFAULT_LIMIT), APPLICATIONS_MAX_LIMIT))
    path = _applications_path(plan_path, doc_id)
    if not path.exists():
        return {"ok": True, "total": 0, "items": [], "broken_lines": 0}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return {"ok": True, "total": 0, "items": [], "broken_lines": 1}
    readable, broken = [], 0
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                readable.append(row)
            else:
                broken += 1
        except (json.JSONDecodeError, ValueError):
            broken += 1
    return {"ok": True, "total": len(readable), "items": list(reversed(readable))[:limit],
            "broken_lines": broken}


def apply(*, doc: dict, owner_doc: dict, plan: dict, plan_path: Path, providers: Any,
          instruction_mode: str, change_workflow: bool, workflow_tag: str,
          wp_revision_no: int, applied_by: str, locale: str = "ko",
          acknowledged_codes: Optional[Iterable[str]] = None) -> dict:
    mode = instruction_mode if instruction_mode in INSTRUCTION_MODES else "auto_approved"
    owner_id = owner_doc.get("doc_id")
    sequence, current = _sequence(owner_id)
    before_tag = build_workflow_tag(sequence, current)
    if workflow_tag != before_tag:
        raise ApplyConflict("workflow_changed", {
            "code": "workflow_changed", "sent_workflow_tag": workflow_tag,
            "current_workflow_tag": before_tag,
        })
    current_revision = _int(doc.get("revision_no"))
    if _int(wp_revision_no) != current_revision:
        raise ApplyConflict("wp_changed", {
            "code": "wp_changed", "sent_wp_revision_no": _int(wp_revision_no),
            "current_wp_revision_no": current_revision,
        })
    # keep and change both reflect the plan onto the sequence, so
    # a started legacy row whose card cannot be proven refuses the apply before anything is
    # written, until the person acknowledges it (``acknowledged_codes``).
    card_classification = _classify_cards(doc, plan, current) if sequence is not None else None
    unresolved = (card_classification or {}).get("unresolved_started") or []
    legacy_acknowledged = _legacy_acknowledged(acknowledged_codes)
    if unresolved and not legacy_acknowledged:
        raise ApplyConflict("legacy_card_unresolved", {
            "code": "legacy_card_unresolved", "wp_doc_id": doc.get("doc_id"),
            "rows": unresolved, "acknowledge_code": "legacy_card_unresolved",
        })
    steps = list(plan.get("steps") or [])
    # a plan saved before the retirement may still hold T2 (→ TR2) cards. Applying it
    # would pour new T2 instructions onto the sequence, so it is refused before anything is written.
    from flowgate.delivery.report.tr2 import retirement  # noqa: PLC0415
    retired_keys = [s.get("key") for s in steps if retirement.is_retired_type(s.get("type"))]
    if retired_keys:
        raise ApplyConflict(retirement.RETIRED_CODE, {
            "code": retirement.RETIRED_CODE, "wp_doc_id": doc.get("doc_id"), "keys": retired_keys,
        })
    if sequence is not None and _card_mode(doc, current):
        return _card_apply(
            doc=doc, owner_doc=owner_doc, plan=plan, plan_path=plan_path, providers=providers,
            mode=mode, change_workflow=change_workflow, applied_by=applied_by, locale=locale,
            acknowledged_codes=acknowledged_codes, sequence=sequence, current=current,
            before_tag=before_tag, current_revision=current_revision,
            card_classification=card_classification, legacy_acknowledged=legacy_acknowledged,
        )
    proposed, unplaceable = _missing_items(steps, current, locale, doc.get("doc_id"))
    if change_workflow:
        for item in proposed:
            item["source_doc_id"] = doc.get("doc_id")
            item["source_revision_no"] = current_revision
    projected_items = list(current) + (list(proposed) if change_workflow else [])
    mapping = build_step_map(steps, projected_items, doc.get("doc_id"))
    projection = project(steps, mapping, projected_items, mode, providers, work_plan_backed=True)
    provider_registry = _registry(providers)
    # the card each mapped row now serves — recorded with the snapshot
    # (a set's result step carries its instruction's card id).
    card_of_seq = {
        _int(row.get("item_seq")): step.get("card_id")
        for step, row in zip(steps, mapping) if row.get("matched")
    }
    added = []
    backfilled: list = []
    # One transaction for the whole reflection: the card-id backfill (and the acknowledged
    # unresolved markers), the added rows and the plan snapshot land together or not at all.
    with get_store().transaction():
        if card_classification is not None:
            from flowgate.flow.workplan.plan import card_identity as work_plan_card_identity

            backfilled = work_plan_card_identity.record_backfill(
                sequence["id"],
                card_classification,
                wp_doc_id=str(doc.get("doc_id") or ""),
                acknowledged_codes=acknowledged_codes,
            )
        if change_workflow and proposed:
            with get_store().transaction():
                if sequence is None:
                    db_wfseq.insert_sequence(owner_id)
                    sequence = db_wfseq.get_sequence_by_doc_id(owner_id)
                for item in proposed:
                    item_seq = _int(item.get("item_seq"))
                    key = str(item_seq)
                    provider_id = projection["provider_overrides"].get(key)
                    provider = provider_registry.get(str(provider_id)) if provider_id else None
                    db_wfseq.insert_sequence_item(
                        sequence_id=sequence["id"], item_seq=item_seq,
                        type_=str(item.get("type") or ""), label=str(item.get("label") or ""),
                        doc_class=str(owner_doc.get("type_code") or "R"),
                        sort_order=_int(item.get("sort_order")),
                        note=projection["note_overrides"].get(key, ""),
                        provider_id=provider_id,
                        provider_display_name=(
                            str(provider.get("display_name") or provider.get("name") or provider_id)
                            if provider is not None else None
                        ),
                        source_doc_id=doc.get("doc_id"),
                        source_revision_no=current_revision,
                        review_count=projection["review_count_overrides"].get(key, 0),
                        reviewer_provider_id=projection["reviewer_overrides"].get(key),
                        reviewer_provider_display_name=projection["reviewer_display_names"].get(key),
                        pre_instruction_text=projection["pre_instruction_texts"].get(key),
                        pre_instruction_attachment=projection["pre_instruction_attachments"].get(key),
                        source_wp_card_id=item.get("source_wp_card_id"),
                    )
                added = proposed
            sequence, current = _sequence(owner_id)

        # Apply and preview share the projection above.  Snapshot it onto every still-pending
        # effective row, including rows that already existed before this apply.  The auto-handled
        # instruction source is included in execution_item_seqs so stale metadata is cleared there
        # while its review policy lands on the paired result.  Rows just inserted above already
        # carry the same projected values from insert_sequence_item, so they are excluded here —
        # both to avoid a redundant second write and because a freshly-inserted row's `id` is only
        # guaranteed once it is truly re-read back from storage.
        added_seqs = {_int(x.get("item_seq")) for x in added}
        snapshot_seqs = (
            set(projection["execution_item_seqs"])
            | {int(value) for value in projection["provider_overrides"]}
            | {int(value) for value in projection["note_overrides"]}
        ) - added_seqs
        if sequence is not None and snapshot_seqs:
            # a protected pending row — the report right after a started
            # instruction — keeps its identity (source_doc_id/source_revision_no/card id) and
            # position. It only takes the execution settings, in place, through the same
            # query a protected echo uses.
            protected_ids = protected_row_ids(current)
            with get_store().transaction():
                for item in current:
                    item_seq = _int(item.get("item_seq"))
                    if item_seq not in snapshot_seqs or _progress(item) != "pending":
                        continue
                    key = str(item_seq)
                    provider_id = projection["provider_overrides"].get(key)
                    provider = provider_registry.get(str(provider_id)) if provider_id else None
                    provider_display_name = (
                        str(provider.get("display_name") or provider.get("name") or provider_id)
                        if provider is not None else None
                    )
                    if item.get("id") in protected_ids:
                        db_wfseq.update_sequence_item_echo_settings(
                            item["id"], sequence["id"],
                            note=projection["note_overrides"].get(key, ""),
                            provider_id=provider_id,
                            provider_display_name=provider_display_name,
                            review_count=projection["review_count_overrides"].get(key, 0),
                            reviewer_provider_id=projection["reviewer_overrides"].get(key),
                            reviewer_provider_display_name=projection["reviewer_display_names"].get(key),
                        )
                        continue
                    db_wfseq.update_sequence_item_plan_snapshot(
                        item["id"],
                        note=projection["note_overrides"].get(key, ""),
                        source_doc_id=doc.get("doc_id"),
                        source_revision_no=current_revision,
                        provider_id=provider_id,
                        provider_display_name=provider_display_name,
                        review_count=projection["review_count_overrides"].get(key, 0),
                        reviewer_provider_id=projection["reviewer_overrides"].get(key),
                        reviewer_provider_display_name=projection["reviewer_display_names"].get(key),
                        pre_instruction_text=projection["pre_instruction_texts"].get(key),
                        pre_instruction_attachment=projection["pre_instruction_attachments"].get(key),
                        source_wp_card_id=card_of_seq.get(item_seq),
                    )
            sequence, current = _sequence(owner_id)
    target_seq = suggest_target_seq(steps, mapping, projection["folded"], providers)
    unmatched = [str(x.get("key")) for x in mapping if not x.get("matched")] if not change_workflow else []
    warnings = build_warnings(
        plan_steps=steps, step_map=mapping, provider_registry=providers,
        projection=projection, sequence_decided=sequence is not None, added=added,
        extra_item_seqs=_extra_items(steps, current), unplaceable_keys=unplaceable,
        order_differs_keys=_order_differs(mapping), wp_review_status=doc.get("doc_review_status"),
        unmatched_keys=unmatched,
        skipped_done_item_seqs=_slot_pool(projected_items, doc.get("doc_id"))[1],
        locale=locale, card_classification=card_classification,
        legacy_acknowledged=legacy_acknowledged,
    )
    after_tag = build_workflow_tag(sequence, current)
    target = next((x for x in current if _int(x.get("item_seq")) == target_seq), {})
    applied_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    fill = {
        "source_doc_id": doc.get("doc_id"), "source_revision_no": current_revision,
        "instruction_mode": mode, "target_seq": target_seq,
        "target_type": target.get("type"), "target_label": target.get("label"),
        "provider_overrides": projection["provider_overrides"],
        "note_overrides": projection["note_overrides"],
        "review_count_overrides": projection["review_count_overrides"],
        "reviewer_overrides": projection["reviewer_overrides"],
        "reviewer_display_names": projection["reviewer_display_names"],
        "pre_instruction_texts": projection["pre_instruction_texts"],
        "pre_instruction_attachments": projection["pre_instruction_attachments"],
        "execution_item_seqs": projection["execution_item_seqs"],
        "default_note": str((plan.get("defaults") or {}).get("note") or "").strip(),
        "filled_item_seqs": projection["filled_item_seqs"],
        "folded": projection["folded"], "unfilled": projection["unfilled"],
    }
    history = {
        "applied_at": applied_at, "applied_by": applied_by,
        "wp_revision_no": current_revision, "instruction_mode": mode,
        "workflow_changed": bool(added), "workflow_tag_before": before_tag,
        "workflow_tag_after": after_tag,
        "added_item_seqs": [_int(x.get("item_seq")) for x in added],
        "filled_item_seqs": projection["filled_item_seqs"], "target_seq": target_seq,
        "warning_codes": [x["code"] for x in warnings],
    }
    if backfilled:
        # which legacy rows got their card id (or retired marker) here.
        history["card_backfill"] = [[item_id, value] for item_id, value in backfilled]
    append_application(plan_path, str(doc.get("doc_id")), history)
    return {
        "ok": True, "applied_at": applied_at, "applied_by": applied_by,
        "wp_doc_id": doc.get("doc_id"), "wp_revision_no": current_revision,
        "workflow_changed": bool(added),
        "workflow": {"owner_doc_id": owner_id, "sequence_id": sequence.get("id") if sequence else None},
        "workflow_tag": after_tag, "added_items": added, "step_map": mapping,
        "fill": fill, "warnings": warnings,
    }
