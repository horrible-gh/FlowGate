"""Work-plan to sequence: the rows of the edit dialog, the conversion of plan steps into rows, and the two modes.

Moved out of ``sequence`` unchanged; ``sequence`` imports every name back, so callers keep importing from there.
"""
from __future__ import annotations

from typing import Iterable, Optional

from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.flow.workflow.repository.workflow_sequences import is_started_row, protected_row_ids
from flowgate.workspace.document.core.constants import INSTRUCTION_AUTO_TYPES
from flowgate.flow.workflow.decision.service import SERVER_ASSEMBLED_REPORT_TYPES
from flowgate.flow.workplan.plan.sequence_rules import (
    AUTO_ROW_MAP,
    AUTO_ROW_TYPES,
    INSTRUCTION_TYPES,
    PLACEABLE_TYPES,
    SERVER_ASSEMBLED_TYPES,
    _int,
    _log,
    _provider_unavailable,
    label_of,
    normalize_note,
    normalize_provider,
    resolve_step_provider,
)


# ── a row inside the edit dialog ────────────────────────────────

def _new_row(
    uid: int,
    type_: str,
    locale: str,
    *,
    is_auto: bool = False,
    auto_of_uid: Optional[int] = None,
    note: str = "",
    note_source: Optional[str] = None,
    origin: str = "manual",
    plan_key: Optional[str] = None,
    source_doc_id: Optional[str] = None,
    source_revision_no: Optional[int] = None,
    provider_id: Optional[str] = None,
    provider_display_name: Optional[str] = None,
    pair_provider_id: Optional[str] = None,
    pair_provider_display_name: Optional[str] = None,
    pair_note: str = "",
    pair_note_source: Optional[str] = None,
    review_count: int = 0,
    reviewer_provider_id: Optional[str] = None,
    reviewer_provider_display_name: Optional[str] = None,
    pre_instruction_text: Optional[str] = None,
    pre_instruction_attachment: Optional[dict] = None,
    pair_review_count: int = 0,
    pair_reviewer_provider_id: Optional[str] = None,
    pair_reviewer_provider_display_name: Optional[str] = None,
    item_seq_before: Optional[int] = None,
    label: Optional[str] = None,
    status: str = "pending",
    locked: bool = False,
    source_wp_card_id: Optional[str] = None,
    item_id: Optional[int] = None,
) -> dict:
    return {
        "uid": uid,
        "type": type_,
        "label": label or label_of(type_, locale),
        "is_auto": is_auto,
        "auto_of_uid": auto_of_uid,
        "note": note,
        "note_source": note_source,
        "origin": origin,
        "plan_key": plan_key,
        "source_doc_id": source_doc_id,
        "source_revision_no": source_revision_no,
        "provider_id": provider_id,
        "provider_display_name": provider_display_name,
        "pair_provider_id": pair_provider_id,
        "pair_provider_display_name": pair_provider_display_name,
        # the note the plan wrote on the RESULT step, held on the
        # instruction row only until attach_auto_rows builds that result row. It is
        # never this row's own note — the two steps carry two different sentences.
        "pair_note": pair_note,
        "pair_note_source": pair_note_source,
        "review_count": review_count,
        "reviewer_provider_id": reviewer_provider_id,
        "reviewer_provider_display_name": reviewer_provider_display_name,
        "pre_instruction_text": pre_instruction_text,
        "pre_instruction_attachment": pre_instruction_attachment,
        "pair_review_count": pair_review_count,
        "pair_reviewer_provider_id": pair_reviewer_provider_id,
        "pair_reviewer_provider_display_name": pair_reviewer_provider_display_name,
        "item_seq_before": item_seq_before,
        "status": status,
        "locked": locked,
        "poured": False,
        # the card the row serves and, for a stored row, its id.
        "source_wp_card_id": source_wp_card_id,
        "item_id": item_id,
    }


def origin_of_loaded_row(row: dict, previous: Optional[dict]) -> str:
    """how a row already in the sequence reports where it came from.

    A stored row with no source document is read as a row a person put there — which is
    what it is, and what migration 079 leaves every pre-existing row saying.
    """
    code = str(row.get("type") or "").upper()
    if code in AUTO_ROW_TYPES and previous is not None:
        parent = str(previous.get("type") or "").upper()
        if AUTO_ROW_MAP.get(parent) == code:
            return "auto"
    if row.get("source_doc_id"):
        return "plan"
    return "manual"


