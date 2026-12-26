"""Edit of the pending workflow items in the decision service: the protected-row rules and
edit_workflow_pending, which saves the edited sequence."""
from __future__ import annotations

import json as _json
from typing import Optional

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.flow.workflow.repository.workflow_sequences import is_started_row, protected_row_ids
from flowgate.infra.db.connection import get_store
from flowgate.flow.workflow.decision.service import (
    AUTO_REPORT_MAP,
    ProtectedRowEchoAmbiguous,
    ProtectedRowModified,
    SequenceChanged,
    SequenceItemStale,
    _reject_corrupted_labels,
    force_encoding_reason_accepted,
)
from flowgate.flow.workflow.decision.sequence_query import (
    _normalized_sequence_note,
    assert_sequence_item_providers,
    assert_sequence_item_sources,
    assert_sequence_notes_fit,
)
from flowgate.flow.workflow.decision.decide_save import _log_force_encoding_reason, expand_steps_with_reports
from flowgate.flow.workflow.decision.sequence_plan import (
    _classify_plan_rows,
    _load_plan_body,
    _record_plan_application,
    _restore_omitted_execution_metadata,
    _start_created_sequence,
    _verify_expected_plan,
)


# what an echo of a protected row may not change, and what a protected
# (not yet started) report row may still change in place.
_PROTECTED_IDENTITY_FIELDS = ("type", "source_doc_id", "source_revision_no", "source_wp_card_id")
_PROTECTED_ECHO_SETTING_FIELDS = (
    "note", "provider_id", "provider_display_name",
    "review_count", "reviewer_provider_id", "reviewer_provider_display_name",
)


def _identity_value(field: str, value):
    if field == "type":
        return str(value or "").upper()
    if field == "source_revision_no":
        try:
            return None if value is None else int(value)
        except (TypeError, ValueError):
            return value
    return value


def split_protected_echoes(
    doc_id: str,
    new_items: list[dict],
    existing: list[dict],
    protected_ids: set,
) -> tuple[list[dict], list[tuple[dict, dict]]]:
    """Split a PATCH payload into (rows to write, echoes of protected rows) — by row id only.

    O1 / : an item is an echo iff its ``item_id`` names a protected row.
    Position and type are never used to guess: with two protected report rows, items for
    both are recognised wherever they sit, and a payload that leaves them out entirely ends
    in the same state (protected rows stay regardless). An ``item_id`` the sequence does not
    have is a stale screen (``SequenceItemStale``). Returns the echoes as ``(row, item)``.
    """
    by_id = {row.get("id"): row for row in existing or [] if row.get("id") is not None}
    rows: list[dict] = []
    echoes: list[tuple[dict, dict]] = []
    seen_ids: set = set()
    for index, item in enumerate(new_items or []):
        item_id = item.get("item_id")
        if item_id is None:
            rows.append(item)
            continue
        if item_id in seen_ids:
            raise ValueError(f"invalid_sequence_item:{index}:duplicate item_id {item_id}")
        seen_ids.add(item_id)
        stored = by_id.get(item_id)
        if stored is None:
            raise SequenceItemStale(doc_id, index, item_id)
        if item_id not in protected_ids:
            rows.append(item)
            continue
        changed = [
            field for field in _PROTECTED_IDENTITY_FIELDS
            if field in item
            and _identity_value(field, item.get(field)) != _identity_value(field, stored.get(field))
        ]
        if changed:
            raise ProtectedRowModified(doc_id, item_id, changed)
        echoes.append((stored, item))
    return rows, echoes


def assert_no_ambiguous_report_items(
    doc_id: str,
    rows: list[dict],
    existing: list[dict],
    protected_ids: set,
) -> None:
    """Fail closed on a lone report item while a protected report row of its type exists.

    O1: an item without ``item_id`` is always a new row — but a report item with no
    instruction right before it is something no current screen produces (reports are born
    with their instruction), so an old caller echoing a protected report row looks exactly
    like it. With a protected pending report of the same type in the sequence that is
    refused (``protected_row_echo_ambiguous``); without one it is stored as before.
    """
    protected_reports: dict[str, list[int]] = {}
    for row in existing or []:
        if row.get("id") in protected_ids and not is_started_row(row):
            protected_reports.setdefault(str(row.get("type") or "").upper(), []).append(row["id"])
    if not protected_reports:
        return
    report_types = set(AUTO_REPORT_MAP.values())
    previous: Optional[dict] = None
    for index, item in enumerate(rows):
        code = str(item.get("type") or "").upper()
        if (
            code in report_types
            and item.get("item_id") is None
            and code in protected_reports
            and (
                previous is None
                or AUTO_REPORT_MAP.get(str(previous.get("type") or "").upper()) != code
            )
        ):
            raise ProtectedRowEchoAmbiguous(doc_id, index, code, protected_reports[code])
        previous = item


