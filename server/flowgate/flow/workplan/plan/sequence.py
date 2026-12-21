"""Work-plan → workflow-sequence converter.

lists this as a component of its own: "plan-to-sequence converter (new) ... kept
separate rather than bolted onto the screen". That separation is the whole reason the module exists — a later group
is meant to drive the same conversion with no screen at all ([DEFERRED], last row), so
nothing in here may reach for a request, a session, or a rendering concern.

What it does: turn an approved work plan's step list into *candidate* sequence rows, merge
them into the current sequence the way the chosen mode says, and report what the person
should know before saving. It never writes. Pouring only produces the edit dialog's starting
state; the sequence changes when a human presses [save].

Everything numeric or set-valued here is the earlier implementation; the algorithms are the earlier implementation
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.flow.workflow.repository.workflow_sequences import is_started_row
from flowgate.flow.workplan.plan.apply import build_workflow_tag
from flowgate.flow.workflow.decision.service import (
    plan_revision_freshness,
    provider_view_of,
    resolve_row_provider,
)

# The definitions below were moved to the sequence_* modules of this folder; every name stays importable from here.
from flowgate.flow.workplan.plan.sequence_rules import (  # noqa: F401
    AUTO_ROW_MAP, AUTO_ROW_TYPES, INSTRUCTION_TYPES, InvalidMode, MODES, NOTE_MAX_CHARS, NoteTooLong, PLACEABLE_MIN,
    PLACEABLE_TYPES, POUR_ROWS_MAX, PROVIDER_NAME_MAX_CHARS, SERVER_ASSEMBLED_TYPES, UNDO_DEPTH, _CONTROL_CHARS, _int,
    _provider_unavailable, label_of, normalize_note, normalize_provider, resolve_step_provider,
)
from flowgate.flow.workplan.plan.sequence_rows import (  # noqa: F401
    _carry_note_to_pair, _carry_provider_to_pair, _carry_review_to_pair, _new_row, attach_auto_rows, cut_index,
    load_current_rows, origin_of_loaded_row, overlap_types, plan_to_rows, pour_append, pour_replace_after,
    row_count_change,
)
from flowgate.flow.workplan.plan.sequence_notifications import (  # noqa: F401
    BLOCKING_CODES, _NOTIFICATION_ORDER, _SEVERITY, _envelope, build_notifications,
)

_log = logging.getLogger(__name__)


# ── the plan ① — the whole response ─────────────────────────────────────────────

def _public_row(row: dict, provider_view: dict, plan_doc: dict) -> dict:
    """The row shape the dialog receives. ``item_seq`` is deliberately absent: the save
    renumbers every row, and the note rides on the row itself."""
    return {
        "type": row["type"],
        "label": row["label"],
        "status": row.get("status", "pending"),
        "locked": bool(row.get("locked")),
        "poured": bool(row.get("poured")),
        "note": row.get("note") or "",
        "note_source": row.get("note_source"),
        "origin": row.get("origin") or "manual",
        "plan_key": row.get("plan_key"),
        "source_doc_id": row.get("source_doc_id"),
        "source_revision_no": row.get("source_revision_no"),
        "review_count": int(row.get("review_count") or 0),
        "reviewer_provider_id": row.get("reviewer_provider_id"),
        "reviewer_provider_display_name": row.get("reviewer_provider_display_name"),
        "pre_instruction_text": row.get("pre_instruction_text"),
        "pre_instruction_attachment": row.get("pre_instruction_attachment"),
        # what the save must send back — the card id, and for a
        # stored row its id (item_id) and whether it is protected (never moved or deleted).
        "source_wp_card_id": row.get("source_wp_card_id"),
        "item_id": row.get("item_id"),
        "protected": bool(row.get("locked")),
        **plan_revision_freshness(
            row.get("source_doc_id"), row.get("source_revision_no"), known_plan_doc=plan_doc
        ),
        **resolve_row_provider(
            row.get("provider_id"), row.get("provider_display_name"), provider_view
        ),
    }


def build_candidates(*, doc: dict, plan: dict, mode: str, locale: str = "ko") -> dict:
    """Build the edit dialog's starting state for one work plan and one mode.

    Reads only. Nothing here changes the sequence, and nothing changes the plan — "applying
    only reads the plan".
    """
    if mode not in MODES:
        raise InvalidMode(mode)

    wp_doc_id = str(doc.get("doc_id") or "")
    owner_doc_id = doc.get("target_id") or doc.get("triggered_by")
    sequence = db_wfseq.get_sequence_by_doc_id(owner_doc_id) if owner_doc_id else None
    items = list(db_wfseq.get_sequence_items(sequence["id"]) or []) if sequence else []

    locked_rows, pending_before = load_current_rows(items, locale)
    next_uid = len(items)

    wp_revision_no = _int(doc.get("revision_no"), 0)
    # read once, here, because the conversion below now needs it to
    # refuse an unregistered provider. _public_row further down reuses this same value —
    # the settings are not read twice for one response.
    provider_view = provider_view_of(doc.get("project_id"))
    plan_rows, dropped, next_uid = plan_to_rows(
        plan, wp_doc_id, wp_revision_no, locale, start_uid=next_uid,
        provider_view=provider_view,
    )
    # the cards that already started (S, by card id) are not
    # poured again — their rows are protected and stay where they ran. Whether the plan
    # still starts with them, in that order, is checked here as well as on save.
    from flowgate.flow.workplan.plan import card_order as _order

    card_classification = _classify_for_candidates(doc, plan, items)
    started = set(_order.started_card_ids(card_classification))
    already_done = [
        {"card_id": row.get("source_wp_card_id"), "plan_key": row.get("plan_key")}
        for row in plan_rows if row.get("source_wp_card_id") in started
    ]
    plan_rows = [row for row in plan_rows if row.get("source_wp_card_id") not in started]
    order_blocker = _order.check_started_prefix(plan, card_classification, items)
    plan_step_count = len(plan_rows)
    pour_rows, next_uid = attach_auto_rows(plan_rows, locale, next_uid)

    truncated_count = 0
    if len(pour_rows) > POUR_ROWS_MAX:
        # Automatic rows are trimmed together with their parent so the pairing cannot break.
        keep = pour_rows[:POUR_ROWS_MAX]
        while keep and keep[-1].get("type") in INSTRUCTION_TYPES:
            keep.pop()
        truncated_count = len(pour_rows) - len(keep)
        pour_rows = keep
        plan_step_count = sum(1 for row in pour_rows if row.get("origin") == "plan")
    for row in pour_rows:
        row["poured"] = True

    wp_item = db_wfseq.get_item_by_result_doc_id(wp_doc_id)
    wp_item_seq = _int(wp_item.get("item_seq")) if wp_item else None

    plan_rows_pending: list[dict] = []
    foreign_before = 0
    if mode == "append":
        next_rows, deleted_rows = pour_append(pending_before, pour_rows)
        # rows of this plan still pending would run before the
        # new card order and pour the same cards twice — append is refused until they are
        # replaced (replace_after) or rewritten (apply with workflow change).
        plan_rows_pending = [
            {"item_id": row.get("id"), "item_seq": row.get("item_seq"),
             "type": str(row.get("type") or "").upper(),
             "source_wp_card_id": row.get("source_wp_card_id")}
            for row in _order.plan_pending_rows(items, wp_doc_id)
        ]
        if not plan_rows_pending:
            foreign_before = len(pending_before)
    else:
        next_rows, deleted_rows = pour_replace_after(pending_before, pour_rows, wp_item_seq)

    all_rows = locked_rows + next_rows
    before_uids = {row["uid"] for row in pending_before}
    poured_uids = {row["uid"] for row in pour_rows if not row.get("is_auto")}
    poured_type_of = {row["uid"]: row["type"] for row in pour_rows if not row.get("is_auto")}

    return {
        "wp_doc_id": wp_doc_id,
        # the plan revision, previously only on the rows, now also rides the
        # response header. Sending this value back on save is what lets the server decide
        # "did the plan change after the dialog opened". A row's source_revision_no keeps trailing along after a save and cannot serve that purpose.
        "wp_revision_no": wp_revision_no,
        "workflow_doc_id": owner_doc_id,
        "mode": mode,
        "plan_step_count": plan_step_count,
        "rows": [_public_row(row, provider_view, doc) for row in all_rows],
        "row_count_change": row_count_change(
            mode, locked_rows, pending_before, pour_rows, wp_item_seq,
        ),
        "notifications": build_notifications(
            rows=all_rows,
            overlap=overlap_types(before_uids, poured_uids, next_rows, poured_type_of),
            deleted_rows=deleted_rows,
            dropped=dropped,
            truncated_count=truncated_count,
            card_classification=card_classification,
            order_blocker=order_blocker,
            plan_rows_pending=plan_rows_pending,
            already_done=already_done,
            foreign_before=foreign_before,
        ),
        "workflow_tag": build_workflow_tag(sequence, items),
        # codes the save must carry in acknowledged_codes.
        "acknowledgement_required": (
            ["legacy_card_unresolved"]
            if card_classification and card_classification["unresolved_started"] else []
        ),
        # codes that refuse the save whatever is acknowledged.
        "blockers": [
            code for code in _NOTIFICATION_ORDER
            if code in BLOCKING_CODES and (
                (order_blocker and order_blocker["code"] == code)
                or (code == "plan_rows_pending" and plan_rows_pending)
            )
        ],
        "started_card_ids": _order.started_card_ids(card_classification),
    }


def _classify_for_candidates(doc: dict, plan: dict, items: list[dict]) -> Optional[dict]:
    """O0 classification for a read-only candidate view; None when the plan never poured."""
    wp_doc_id = str(doc.get("doc_id") or "")
    if not any(str(item.get("source_doc_id") or "") == wp_doc_id for item in items or []):
        return None
    from flowgate.flow.workplan.plan import card_identity as work_plan_card_identity

    try:
        return work_plan_card_identity.classify_rows(wp_doc=doc, plan=plan, items=items)
    except Exception:  # noqa: BLE001 — the save re-classifies and is the one that decides
        _log.warning("card classification failed for %s", wp_doc_id, exc_info=True)
        return None


def _deployed_by_graph(doc: dict) -> bool:
    """the plan of a Designer card (``meta.graph_card``, also on a Flow that only
    has a draft), or a plan of a Flow the Graph owns or both engines claim, is turned into cards by the v0.2 work
    plan deploy. Approving it never writes a v0.1 sequence (which would make the Flow a ``conflict``)."""
    import json

    meta = doc.get("meta")
    try:
        parsed = json.loads(meta) if isinstance(meta, str) and meta.strip() else meta
    except ValueError:
        parsed = None
    if isinstance(parsed, dict) and parsed.get("graph_card"):
        return True
    flow_id = doc.get("group_id")
    if not flow_id:
        return False
    from flowgate.flow.graph.engine.engine_router import read_ownership
    from flowgate.flow.graph.store import definition_store

    if not definition_store.available():
        return False
    return read_ownership(flow_id).state in ("graph", "conflict")


def expand_final_work_plan(*, doc: dict, plan: dict, locale: str = "ko") -> dict:
    """Persist a final WP through the shared sequence-edit SSOT exactly once."""
    if str(doc.get("doc_review_status") or "") != "approved":
        return {"status": "skipped", "reason": "not_final"}
    wp_doc_id = str(doc.get("doc_id") or "")
    revision_no = _int(doc.get("revision_no"), 0)
    if _deployed_by_graph(doc):
        return {"status": "skipped", "reason": "graph_flow", "revision_no": revision_no}
    owner_doc_id = doc.get("target_id") or doc.get("triggered_by")
    if not wp_doc_id or not owner_doc_id:
        return {"status": "skipped", "reason": "missing_workflow_owner"}
    sequence = db_wfseq.get_sequence_by_doc_id(owner_doc_id)
    existing = list(db_wfseq.get_sequence_items(sequence["id"]) or []) if sequence else []
    if any(str(row.get("source_doc_id") or "") == wp_doc_id and _int(row.get("source_revision_no"), -1) == revision_no for row in existing):
        return {"status": "skipped", "reason": "already_applied", "revision_no": revision_no}
    # Build both views from the same authoritative sequence snapshot contract used by the
    # editor.  A non-zero replace_after deletion means editable rows already follow this WP;
    # append and replacement are then materially different choices, so approval must not
    # choose either one on the operator's behalf.
    replace_candidate = build_candidates(doc=doc, plan=plan, mode="replace_after", locale=locale)
    if replace_candidate.get("row_count_change", {}).get("deleted", 0) > 0:
        return {
            "status": "needs_selection",
            "reason": "editable_tail_exists",
            "revision_no": revision_no,
        }
    # With no tail the two modes produce the same rows. Reuse this exact snapshot so a
    # second read cannot race a newly-added tail; the workflow tag remains the save CAS.
    candidate = replace_candidate
    # a plan that moved or removed a started card is not saved by
    # approval either — the pour dialog shows why.
    if candidate.get("blockers"):
        return {
            "status": "needs_selection",
            "reason": candidate["blockers"][0],
            "revision_no": revision_no,
        }
    if not candidate.get("plan_step_count"):
        return {"status": "skipped", "reason": "no_placeable_steps", "revision_no": revision_no}
    # approval cannot ask a person to acknowledge unresolved legacy
    # rows, so it does not save — the pour dialog (P2) takes over.
    if candidate.get("acknowledgement_required"):
        return {
            "status": "needs_selection",
            "reason": "legacy_card_unresolved",
            "revision_no": revision_no,
        }
    # (check 2): approval runs inside a continuous chain whose current
    # hop is normally the WP row just approved (it has its document). If the group's live run
    # is instead working on a row that has no result document yet, rewriting the pending
    # rows would pull that row out from under it — leave the choice to the pour dialog.
    busy_seq = _active_run_pending_hop(doc.get("group_id"), existing)
    if busy_seq is not None:
        return {
            "status": "needs_selection",
            "reason": "ai_run_on_pending_row",
            "item_seq": busy_seq,
            "revision_no": revision_no,
        }
    # protected rows (started rows and the pending report right after a
    # started instruction) are not part of the replacement — they stay where they are.
    pending_rows = [{
        key: row.get(key)
        for key in (
            "type", "label", "note", "source_doc_id", "source_revision_no",
            "provider_id", "provider_display_name", "review_count",
            "reviewer_provider_id", "reviewer_provider_display_name",
            "pre_instruction_text", "pre_instruction_attachment",
            "source_wp_card_id",
        )
    } for row in candidate["rows"] if not row.get("protected")]
    from flowgate.flow.workflow.decision.service import edit_workflow_pending
    result = edit_workflow_pending(owner_doc_id, pending_rows, expected_workflow_tag=candidate["workflow_tag"], expected_plan={"wp_doc_id": wp_doc_id, "wp_revision_no": revision_no, "mode": "replace_after"}, applied_by="wp_final_auto_expand", locale=locale)
    return {"status": "expanded", "revision_no": revision_no, "result": result}


def _active_run_pending_hop(group_id: Optional[str], items: list[dict]) -> Optional[int]:
    """item_seq of the row the group's live AI run works on, if that row has no document yet."""
    if not group_id:
        return None
    try:
        from flowgate.ai.invoke import service as _ai_invoke

        run = _ai_invoke._active_run_for_group(group_id)
    except Exception:  # noqa: BLE001 — no run registry, no run
        return None
    if not run:
        return None
    hop = _int(run.get("hop_item_seq"))
    if hop is None:
        return None
    row = next((item for item in items if _int(item.get("item_seq")) == hop), None)
    return hop if row is not None and not is_started_row(row) else None