def load_current_rows(items: Iterable[dict], locale: str = "ko") -> tuple[list[dict], list[dict]]:
    """Split the stored sequence into (locked rows, editable rows).

    Locked rows are the ones a save may not touch — they already produced a document, so
    they are the structural reason "finished rows and the row currently running are never deleted
    by any mode" holds without a single guard clause.
    """
    locked: list[dict] = []
    pending: list[dict] = []
    uid = 0
    previous: Optional[dict] = None
    items = list(items or [])
    # "locked" = protected — started rows (is_started_row, the one
    # predicate) plus the pending report row right after a started instruction. That report
    # row therefore never shows up in replace_after's deleted rows or in a save payload as
    # an editable row.
    protected = protected_row_ids(items)
    for item in items:
        uid += 1
        code = str(item.get("type") or "").upper()
        is_locked = is_started_row(item) or item.get("id") in protected
        origin = origin_of_loaded_row(item, previous)
        provider_id, provider_name = normalize_provider(
            item.get("provider_id"), item.get("provider_display_name")
        )
        row = _new_row(
            uid,
            code,
            locale,
            is_auto=origin == "auto",
            note=normalize_note(item.get("note")),
            origin=origin,
            source_doc_id=item.get("source_doc_id"),
            source_revision_no=_int(item.get("source_revision_no")),
            provider_id=provider_id,
            provider_display_name=provider_name,
            review_count=_int(item.get("review_count"), 0) or 0,
            reviewer_provider_id=item.get("reviewer_provider_id"),
            reviewer_provider_display_name=item.get("reviewer_provider_display_name"),
            pre_instruction_text=item.get("pre_instruction_text"),
            pre_instruction_attachment=db_wfseq.decode_pre_instruction_attachment(
                item.get("pre_instruction_attachment_json")
            ),
            item_seq_before=_int(item.get("item_seq")),
            label=item.get("label") or None,
            status=str(item.get("status") or "pending"),
            locked=bool(is_locked),
            source_wp_card_id=item.get("source_wp_card_id"),
            item_id=_int(item.get("id")),
        )
        (locked if is_locked else pending).append(row)
        previous = item
    return locked, pending


# ── the conversion itself ───────────────────────────────────────

def _carry_note_to_pair(result_step: dict, rows: list[dict], dropped: list[dict]) -> None:
    """Hold the result step's note for the automatic row that will carry it.

    re-rejection ("why is the TR/NR mention using T/N's?"): this used to move the
    note onto the INSTRUCTION row — and, if that row already had one, throw it away
    (paired_note_dropped). Both outcomes made the row that actually runs under [auto approve]
    (NR/TR) show a sentence somebody wrote for a different step, or none at all. The note now
    travels to its own row exactly the way pair_provider_id already does, so N/NR and T/TR
    keep two independent notes and neither can overwrite the other.
    """
    note = normalize_note(result_step.get("note"))
    if note == "":
        return
    pair_key = result_step.get("pair_key")
    target = None
    for row in rows:
        if row.get("plan_key") == pair_key:
            target = row
    if target is None:
        dropped.append({"plan_key": result_step.get("key"), "reason": "pair_not_found"})
        return
    target["pair_note"] = note
    target["pair_note_source"] = "step"


def _carry_provider_to_pair(result_step: dict, rows: list[dict], plan: dict,
                            provider_view: Optional[dict] = None) -> None:
    provider_id, provider_name = resolve_step_provider(
        result_step, plan, provider_view=provider_view,
    )
    if provider_id is None:
        return
    pair_key = result_step.get("pair_key")
    target = None
    for row in rows:
        if row.get("plan_key") == pair_key:
            target = row
    if target is None:
        _log.warning("workflow plan provider pair not found for %s", result_step.get("key"))
        return
    target["pair_provider_id"] = provider_id
    target["pair_provider_display_name"] = provider_name


