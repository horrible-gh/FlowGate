"""Poured-plan handling of the decision service: the check that a poured plan is still current, its
application record, the start of a sequence created from a plan and the execution metadata a
pending edit keeps."""
from __future__ import annotations

from typing import Optional

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.flow.workflow.repository.workflow_sequences import is_started_row
from flowgate.flow.workflow.decision.service import PlanRevisionChanged, _log
from flowgate.flow.workflow.decision.sequence_query import _compare_plan_revision


def _verify_expected_plan(expected_plan: Optional[dict]) -> Optional[dict]:
    """Verify the poured plan is still at the revision it was.

    ``expected_plan`` rides only on a save that pours a plan. An ordinary sequence edit that
    pours nothing has no snapshot to compare, so its absence is normal and this checks nothing.

    The row's own ``source_revision_no`` cannot stand in: once poured, a row keeps carrying its
    origin forever, so the next ordinary edit sends that stale number straight back.
    "Which plan is THIS save pouring?" has to be stated by the request itself.
    """
    if not expected_plan:
        return None
    wp_doc_id = str(expected_plan.get("wp_doc_id") or "").strip()
    if not wp_doc_id:
        raise ValueError("invalid_expected_plan:wp_doc_id is required")
    sent = expected_plan.get("wp_revision_no")
    if sent is None:
        raise ValueError("invalid_expected_plan:wp_revision_no is required")
    try:
        sent_no = int(sent)
    except (TypeError, ValueError):
        raise ValueError("invalid_expected_plan:wp_revision_no must be an integer")
    plan_doc, current_no, is_current = _compare_plan_revision(wp_doc_id, sent_no)
    if plan_doc is None:
        raise ValueError(f"plan_not_found:{wp_doc_id}")
    if not is_current:
        raise PlanRevisionChanged(wp_doc_id, sent_no, int(current_no or 0))
    return plan_doc


def _load_plan_body(plan_doc: dict) -> Optional[dict]:
    """The plan body a reflecting save pours, or None when it cannot be read.

    An unreadable plan is not this function's to refuse: _verify_expected_plan already
    accepted the revision, and the reflecting paths that read the body report it themselves.
    """
    from flowgate.flow.workplan.plan import service as _wp

    try:
        return _wp.load_body(
            _wp.plan_path_for_doc(plan_doc),
            project_id=plan_doc.get("project_id"),
            doc_id=str(plan_doc.get("doc_id") or ""),
        )
    except _wp.WorkPlanUnreadable:
        return None


def _classify_plan_rows(
    plan_doc: dict, existing: list[dict], plan: Optional[dict] = None,
) -> Optional[dict]:
    """O0 classification of one plan's rows, or None when it never poured / is unreadable."""
    from flowgate.flow.workplan.plan import card_identity as _cards

    wp_doc_id = str(plan_doc.get("doc_id") or "")
    if not any(str(row.get("source_doc_id") or "") == wp_doc_id for row in existing or []):
        return None
    if plan is None:
        plan = _load_plan_body(plan_doc)
    if plan is None:
        return None
    return _cards.classify_rows(wp_doc=plan_doc, plan=plan, items=existing)


def _record_plan_application(
    *,
    plan_doc: dict,
    owner_doc_id: str,
    applied_by: Optional[str],
    mode: Optional[str],
    tag_before: str,
    tag_after: str,
    items: list[dict],
    sequence_created: bool,
) -> bool:
    """Record a pour-into-workflow save in that plan's application history.

    Until now this record was only created inside the old ``/work-plan/apply``, which the
    screen's real apply path never calls. So even after a person poured a plan into a workflow,
    ``last_application`` and ``/applications`` said "never applied" forever, and nobody could
    answer "who applied which plan revision, and when". It is written at the exact point the
    save succeeds.

    A failed file append does not roll back the already-saved sequence. Instead the outcome is
    returned and carried in the response — disappearing silently was the whole defect.
    """
    from datetime import datetime, timezone

    try:
        from flowgate.flow.workplan.plan import apply as wpa
        from flowgate.flow.workplan.plan import service as wp

        wp_doc_id = str(plan_doc.get("doc_id") or "")
        poured = [
            int(item.get("item_seq") or 0) for item in items
            if str(item.get("source_doc_id") or "") == wp_doc_id
        ]
        row = {
            "applied_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "applied_by": applied_by or "unknown",
            "wp_revision_no": int(plan_doc.get("revision_no") or 0),
            "via": "sequence_edit",
            "mode": mode or None,
            "workflow_doc_id": owner_doc_id,
            "workflow_changed": True,
            "workflow_tag_before": tag_before,
            "workflow_tag_after": tag_after,
            "sequence_created": bool(sequence_created),
            "poured_item_seqs": poured,
            "row_count": len(items),
        }
        wpa.append_application(wp.plan_path_for_doc(plan_doc), wp_doc_id, row)
        return True
    except Exception:  # noqa: BLE001 — the sequence is already saved
        _log.warning("plan application journal failed for %s", owner_doc_id, exc_info=True)
        return False


