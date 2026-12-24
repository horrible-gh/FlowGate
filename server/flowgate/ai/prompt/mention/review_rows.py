"""The current review of a document and its row id, as the worker mentions read them.

Moved out of ``service`` unchanged; ``service`` still exports every name defined here.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

from flowgate.shared import ai_run_ports

# Log records keep the logger name they had in ``service``.
logger = logging.getLogger("flowgate.ai.prompt.mention.service")


def rejection_rules():
    """The pipeline's rejection history rules: the one place the mention modules take them from."""
    from flowgate.flow.workflow.pipeline import rejection_history

    return rejection_history


def review_printed(item: dict, printed_review_id) -> bool:
    """Whether the review a mention prints (``printed_review_id``) already says what ``item`` was rejected for.
    A reason a person corrected is their own text, so no review stands for it."""
    rules = rejection_rules()
    key = rules.rejection_review_key(item.get("review_id"))
    return bool(key) and key == rules.rejection_review_key(printed_review_id) and not item.get("corrections")


def scenario_return_reason(doc: dict) -> Optional[str]:
    """The reason a rejected test card scenario was sent back with, for a rework asked without one: a person's as
    stored, a review's read from its row, under the heading of the cases left when the server returned those."""
    if doc.get("doc_review_status") != "rejected":
        return None
    rules = rejection_rules()
    history = rules.parse_rejection_history(doc.get("rejection_history"))
    last = history[-1] if history else {}
    if not rules.is_review_row_id(last.get("review_id")):
        return doc.get("rejection_reason")
    reason = rules.rejection_reason(last)
    return f"{ai_run_ports.CASES_LEFT_HEADING}\n{reason}" if rules.returned_cases_left(last) else reason


# ── Review prompt builder ───────────────────────────────────────────────────────

def identifiable_review_row_id(value) -> Optional[object]:
    """The value if it can BE a `document_reviews.id`, else None.

    Mirrors the inbox boundary's rule at the producing end — the same
    `pipeline_service.is_review_row_id` check the receiving side applies: the
    column is a positive integer, so a bool is not row 1, a blank/whitespace-only string
    names nothing, and neither does a non-numeric string. Without this, a value this
    function itself never PRODUCES (e.g. "abc") could still be accepted from a future
    caller. The value itself is returned unchanged — an int stays an int in the JSON
    example the worker copies back.
    """
    if not rejection_rules().is_review_row_id(value):
        return None
    return value


def resolve_current_review_and_row_id(
    current_review: Optional[dict], doc_id: str, revision_no: int
) -> tuple:
    """Pair the review content the mention prints with its row id.

    The mention is the producer of the `review_id` field, so the id has to be resolved HERE,
    inside the mention builder, rather than hoped for from whoever assembled `current_review`
    — that dict is a display bundle (verdict, findings, comment) and, on the real path
    (`token_routes._load_current_revision_review`), carries no id.

    Two steps, in this order:

      1. `current_review["id"]`, when the caller does carry it. A caller that supplies it is
         vouching that the content and the id came from the same read, so it is returned
         unchanged together with that same `current_review` — no query, and nothing here may
         second-guess it.
      2. otherwise ONE query for the document's latest review row, accepted only when it
         targets the revision this mention is about. Earlier attempts at this fix (the earlier implementation
         rev1-rev3) ran this SELECT independently of the caller's own read and then tried to
         prove, after the fact, that it landed on the physical row the caller displayed — first
         by matching `revision_no` alone, then by `reviewed_at`, then by every field the
         mention prints (`verdict`/`comment`/`findings`/`reviewed_at`). All three share the same
         flaw: `document_reviews` has no uniqueness constraint tying those fields to one row,
         `reviewed_at` is JST second-precision (`connection.now_iso()`, `timespec="seconds"`),
         and a second review row for the same revision can be byte-identical to the first in
         everything a human can see while still carrying a different id — comparing two
         independent reads can never expose that, because the two reads never share a
         transaction. The fix that removes the race instead of narrowing it is to stop reading
         twice: this function does not compare its own SELECT against `current_review` at all.
         `current_review` here is only a "there is a rejection to show" signal from the caller;
         the content actually printed and the id actually sent both come from this one query,
         so they can never disagree about which row they name. `token_routes.py` stays
         untouched (does not assign it) — once this function runs, the caller's bundle
         is used only to decide whether to look, and, on failure, as the fallback display; it is
         never trusted as the printed content when this query succeeds.

    Returns `(resolved_review, row_id)` when a usable row is found — the caller MUST print
    `resolved_review`, not the bundle it passed in, or the printed content and the id could once
    again name different rows. Returns `(None, None)` when there is no current review to answer,
    the row cannot be read, or it cannot be matched to `revision_no` — the caller keeps its own
    bundle for display and omits `review_id`. An invented id is the one outcome that must never
    happen: it would attach this response to nothing, or worse, to somebody else's rejection.
    """
    if not current_review:
        return None, None
    row_id = identifiable_review_row_id(current_review.get("id"))
    if row_id is not None:
        return current_review, row_id
    try:
        from flowgate.workspace.document.repository import document_reviews as db_reviews

        row = db_reviews.get_latest_by_doc(doc_id or "")
    except Exception:  # noqa: BLE001 — a mention must never fail over an optional field
        logger.warning("review row id lookup failed for %s", doc_id, exc_info=True)
        return None, None
    if not isinstance(row, dict):
        return None, None
    try:
        if int(row.get("revision_no") or 0) != int(revision_no or 0):
            return None, None
    except (TypeError, ValueError):
        return None, None
    row_id = identifiable_review_row_id(row.get("id"))
    if row_id is None:
        return None, None
    resolved_review = {
        "revision_no": int(revision_no or 0),
        "verdict": row.get("verdict"),
        "findings": _parse_review_findings(row.get("findings")),
        "comment": row.get("comment"),
        "reviewed_at": row.get("reviewed_at"),
    }
    return resolved_review, row_id


def _parse_review_findings(raw) -> list:
    """Normalize a `document_reviews.findings` value to the list form `current_review` carries.

    `get_latest_by_doc` returns the raw DB row, where `findings` is still the JSON array
    string `insert_review` stored; `current_review` (built by
    `token_routes._load_current_revision_review`) already parsed it into a list. Comparing
    the two content-equal instead of format-equal needs both in the same shape first --
    mirrors the parsing `_load_current_revision_review` does, kept local here rather than
    imported so the fix stays inside `mention_service.py` (scope).
    """
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return []
        return parsed if isinstance(parsed, list) else []
    return []