def _carry_review_to_pair(result_step: dict, rows: list[dict]) -> None:
    """Hold a result step's own review policy until its automatic row is attached."""
    pair_key = result_step.get("pair_key")
    target = next((row for row in rows if row.get("plan_key") == pair_key), None)
    if target is None:
        return
    count = _int(result_step.get("review_count"), 0) or 0
    if count == 0:
        return
    target["pair_review_count"] = count
    target["pair_reviewer_provider_id"] = result_step.get("reviewer_provider_id")
    target["pair_reviewer_provider_display_name"] = result_step.get(
        "reviewer_provider_display_name"
    )


def plan_to_rows(
    plan: dict,
    plan_doc_id: str,
    plan_revision_no: Optional[int],
    locale: str = "ko",
    start_uid: int = 0,
    *,
    provider_view: Optional[dict] = None,
) -> tuple[list[dict], list[dict], int]:
    """Turn a plan body's steps into row candidates.

    A plan stores an instruction step and its result step as a pair. The sequence dialog
    attaches the result row itself, so building a row from the plan's result step too would
    produce two of them — the result step therefore hands its note to its partner and makes
    no row of its own.
    """
    rows: list[dict] = []
    dropped: list[dict] = []
    uid = start_uid
    for step in plan.get("steps") or []:
        code = str(step.get("type") or "").upper()
        if code not in PLACEABLE_TYPES:
            dropped.append({
                "plan_key": step.get("key"), "type": code, "reason": "type_not_placeable",
            })
            continue
        if code in SERVER_ASSEMBLED_TYPES:
            if normalize_note(step.get("note")) != "":
                dropped.append({
                    "plan_key": step.get("key"), "type": code,
                    "reason": "server_assembled_note",
                })
            continue
        if code in AUTO_ROW_TYPES:
            _carry_note_to_pair(step, rows, dropped)
            _carry_review_to_pair(step, rows)
            # The result step's provider rides to its partner row, so it faces the same
            # check — and owes the same visible reason when it fails.
            pair_id, _pair_name = resolve_step_provider(step, plan)
            if _provider_unavailable(pair_id, provider_view):
                dropped.append({
                    "plan_key": step.get("key"), "type": code,
                    "reason": "provider_not_registered", "provider_id": pair_id,
                })
            _carry_provider_to_pair(step, rows, plan, provider_view=provider_view)
            continue
        uid += 1
        step_note = normalize_note(step.get("note"))
        provider_id, provider_name = resolve_step_provider(step, plan)
        if _provider_unavailable(provider_id, provider_view):
            dropped.append({
                "plan_key": step.get("key"), "type": code,
                "reason": "provider_not_registered", "provider_id": provider_id,
            })
            # Left as None on purpose: the default substitution below then fires and the
            # plan's common provider takes the place of the one that does not exist.
            provider_id, provider_name = None, None
        rows.append(_new_row(
            uid, code, locale,
            note=step_note,
            note_source="step" if step_note else None,
            origin="plan",
            plan_key=step.get("key"),
            source_doc_id=plan_doc_id,
            source_revision_no=plan_revision_no,
            # the row remembers its card, not just its revision.
            source_wp_card_id=step.get("card_id"),
            provider_id=provider_id,
            provider_display_name=provider_name,
            review_count=_int(step.get("review_count"), 0) or 0,
            reviewer_provider_id=step.get("reviewer_provider_id"),
            reviewer_provider_display_name=step.get("reviewer_provider_display_name"),
            pre_instruction_text=step.get("pre_instruction_text"),
            pre_instruction_attachment=(
                dict(step.get("pre_instruction_attachment"))
                if isinstance(step.get("pre_instruction_attachment"), dict)
                else None
            ),
        ))

    defaults = plan.get("defaults")
    default_note = normalize_note(defaults.get("note")) if isinstance(defaults, dict) else ""
    default_provider_id, default_provider_name = (
        resolve_step_provider({"provider_id": defaults.get("provider_id")}, plan)
        if isinstance(defaults, dict)
        else (None, None)
    )
    if _provider_unavailable(default_provider_id, provider_view):
        dropped.append({
            "plan_key": "defaults", "type": None,
            "reason": "provider_not_registered", "provider_id": default_provider_id,
        })
        default_provider_id, default_provider_name = None, None
    for row in rows:
        if row["provider_id"] is None:
            if row["type"] in INSTRUCTION_TYPES and row.get("pair_provider_id"):
                row["provider_id"] = row.get("pair_provider_id")
                row["provider_display_name"] = row.get("pair_provider_display_name")
            elif default_provider_id is not None:
                row["provider_id"] = default_provider_id
                row["provider_display_name"] = default_provider_name
        if default_note and row["note"] == "":
            row["note"] = default_note
            row["note_source"] = "defaults"
        # defaults.note is authoring context for this WorkPlan row only.  A result step
        # reaches its automatic NR/TR exclusively through _carry_note_to_pair above.
    return rows, dropped, uid


