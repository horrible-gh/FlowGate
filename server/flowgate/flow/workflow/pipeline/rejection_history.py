"""Rejection history of a document: review ids, parsing, provenance views and the response to a rejection."""
from __future__ import annotations

import json
from typing import Any

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.infra.db.connection import now_iso


# AI response length ceiling (fixed by the earlier implementation).
AI_RESPONSE_MAX_LEN = 4000


class _UnidentifiableReviewId:
    """The submission DID name a review row -- with a value that cannot be one.

    `True`, `""`, `"   "`, an explicit `null`, a float, a list: each is
    a claim about which rejection is being answered, and each is a broken one. Deliberately
    NOT the same thing as sending no `review_id` at all -- only the latter is the old
    mention the legacy latest-item fallback exists for. Folding a broken claim into
    "absent" is how one bad value ends up answering somebody else's rejection.
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return "<unidentifiable review_id>"


UNIDENTIFIABLE_REVIEW_ID = _UnidentifiableReviewId()


def is_review_row_id(value: Any) -> bool:
    """True only when `value` could BE a `document_reviews.id`.

    The column is an autoincrement primary key -- a positive integer, never a bool
    (`isinstance(True, int)` is True in Python, so bool is excluded first) and never an
    arbitrary string. A JSON round trip can turn 244 into "244", so a string is accepted
    too, but only when every character left after stripping is a decimal digit and the
    value it names is >= 1 -- `str.isdecimal()` is the predicate `int()` honors for a pure
    ASCII-digit string, closing both the Unicode-digit trap (a superscript digit character
    is `.isdigit()`-true but `int()` rejects it) and, with the `try/except`, the
    absurdly-long-digit-string trap (`int()` refuses beyond a few thousand digits). Either
    way the caller handed this function a value that cannot be a row id, so it resolves to
    False rather than propagating an exception through a boundary submitters control.
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value > 0
    if isinstance(value, str):
        text = value.strip()
        if not text or not text.isdecimal():
            return False
        try:
            return int(text) > 0
        except ValueError:
            return False
    return False


def rejection_review_key(value: Any) -> str:
    """One comparable form for a `document_reviews.id` stored in rejection_history.

    2.2.3. The column is an integer, but it round-trips through the
    rejection_history JSON and through an inbox request body, so it can come back as
    "244". Normalizing to a stripped string makes 244 and "244" one key. Values that
    cannot identify a review row -- None, a bool, an empty/whitespace-only string, a
    non-numeric string, a float, the UNIDENTIFIABLE_REVIEW_ID marker -- fold to the empty
    key, which matches nothing and is never an explicit target.
    """
    if not is_review_row_id(value):
        return ""
    return str(value).strip()


def parse_rejection_history(raw: Any) -> list:
    """documents.rejection_history as a list of dict items.

    The column is free-form JSON text. Absent, unparseable, not-a-list, or a list with
    non-dict entries all degrade to as much of an empty/clean history as can be salvaged
    -- a malformed column must never raise past this boundary or break a caller that only
    wants to know what happened before.
    """
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return []
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
    return []


def _review_row(review_id: Any) -> dict | None:
    """The review row a rejection names, or None when it names none or the row cannot be read."""
    key = rejection_review_key(review_id)
    if not key:
        return None
    try:
        from flowgate.workspace.document.repository import document_reviews as db_reviews
        return db_reviews.get_by_id(int(key))
    except Exception:
        return None


def names_review_of(doc_id: str, review_id: Any) -> bool:
    """Whether ``review_id`` names a stored review of ``doc_id``: only such a review can stand for a reason."""
    row = _review_row(review_id)
    return row is not None and row.get("doc_id") == doc_id


def _review_text(row: dict | None) -> str:
    """The comment and the findings (place and note) of a review row."""
    from flowgate.ai.invoke.engine.oracle import review_findings
    from flowgate.ai.invoke.engine.review_reject import finding_line

    comment = str((row or {}).get("comment") or "").strip()
    findings = "\n".join(finding_line(finding) for finding in review_findings(row))
    return "\n\n".join(part for part in (comment, findings) if part)