def _echo_setting_updates(echoes: list[tuple[dict, dict]]) -> list[tuple[dict, dict]]:
    """Echoes of not-yet-started protected report rows whose settings really changed.

    A started row's echo is ignored whatever it says — it is history. A protected pending
    report row keeps its id/item_seq/sort_order and takes the changed settings in place.
    """
    updates: list[tuple[dict, dict]] = []
    for stored, item in echoes:
        if is_started_row(stored):
            continue
        merged = {}
        for field in _PROTECTED_ECHO_SETTING_FIELDS:
            if field in item:
                merged[field] = item.get(field)
            else:
                merged[field] = stored.get(field)
        merged["note"] = _normalized_sequence_note(merged.get("note"), strict=True)
        merged["review_count"] = int(merged.get("review_count") or 0)
        current = {
            field: (
                _normalized_sequence_note(stored.get(field))
                if field == "note" else
                int(stored.get(field) or 0) if field == "review_count" else stored.get(field)
            )
            for field in _PROTECTED_ECHO_SETTING_FIELDS
        }
        if merged != current:
            updates.append((stored, merged))
    return updates


def edit_workflow_pending(
    doc_id: str,
    new_items: list[dict],
    force_encoding_reason: Optional[str] = None,
    expected_workflow_tag: Optional[str] = None,
    expected_plan: Optional[dict] = None,
    applied_by: Optional[str] = None,
    locale: str = "ko",
    acknowledged_codes: Optional[list] = None,
    record_application: bool = True,
) -> dict:
    """Replace PENDING items with new_items. Preserves done/in_progress items.

    "preserved" now means the *protected* rows — every started row
    plus the pending report row right after a started instruction. They are never deleted,
    re-inserted or renumbered; an item naming one by ``item_id`` is an echo (identity must
    match, a pending report's settings are updated in place), and new rows are placed after
    the last protected row. On the plan-reflecting path (``expected_plan``) the legacy rows
    of that plan get their ``source_wp_card_id`` backfilled in the same transaction (O0);
    an unresolved started row needs ``legacy_card_unresolved`` in ``acknowledged_codes``.

    on that same path the plan's started cards must still lead
    the plan in the order they ran (``order_conflicts_started`` / ``started_card_removed`` /
    ``card_identity_mismatch``), an ``append`` is refused while this plan's earlier rows
    are still pending (``plan_rows_pending``), and the rows written must follow the card
    order -- checked inside the write transaction, which rolls back on
    ``plan_order_violation``. ``record_application=False`` leaves the application journal
    to a caller that keeps its own (``/work-plan/apply``).

    Implementation decision:
    - L002 §out-of-scope: "Post-sequence edit algorithm — to be defined in a separate R later."
      This implementation applies the minimal safe interpretation: replace only pending items,
      preserve locked items (done/in_progress).
    - Save strategy: explicit save (adopted since D document is not yet defined).

    Parameters
    ----------
    doc_id : str
        Target document canonical ID
    new_items : list[dict]
        New pending item list to replace with. Each item: { type, label }

    Returns
    -------
    dict
        { status: "updated", doc_id, pending_count }

    Raises
    ------
    ValueError
        "sequence_not_decided:{doc_id}" — sequence not yet decided
    """
    from flowgate.flow.workplan.plan.apply import build_workflow_tag

    seq = db_wfseq.get_sequence_by_doc_id(doc_id)
    existing = db_wfseq.get_sequence_items(seq["id"]) if seq is not None else []
    tag_before = build_workflow_tag(seq, existing)

    # ② / the earlier implementation can_save: a caller that poured a work plan sends back the
    # fingerprint it was given, and the save only lands if the sequence still looks that way.
    # Callers that never poured send nothing and keep today's behaviour — this is not a
    # concurrency policy for every edit, it is the guard for the one path that computed its
    # rows against a snapshot taken minutes earlier.
    if expected_workflow_tag and tag_before != expected_workflow_tag:
        raise SequenceChanged(doc_id, expected_workflow_tag, tag_before)

    # the fingerprint only watches the sequence. Whether the plan moved is checked here.
    plan_doc = _verify_expected_plan(expected_plan)

    # build the first sequence from a plan even with no workflow yet.
    # The candidate generator produces plan rows without a sequence, but the save side rejected
    # them outright with sequence_not_decided. The "plan first, then build the workflow from it"
    # way of working was blocked at the last step, though the old apply service could already do it.
    # Opened only for a pouring save: an ordinary sequence edit still requires a decided workflow.
    create_sequence = seq is None
    if create_sequence:
        if plan_doc is None:
            raise ValueError(f"sequence_not_decided:{doc_id}")
        if not new_items:
            raise ValueError(f"invalid_sequence_empty:{doc_id}")

    # the protected rows, and the payload split by row id. Echoes of
    # protected rows leave the payload here — before metadata restore, before the report
    # expansion — so nothing downstream can mistake one for a new row.
    protected_ids = protected_row_ids(existing)
    new_items, echoes = split_protected_echoes(doc_id, new_items, existing, protected_ids)
    assert_no_ambiguous_report_items(doc_id, new_items, existing, protected_ids)
    for _stored, _echo in echoes:
        # Same rule as an ordinary row: omitting both provider keys keeps the stored provider,
        # so only an echo that names one is normalised (which fills in the other).
        if "provider_id" in _echo or "provider_display_name" in _echo:
            assert_sequence_item_providers([_echo])
    echo_updates = _echo_setting_updates(echoes)

    # on a plan-reflecting write, classify this plan's legacy rows now
    # (read-only) so an unresolved started row is refused before anything is written.
    plan_body = _load_plan_body(plan_doc) if plan_doc is not None else None
    wp_doc_id = str((plan_doc or {}).get("doc_id") or "")
    if plan_doc is not None and plan_body is None:
        # a reflecting save is checked against the plan's card order;
        # a plan nobody can read cannot be checked, so it is not poured blind.
        raise ValueError(f"plan_unreadable:{wp_doc_id}")
    card_classification = None
    if plan_doc is not None and not create_sequence:
        card_classification = _classify_plan_rows(plan_doc, existing, plan_body)
        if card_classification and card_classification["unresolved_started"]:
            from flowgate.flow.workplan.plan import card_identity as _cards

            if not _cards.acknowledged(acknowledged_codes):
                raise _cards.LegacyCardUnresolved(
                    wp_doc_id, card_classification["unresolved_started"],
                )

    # the started cards (S) by identity, the refusals that come
    # before any write, and a card id for pour rows a pre-card client sent without one --
    # given before the metadata restore so a type+label guess can never hand such a row
    # the card of some older row.
    started_cards: list = []
    history_ids: set = set()
    if plan_body is not None:
        from flowgate.flow.workplan.plan import card_order as _order

        started_cards = _order.started_card_ids(card_classification)
        history_ids = _order.history_row_ids(card_classification)
        blocked = _order.check_started_prefix(plan_body, card_classification, existing)
        if blocked:
            raise _order.PlanOrderBlocked(blocked["code"], wp_doc_id, blocked)
        if str((expected_plan or {}).get("mode") or "") == "append":
            leftover = _order.plan_pending_rows(existing, wp_doc_id)
            if leftover:
                raise _order.PlanOrderBlocked("plan_rows_pending", wp_doc_id, {
                    "rows": [
                        {"item_id": row.get("id"), "item_seq": row.get("item_seq"),
                         "type": str(row.get("type") or "").upper()}
                        for row in leftover
                    ],
                })
        from flowgate.flow.workplan.plan import sequence as _seq

        _order.infer_missing_card_ids(
            new_items, plan_body, wp_doc_id, int(plan_doc.get("revision_no") or 0), started_cards,
            # The same provider view the pour candidates were built with, so a cardless row
            # is matched to its card by the settings that candidate row carried.
            provider_view=_seq.provider_view_of(plan_doc.get("project_id")),
        )

    # give back the providers this payload never mentioned, before
    # anything else reads the items. The position is load-bearing: ahead of
    # assert_sequence_item_providers() so a restored value is validated exactly like a sent
    # one, and ahead of expand_steps_with_reports() so it also rides onto the automatic
    # TR/NR row the server attaches.
    _restore_omitted_execution_metadata(new_items, existing, protected_ids)

    assert_sequence_item_sources(new_items)
    # overflow is rejected here. The old save path silently cut everything
    # past 200 characters and answered "saved" — the exact loss reported by the user in the earlier implementation.
    assert_sequence_notes_fit(new_items)
    assert_sequence_item_providers(new_items)

    locked = sorted(
        (it for it in existing if it.get("id") in protected_ids),
        key=lambda it: (it.get("sort_order") or 0, it.get("id") or 0),
    )
    locked_count = len(locked)

    # refuse an edit that would empty a decided workflow.
    # When nothing is locked (no done/in_progress step — i.e. the workflow was just
    # decided and not yet run) and the new pending list is empty, the sequence would
    # drop to ZERO items: a decided-but-empty "zombie" sequence. That state is
    # unrecoverable — re-decide is blocked by already_decided (the row still exists),
    # advance dies with sequence_exhausted (no head), and the workflow strip collapses.
    # Mirror the decide path, which already rejects an empty sequence (invalid_sequence
    # 400). A shrink that keeps ≥1 locked step is still allowed: that leaves the realized
    # steps + the AC gate, which is a valid "stop here" intent.
    if not new_items and locked_count == 0:
        raise ValueError(f"invalid_sequence_empty:{doc_id}")

    # make the edit path symmetric with decide_workflow —
    # attach each instruction step's report (N→NR, T→TR, TS→TSR) here on the server, exactly
    # as decide_workflow does. expand_steps_with_reports is idempotent: the human edit modal already
    # interleaves the reports (they pass through untouched), while an AI worker that PATCHes a
    # bare instruction list (the new autonomous sequence-edit path) gets its report steps inserted,
    # so an AI edit can never drop them and desync the sequence.
    new_items = expand_steps_with_reports(new_items)

    # same reject-not-swap treatment as decide_workflow, before any
    # pending item is deleted/replaced below.
    _reject_corrupted_labels(new_items, force_encoding_reason, locale)
    if force_encoding_reason_accepted(force_encoding_reason):
        _log_force_encoding_reason(doc_id, db_documents.get_by_id(doc_id), force_encoding_reason, applied_by)

    # A row rewrite changes item ids/item_seq and therefore the workflow tag even when the
    # definition did not change. Compare definition fields before writing so an identical
    # save remains a true no-op and cannot retire a valid final approval.
    pending_before = [
        it for it in existing
        if not is_started_row(it) and it.get("id") not in protected_ids
    ]
    _definition_fields = (
        "type", "label", "note", "source_doc_id", "source_revision_no",
        "provider_id", "provider_display_name",
        "review_count", "reviewer_provider_id", "reviewer_provider_display_name",
        "pre_instruction_text", "pre_instruction_attachment",
        "source_wp_card_id",
    )

    def _definition(row: dict) -> tuple:
        values = []
        for key in _definition_fields:
            if key == "pre_instruction_attachment":
                values.append(
                    row.get(key)
                    if isinstance(row.get(key), dict)
                    else db_wfseq.decode_pre_instruction_attachment(
                        row.get("pre_instruction_attachment_json")
                    )
                )
            else:
                values.append(row.get(key))
        return tuple(values)

    pending_backfill = bool(
        card_classification
        and (card_classification["writes"] or card_classification["unresolved_started"])
    )
    if not create_sequence and not echo_updates and not pending_backfill and [
        _definition(it) for it in pending_before
    ] == [
        _definition(it) for it in new_items
    ]:
        if plan_body is not None:
            # Nothing would be written -- but a reflecting save must not report success on
            # a sequence that does not follow the plan either.
            _order.assert_plan_order(existing, plan_body, wp_doc_id, started_cards, history_ids)
        return {
            "status": "updated",
            "doc_id": doc_id,
            "pending_count": len(new_items),
            "workflow_changed": False,
        }

    definition_changed = True

    # doc_class is inherited from locked items, defaults to 'R'
    doc_class = locked[0]["doc_class"] if locked else "R"
    if create_sequence:
        # With no locked row to inherit from, follow the type of the document owning the sequence (same as the decide path).
        _owner_doc = db_documents.get_by_id(doc_id)
        doc_class = str((_owner_doc or {}).get("type_code") or doc_class).upper()

    # Avoid conflicts with existing item_seq: use numbers after the current max
    max_seq = db_wfseq.get_max_item_seq(seq["id"]) if seq is not None else 0

    store = get_store()
    with store.transaction():
        if create_sequence:
            # Creating the sequence is part of this save. So that a later failure (a label
            # rejection, say) cannot leave an empty sequence, it is created here, after every check, in the same transaction.
            db_wfseq.insert_sequence(doc_id)
            seq = db_wfseq.get_sequence_by_doc_id(doc_id)
        if card_classification is not None:
            from flowgate.flow.workplan.plan import card_identity as _cards

            _cards.record_backfill(
                seq["id"],
                card_classification,
                wp_doc_id=str(plan_doc.get("doc_id") or ""),
                acknowledged_codes=acknowledged_codes,
            )
        # protected rows stay where they are — only unprotected
        # pending rows are deleted, and a protected report row's changed settings are
        # written in place. New rows start after the last protected row, so they cannot
        # collide with one even when the protected rows are not a sort_order prefix.
        db_wfseq.delete_unprotected_pending_items(
            seq["id"],
            # Started rows are never pending, so only the protected pending rows (reports
            # after a started instruction) need naming; none means "every pending row".
            [it["id"] for it in locked if not is_started_row(it)],
        )
        for _stored, _settings in echo_updates:
            db_wfseq.update_sequence_item_echo_settings(
                _stored["id"], seq["id"], **_settings,
            )
        sort_base = (
            max(int(it.get("sort_order") or 0) for it in locked) + 1 if locked else 0
        )
        for idx, item in enumerate(new_items):
            db_wfseq.insert_sequence_item(
                sequence_id=seq["id"],
                item_seq=max_seq + idx + 1,
                type_=item["type"],
                label=item["label"] or "",  # (edit path)
                doc_class=doc_class,
                sort_order=sort_base + idx,
                note=_normalized_sequence_note(item.get("note"), strict=True),
                source_doc_id=item.get("source_doc_id"),
                source_revision_no=item.get("source_revision_no"),
                provider_id=item.get("provider_id"),
                provider_display_name=item.get("provider_display_name"),
                review_count=int(item.get("review_count") or 0),
                reviewer_provider_id=item.get("reviewer_provider_id"),
                reviewer_provider_display_name=item.get("reviewer_provider_display_name"),
                pre_instruction_text=item.get("pre_instruction_text"),
                pre_instruction_attachment=item.get("pre_instruction_attachment"),
                source_wp_card_id=item.get("source_wp_card_id"),
            )

        all_items = db_wfseq.get_sequence_items(seq["id"])
        if plan_body is not None:
            # the last line of defence for every reflecting path --
            # the candidate checks can be bypassed by a direct API call, this cannot.
            # Raising here rolls the whole save back.
            _order.assert_plan_order(all_items, plan_body, wp_doc_id, started_cards, history_ids)

        # The definition replacement, root reopen and approval retirement are one atomic
        # state change. Approved AC rows are archived (historical), while premature
        # unapproved AC rows remain ephemeral and are deleted.
        db_documents.update(
            doc_id,
            {"workflow_steps": _json.dumps([it["type"] for it in all_items])},
        )
        if definition_changed:
            parent = db_documents.get_by_id(doc_id)
            if parent is not None and parent.get("doc_review_status") == "wf_done":
                db_documents.update(doc_id, {"doc_review_status": "wf_in_progress"})
            if parent is not None and parent.get("project_id") and parent.get("group_id"):
                from flowgate.flow.workflow.decision.rework import _archive_ac

                _APPROVED = {"approved", "wf_done"}
                for _c in db_documents.list_documents(
                    project_id=parent["project_id"],
                    group_id=parent["group_id"],
                    limit=200,
                ):
                    if _c.get("type_code") != "AC" or _c.get("status") == "archived":
                        continue
                    if _c.get("doc_review_status") in _APPROVED:
                        _archive_ac(
                            _c,
                            reason="workflow_sequence_changed",
                            run_id=None,
                        )
                    else:
                        db_documents.delete(_c["doc_id"])

    result = {
        "status": "updated",
        "doc_id": doc_id,
        "pending_count": len(new_items),
        "protected_count": locked_count,
    }
    if echo_updates:
        result["protected_rows_updated"] = [stored["id"] for stored, _ in echo_updates]
    if card_classification is not None and card_classification["retired_started"]:
        result["retired_plan_rows"] = card_classification["retired_started"]
    if create_sequence:
        result["sequence_created"] = True
        _start_created_sequence(doc_id)
    if plan_doc is not None and started_cards:
        result["started_card_ids"] = list(started_cards)
    if plan_doc is not None:
        result["wp_doc_id"] = plan_doc.get("doc_id")
        result["wp_revision_no"] = int(plan_doc.get("revision_no") or 0)
    if plan_doc is not None and record_application:
        result["application_recorded"] = _record_plan_application(
            plan_doc=plan_doc,
            owner_doc_id=doc_id,
            applied_by=applied_by,
            mode=str((expected_plan or {}).get("mode") or "") or None,
            tag_before=tag_before,
            tag_after=build_workflow_tag(db_wfseq.get_sequence_by_doc_id(doc_id), all_items),
            items=all_items,
            sequence_created=create_sequence,
        )
    return result