# ── the earlier implementation ───────────────────────────────────────────────────────────────

def attach_auto_rows(rows: list[dict], locale: str = "ko", next_uid: int = 0) -> tuple[list[dict], int]:
    """Re-derive every automatic report row. Idempotent by construction.

    The save path runs the same pairing again on the server, so a list that already has its
    report rows must come back unchanged — old automatic rows are dropped and rebuilt rather
    than reconciled, which is what makes running it twice indistinguishable from once.
    """
    uid = next_uid
    out: list[dict] = []
    by_parent = {row.get("auto_of_uid"): row for row in rows if row.get("is_auto")}
    for row in rows:
        if row.get("is_auto"):
            continue
        want = AUTO_ROW_MAP.get(row["type"]) if row["type"] in INSTRUCTION_TYPES else None
        # WorkPlan-backed N/T metadata belongs exclusively to the source authoring hop.
        # Rebuilding auto rows also scrubs snapshots left by older pours.  Legacy callers
        # without WorkPlan provenance keep their historical paired-row projection.
        worker_pre_instruction = (
            row["type"] in INSTRUCTION_AUTO_TYPES and bool(want) and not row.get("source_doc_id")
        )
        old = by_parent.get(row["uid"])
        old_matches = old is not None and old.get("type") == want
        pre_instruction_text = (
            row.get("pre_instruction_text")
            if worker_pre_instruction and row.get("pre_instruction_text") is not None
            else old.get("pre_instruction_text") if worker_pre_instruction and old_matches else None
        )
        attachment = (
            row.get("pre_instruction_attachment")
            if worker_pre_instruction and isinstance(row.get("pre_instruction_attachment"), dict)
            else old.get("pre_instruction_attachment") if worker_pre_instruction and old_matches else None
        )
        pre_instruction_attachment = dict(attachment) if isinstance(attachment, dict) else None
        out.append(row)
        if not want:
            continue
        if old_matches:
            auto_uid = old["uid"]
            status = old.get("status", "pending")
            locked = bool(old.get("locked"))
            item_seq_before = old.get("item_seq_before")
        else:
            uid += 1
            auto_uid = uid
            status, locked, item_seq_before = "pending", False, None
        # TSR is assembled by the server: no provider and no note may be written for it.
        # that rule is stated once now, as
        # SERVER_ASSEMBLED_REPORT_TYPES, and workflow_decision_service.expand_steps_with_reports()
        # reads the same name. It used to spell "TSR" out on its own and commit 178b21b2
        # moved only the provider half of it, so the note this function refuses
        # to write was being written on the decision/edit path.
        server_assembled = want in SERVER_ASSEMBLED_REPORT_TYPES
        stale_work_plan_default_pair_note = (
            row["type"] in INSTRUCTION_AUTO_TYPES
            and bool(row.get("source_doc_id"))
            and row.get("pair_note_source") == "defaults"
        )
        pair_note = (
            "" if server_assembled or stale_work_plan_default_pair_note
            else (row.get("pair_note") or "")
        )
        pair_note_source = row.get("pair_note_source") if pair_note else None
        if server_assembled:
            provider_id, provider_name = None, None
        elif row.get("pair_provider_id"):
            provider_id = row.get("pair_provider_id")
            provider_name = row.get("pair_provider_display_name")
        else:
            provider_id = row.get("provider_id")
            provider_name = row.get("provider_display_name")
        out.append(_new_row(
            auto_uid, want, locale,
            is_auto=True,
            auto_of_uid=row["uid"],
            # an automatic row carries its own note too. Under [auto approve]
            # this is the very row the AI worker runs on, so what the plan wrote for this step has nowhere else to ride.
            note=pair_note,
            note_source=pair_note_source,
            origin="auto",
            # automatic reports belong to the same poured plan
            # revision as their instruction, so they participate in freshness checks too.
            source_doc_id=row.get("source_doc_id"),
            source_revision_no=row.get("source_revision_no"),
            # a report row belongs to its instruction's card.
            source_wp_card_id=row.get("source_wp_card_id"),
            provider_id=provider_id,
            provider_display_name=provider_name,
            review_count=(
                0 if server_assembled else (
                    row.get("pair_review_count") if row.get("source_doc_id") else (row.get("pair_review_count") or row.get("review_count") or 0)
                )
            ),
            reviewer_provider_id=(
                None if server_assembled else (
                    row.get("pair_reviewer_provider_id")
                    or (None if row.get("source_doc_id") else row.get("reviewer_provider_id"))
                )
            ),
            reviewer_provider_display_name=(
                None if server_assembled else (
                    row.get("pair_reviewer_provider_display_name")
                    or (None if row.get("source_doc_id") else row.get("reviewer_provider_display_name"))
                )
            ),
            # WorkPlan-backed rows pass None here: N/T authoring metadata must not leak
            # into the later paired NR/TR worker. Legacy rows retain the projection above.
            pre_instruction_text=pre_instruction_text,
            pre_instruction_attachment=pre_instruction_attachment,
            status=status,
            locked=locked,
            item_seq_before=item_seq_before,
        ))
    return out, max(uid, next_uid)