def rejection_reason(item: dict) -> str:
    """What one rejection_history item was rejected for.

    A reason a person corrected stands as stored. A review's rejection is read from its review row, else from the
    stored text; it is never blank, because a blank reason reads as "never rejected".
    """
    stored = item.get("reason")
    stored = stored if isinstance(stored, str) else ""
    key = rejection_review_key(item.get("review_id"))
    if not key or item.get("corrections"):
        return stored
    row = _review_row(key)
    return (_review_text(row) if row else "") or stored or f"Automated review rejection (review_id: {key})"


def returned_cases_left(item: dict) -> bool:
    """Whether the rejection is the server's return of the cases a test card's review left to run, told by the
    findings of its review row. A reason a person corrected is their own."""
    from flowgate.ai.invoke.engine.oracle import review_findings
    from flowgate.ai.invoke.engine.review_reject import cases_left

    row = None if item.get("corrections") else _review_row(item.get("review_id"))
    return row is not None and cases_left(review_findings(row))


def _counted_rejections(doc: dict | None) -> list:
    """The items that are rejections: they name a review row or carry a reason."""
    return [item for item in parse_rejection_history((doc or {}).get("rejection_history"))
            if rejection_review_key(item.get("review_id"))
            or (isinstance(item.get("reason"), str) and item["reason"].strip())]


def rejection_count(doc: dict | None) -> int:
    """The number of rejections of ``doc``."""
    return len(_counted_rejections(doc))


def history_count(doc: dict | None, review_count: int) -> int:
    """The entries of the review history: a rejection made from a review is part of that review's entry."""
    return review_count + sum(1 for item in _counted_rejections(doc)
                              if not rejection_review_key(item.get("review_id")))


def rejection_provenance_view(item: dict) -> dict:
    """Shape one rejection_history item's AI-provider evidence for API/UI.

    Resolves two independent, both-optional facts -- neither is stored redundantly on
    the item itself, and both are None-safe for a legacy row that predates this T:

    * ``rejection_provider`` -- when this rejection carries a ``review_id`` (an
      AUTOMATIC AI-review rejection, the earlier implementation 2.1.5), the ACTUAL reviewing AI, resolved
      from ``document_reviews`` at read time. The server logic that executed the
      auto-reject transition is never reported as "the AI" here --
      only the AI review run that produced the `issues` verdict is.
    * ``response_provider`` -- the AI that generated ``ai_response`` (the rework
      reply), if it was recorded with a run/provider snapshot (SSC).

    Returns a NEW dict; the source item is left untouched.
    """
    from flowgate.ai.invoke.engine.provenance import to_api_payload

    out = dict(item)
    rejection_provider = None
    row = _review_row(item.get("review_id"))
    if row is not None:
        rejection_provider = to_api_payload({
            "ai_run_id": row.get("review_run_id"),
            "actual_provider_id": row.get("actual_provider_id"),
            "actual_provider_name": row.get("actual_provider_name"),
        })
    out["rejection_provider"] = rejection_provider
    out["response_provider"] = to_api_payload({
        "ai_run_id": item.get("response_ai_run_id"),
        "actual_provider_id": item.get("response_actual_provider_id"),
        "actual_provider_name": item.get("response_actual_provider_name"),
    })
    return out


def enrich_rejection_history_provenance(history: list) -> list:
    """Apply :func:`rejection_provenance_view` across a whole rejection_history list.

    Every document read path that surfaces ``rejection_history`` (api/v1/document_routes,
    documents/routers/documents) calls this ONE function so the derived provider fields
    cannot drift between the console UI and the T-API worker view.
    """
    return [rejection_provenance_view(item) for item in history if isinstance(item, dict)]


