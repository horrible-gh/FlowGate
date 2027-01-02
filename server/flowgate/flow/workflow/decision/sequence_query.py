"""Workflow sequence query of the decision service: the sequence of a document with its provider
and plan-freshness view, and the checks on the notes, sources and providers of submitted items."""
from __future__ import annotations

from typing import Optional

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.flow.workflow.repository.workflow_sequences import protected_row_ids
from flowgate.flow.workflow.decision.service import _safe_label
from flowgate.flow.workflow.decision.continuation_options import provider_view_of, resolve_row_provider
from flowgate.shared import locale as request_locale


# ── Internal helpers ─────────────────────────────────────────────────────────────────

def _resolve_doc_class(doc: dict) -> str:
    """Extract doc_class (R/Q/B) from a document record."""
    type_code = (doc.get("type_code") or "").upper()
    if type_code == "B":
        return "B"
    if type_code == "Q":
        return "Q"
    return "R"


# ── Workflow sequence query ──────────────────────────────────────────────────────

def _compare_plan_revision(
    wp_doc_id: str,
    source_revision_no: object,
    *,
    known_plan_doc: Optional[dict] = None,
) -> tuple[Optional[dict], Optional[int], bool]:
    """Compare a stored plan revision with the current document revision once.

    The save-time stale-plan guard and the read-time freshness signal share this exact
    comparison so they cannot disagree about whether a poured row is current.
    """
    plan_doc = (
        known_plan_doc
        if known_plan_doc is not None
        and str(known_plan_doc.get("doc_id") or "") == wp_doc_id
        else db_documents.get_by_id(wp_doc_id)
    )
    if plan_doc is None:
        return None, None, False
    current_no = int(plan_doc.get("revision_no") or 0)
    try:
        source_no = int(source_revision_no)
    except (TypeError, ValueError):
        return plan_doc, current_no, False
    return plan_doc, current_no, source_no == current_no


def plan_revision_freshness(
    source_doc_id: object,
    source_revision_no: object,
    *,
    known_plan_doc: Optional[dict] = None,
) -> dict:
    """Return the public freshness fields for one sequence row's plan provenance."""
    if not source_doc_id or source_revision_no is None:
        return {"source_freshness": None, "source_current_revision_no": None}
    plan_doc, current_no, is_current = _compare_plan_revision(
        str(source_doc_id), source_revision_no, known_plan_doc=known_plan_doc
    )
    if plan_doc is None:
        return {"source_freshness": "missing", "source_current_revision_no": None}
    return {
        "source_freshness": "current" if is_current else "stale",
        "source_current_revision_no": current_no,
    }


def get_workflow_sequence(doc_id: str) -> dict:
    """Fetch the current workflow sequence + item statuses (for entering edit mode).

    Parameters
    ----------
    doc_id : str
        Target document canonical ID

    Returns
    -------
    dict
        doc_class, decided, sequence_id, and items including note/source provenance keys

    Raises
    ------
    LookupError
        "doc_not_found:{doc_id}" — document not found
    ValueError
        "sequence_not_decided:{doc_id}" — sequence not yet decided
    """
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")

    seq = db_wfseq.get_sequence_by_doc_id(doc_id)
    if seq is None:
        raise ValueError(f"sequence_not_decided:{doc_id}")

    from flowgate.workspace.document.core.constants import STEP_NOTE_MAX_CHARS

    items = db_wfseq.get_sequence_items(seq["id"])
    provider_view = provider_view_of(doc.get("project_id"))
    # an edit screen fixes rows by ``protected`` (not by status — a
    # protected report row is still pending) and sends every stored row back with its
    # ``item_id``.
    protected_ids = protected_row_ids(items)
    public_items = []
    for it in items:
        public_items.append({
            "id": it["id"],
            "item_id": it["id"],
            "protected": it["id"] in protected_ids,
            "source_wp_card_id": it.get("source_wp_card_id"),
            "item_seq": it["item_seq"],
            "type": it["type"],
            # rows already corrupted before this fix shipped still live in
            # workflow_sequence_items; degrade their display to the type name so the dialog
            # never shows "?????". No DB migration needed — the read path heals the view.
            "label": _safe_label(it["label"], it["type"], request_locale.current_locale()),
            "doc_class": it["doc_class"],
            "sort_order": it["sort_order"],
            "status": it["status"],
            # the note and its origin come back for EVERY row, not
            # just the ones a plan poured. The save replaces the whole pending block,
            # so a note this read left behind is a note the next save deletes.
            "note": it.get("note") or "",
            "source_doc_id": it.get("source_doc_id"),
            "source_revision_no": it.get("source_revision_no"),
            "review_count": int(it.get("review_count") or 0),
            "reviewer_provider_id": it.get("reviewer_provider_id"),
            "reviewer_provider_display_name": it.get("reviewer_provider_display_name"),
            "pre_instruction_text": it.get("pre_instruction_text"),
            "pre_instruction_attachment": db_wfseq.decode_pre_instruction_attachment(
                it.get("pre_instruction_attachment_json")
            ),
            **plan_revision_freshness(
                it.get("source_doc_id"), it.get("source_revision_no")
            ),
            **resolve_row_provider(
                it.get("provider_id"), it.get("provider_display_name"), provider_view
            ),
        })
    stale_source_count = sum(
        1 for item in public_items if item["source_freshness"] in {"stale", "missing"}
    )
    return {
        "doc_id": doc_id,
        "doc_class": _resolve_doc_class(doc),
        "decided": True,
        "sequence_id": seq["id"],
        # the server owns the one-line note cap. The screen takes this value
        # to draw the remaining character count and warn on overflow — keeping three copies of
        # the constant is why a silent 200-character truncation set in independently in three places.
        "note_max_chars": STEP_NOTE_MAX_CHARS,
        "has_stale_sources": stale_source_count > 0,
        "stale_source_count": stale_source_count,
        "items": public_items,
    }