def _start_created_sequence(doc_id: str) -> None:
    """Put a sequence just created from a plan on the same starting line as decide_workflow (F4).

    With only the sequence rows created, the document still looks like "no workflow", and a
    git-integrated project has no group worktree and trips on the first AI run. This does the same two things the decision path does.
    """
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        return
    if doc.get("doc_review_status") != "wf_in_progress":
        db_documents.update(doc_id, {"doc_review_status": "wf_in_progress"})
    try:
        if doc.get("project_id") and doc.get("group_id"):
            from flowgate.delivery.gate.merge import review as _git_service

            _git_service.ensure_worktree_async(
                doc["project_id"],
                doc.get("module") or "default",
                doc["group_id"],
            )
    except Exception:  # noqa: BLE001 — provisioning must not break the save
        _log.warning("git worktree hook failed for %s", doc_id, exc_info=True)


_EXECUTION_METADATA_FIELDS = (
    "review_count",
    "reviewer_provider_id",
    "reviewer_provider_display_name",
    "pre_instruction_text",
    "pre_instruction_attachment",
)


def _restore_omitted_execution_metadata(
    new_items: list[dict],
    existing: list[dict],
    protected_ids: Optional[set] = None,
) -> None:
    """Preserve stored execution metadata for true partial sequence edits.

    An explicitly supplied null/0 still clears or disables a field.  Only an absent key is
    restored. the earlier implementation: an item that names its row (``item_id``) is restored
    from exactly that row. Only an item without one falls back to the old heuristic — type
    +label identifying one unique, unprotected pending row — so reorder survives while a
    retyped/ambiguous row never inherits another step's policy.
    """
    protected_ids = protected_ids or set()
    by_id = {row.get("id"): row for row in existing or [] if row.get("id") is not None}
    candidates: dict[tuple, Optional[dict]] = {}
    for row in existing or []:
        if is_started_row(row) or row.get("id") in protected_ids:
            continue
        key = ((row.get("type") or "").upper(), row.get("label") or "")
        candidates[key] = None if key in candidates else row

    for item in new_items or []:
        if item.get("item_id") is not None:
            stored = by_id.get(item.get("item_id"))
            if stored is not None and (stored.get("type") or "").upper() != (
                item.get("type") or ""
            ).upper():
                stored = None  # a retyped row inherits nothing from what it was
        else:
            stored = candidates.get(((item.get("type") or "").upper(), item.get("label") or ""))
        if stored is None:
            _log.debug(
                "sequence edit omitted metadata and no unique pending row matched %s/%s",
                item.get("type"), item.get("label"),
            )
            continue
        if "provider_id" not in item and "provider_display_name" not in item:
            item["provider_id"] = stored.get("provider_id")
            item["provider_display_name"] = stored.get("provider_display_name")
        for field in _EXECUTION_METADATA_FIELDS:
            if field in item:
                continue
            if field == "pre_instruction_attachment":
                item[field] = db_wfseq.decode_pre_instruction_attachment(
                    stored.get("pre_instruction_attachment_json")
                )
            else:
                item[field] = stored.get(field)
        # a PATCH that leaves the card id out must not erase it.
        if "source_wp_card_id" not in item and stored.get("source_wp_card_id") is not None:
            item["source_wp_card_id"] = stored.get("source_wp_card_id")