def resolve_rejection_target(
    history: list, *, rejection_id: str | None = None, review_id: Any = None,
) -> dict | None:
    """Resolve one rejection using the recorder's authoritative targeting contract."""
    if not history:
        return None
    if rejection_id is not None:
        return next(
            (item for item in history
             if isinstance(item, dict) and item.get("rejection_id") == rejection_id),
            None,
        )
    if review_id is None:
        target = history[-1]
        return target if isinstance(target, dict) else None
    wanted = rejection_review_key(review_id)
    if not wanted:
        return None
    return next(
        (item for item in history
         if isinstance(item, dict)
         and "review_id" in item
         and rejection_review_key(item.get("review_id")) == wanted),
        None,
    )


def record_rejection_response(
    *,
    doc_id: str,
    response_text: str | None,
    recorded_by: str,
    revision_no: int | None,
    review_id: Any = None,
    rejection_id: str | None = None,
    response_ai_run_id: str | None = None,
    response_actual_provider_id: str | None = None,
    response_actual_provider_name: str | None = None,
) -> dict | None:
    """Annotate the rejection this response answers with how the AI addressed it.

    Reviewer intent: the AI's response to a rejection arrives
    *with the inbox re-submission* of the rejected document — the body stays the
    body, and this records, against a rejection_history item, what the AI
    did about the reviewer's comment. There is no separate manual-input UI/API.

    Which item:

    * ``review_id`` given and identifying → the item carrying that same `review_id`,
      compared through :func:`rejection_review_key` so 244 and "244" are one row. If
      several items carry it (a defensive case — one review row makes one rejection),
      the FIRST one written wins; the later duplicates are ghosts and must not collect
      the answer. If NO item carries it, nothing is recorded and ``None`` comes back:
      a stale or mistaken submission losing its response is strictly better than it
      overwriting a different rejection's.
    * ``review_id`` given but unable to name a row — a bool, a blank string, an explicit
      null, UNIDENTIFIABLE_REVIEW_ID from the inbox boundary → nothing is recorded and
      ``None`` comes back. A broken claim is NOT an absent one, so it must not reach the
      fallback below: the whole point of that rule is that one malformed value cannot
      quietly answer a different rejection.
    * ``review_id`` absent — the default, i.e. the pre-0458 mention that has no such field
      and every internal caller that has no review row to name → the legacy latest-item
      policy, unchanged. Compatibility only; it never covers for an explicit id.

    Re-submitting with the same target overwrites that one item idempotently — no new
    history entry is ever appended. Returns the updated item, or None if there is
    nothing to record (blank response, missing document, no history, an explicit
    ``review_id`` that names no item, or one that cannot name any item).
    """
    text = (response_text or "").strip()
    if not text:
        return None
    if rejection_id is None and review_id is not None and not rejection_review_key(review_id):
        # A rejection_id, when supplied, is the authoritative opaque target. Only validate
        # the legacy review-row target when no rejection_id can decide the item.
        return None
    if len(text) > AI_RESPONSE_MAX_LEN:
        text = text[:AI_RESPONSE_MAX_LEN]

    doc = db_docs.get_by_id(doc_id)
    if not doc:
        return None

    history: list = parse_rejection_history(doc.get("rejection_history"))
    if not history:
        return None

    target = resolve_rejection_target(
        history, rejection_id=rejection_id, review_id=review_id,
    )
    if target is None:
        return None

    target["ai_response"] = text
    target["responded_at"] = now_iso()
    target["response_recorded_by"] = recorded_by
    target["response_revision_no"] = revision_no
    # SSC: the rework run's OWN effective provider, never the review's or a
    # stale prior response's -- callers resolve it fresh per call via
    # ai_invoke.provenance.resolve_run_provenance and pass the snapshot in.
    target["response_ai_run_id"] = response_ai_run_id
    target["response_actual_provider_id"] = response_actual_provider_id
    target["response_actual_provider_name"] = response_actual_provider_name

    db_docs.update(doc_id, {
        "rejection_history": json.dumps(history, ensure_ascii=False),
        "updated_at": now_iso(),
    })
    return target