# ── Edit workflow PENDING items ────────────────────────────────────────────────

def _normalized_sequence_note(value, *, strict: bool = False) -> str:
    """via the plan ②: the server re-trims every note it is handed.

    The dialog already trims, so this changes nothing on the normal path — that is the
    point. It means an AI worker PATCHing straight to the API cannot store a note the
    dialog could not have produced.

    ``strict`` is for the save path only. A note past the cap is not
    truncated but rejected with
    :class:`~flowgate.flow.workplan.plan.sequence.NoteTooLong`. Read paths must show legacy data as-is, so they keep the default (False).
    """
    from flowgate.flow.workplan.plan.sequence import normalize_note

    return normalize_note(value, strict=strict)


def assert_sequence_notes_fit(new_items: list[dict]) -> None:
    """Check every row's note length in one pass before saving.

    It runs outside the transaction first. Failing partway through the insert loop would leave
    the preceding rows already deleted, so a rejection would end with a half-emptied sequence.
    The offending row index is reported too, so the screen can point at that row.
    """
    from flowgate.flow.workplan.plan.sequence import NoteTooLong

    for index, item in enumerate(new_items or []):
        try:
            _normalized_sequence_note(item.get("note"), strict=True)
        except NoteTooLong as exc:
            exc.item_index = index
            raise


def assert_sequence_item_sources(new_items: list[dict]) -> None:
    """Refuse a revision number that names no document.

    The same rule is a CHECK constraint in the postgres/mysql schema. Catching it here as
    well is not redundancy for its own sake: it turns a raw driver error into the reason,
    and it is the only place the rule is enforced on SQLite, which cannot add the CHECK to
    an existing table (migration 079 sqlite header).
    """
    for index, item in enumerate(new_items or []):
        if item.get("source_revision_no") is not None and not item.get("source_doc_id"):
            raise ValueError(f"invalid_sequence_item:{index}:source_revision_no requires source_doc_id")


def assert_sequence_item_providers(new_items: list[dict]) -> None:
    """Normalize provider pairs and reject malformed PATCH rows before report expansion."""
    from flowgate.flow.workplan.plan.service import PROVIDER_ID_PATTERN

    controls = {chr(code) for code in range(0x20)} | {chr(0x7F)}
    for index, item in enumerate(new_items or []):
        raw_id = item.get("provider_id")
        if raw_id is None:
            provider_id = None
        elif isinstance(raw_id, str):
            provider_id = "".join(ch for ch in raw_id if ch not in controls).strip() or None
        else:
            provider_id = ""

        raw_name = item.get("provider_display_name")
        if raw_name is None:
            provider_name = None
        elif isinstance(raw_name, str):
            provider_name = "".join(ch for ch in raw_name if ch not in controls).strip() or None
        else:
            provider_name = str(raw_name).strip() or None

        if provider_id is not None and not PROVIDER_ID_PATTERN.fullmatch(provider_id):
            raise ValueError(f"invalid_sequence_item:{index}:provider_id_format_invalid")
        if provider_name is not None and provider_id is None:
            raise ValueError(
                f"invalid_sequence_item:{index}:provider_display_name requires provider_id"
            )
        if provider_name is not None and len(provider_name) > 191:
            raise ValueError(f"invalid_sequence_item:{index}:provider_display_name_too_long")
        item["provider_id"] = provider_id
        item["provider_display_name"] = provider_name