# ── the earlier implementation · — the two modes ────────────────────────────────────────

def cut_index(pending_before: list[dict], wp_item_seq: Optional[int]) -> int:
    """Where 'replace after this plan' starts cutting.

    A work plan document is the result of the row it sits on, and a row with a result is a
    locked row — so the plan's own row is almost never in the editable list and this returns
    0. That is the right answer, not a fallback: when the plan's row is above the editable
    list, the whole editable list *is* "the rows after the plan".
    """
    if wp_item_seq is None:
        return 0
    for index, row in enumerate(pending_before):
        if row.get("item_seq_before") == wp_item_seq:
            return index + 1
    return 0


def pour_append(pending_before: list[dict], pour_rows: list[dict]) -> tuple[list[dict], list[dict]]:
    return list(pending_before) + list(pour_rows), []


def pour_replace_after(
    pending_before: list[dict], pour_rows: list[dict], wp_item_seq: Optional[int],
) -> tuple[list[dict], list[dict]]:
    cut = cut_index(pending_before, wp_item_seq)
    return list(pending_before[:cut]) + list(pour_rows), list(pending_before[cut:])


# ── the earlier implementation ───────────────────────────────────────────────────────────────

def overlap_types(before_uids: set[int], poured_uids: set[int], rows: list[dict],
                  poured_type_of: dict[int, str]) -> list[str]:
    """Which types a surviving original row and a poured row now share.

    Only types, never positions: what a person sees is "there are two DS rows", not "DS#2
    collides". Deleted rows cannot overlap with anything.
    """
    surviving = {
        row["type"] for row in rows
        if not row.get("is_auto") and row["uid"] in before_uids
    }
    incoming = {poured_type_of[uid] for uid in poured_uids if uid in poured_type_of}
    return sorted(surviving & incoming)


# ── the earlier implementation ───────────────────────────────────────────────────────────────

def row_count_change(
    mode: str,
    locked_rows: list[dict],
    pending_before: list[dict],
    pour_rows: list[dict],
    wp_item_seq: Optional[int],
) -> dict:
    before = len(locked_rows) + len(pending_before)
    deleted = 0 if mode == "append" else len(pending_before) - cut_index(pending_before, wp_item_seq)
    added = len(pour_rows)              # automatic rows count too — a person sees them as rows
    return {"before": before, "after": before - deleted + added, "deleted": deleted, "added": added}
