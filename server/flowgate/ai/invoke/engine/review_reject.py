"""Automatic rejection of a document from a review verdict: the rejection text of a review
without a row id, the already-rejected check and the rejection write.
"""

from __future__ import annotations

import json
from typing import Optional

from flowgate.shared import ai_run_ports
from flowgate.workspace.document.repository import documents as db_docs

from flowgate.ai.invoke.engine.runtime import (
    REVIEW_REASON_MAX_CHARS,
    REVIEW_REASON_MAX_FINDINGS,
    REVIEW_REJECT_DENIED_STOP_CODE,
    REVIEW_REJECT_FAILED_STOP_CODE,
    _svc,
    logger,
)
from flowgate.ai.invoke.engine.oracle import normalize_ws as _normalize_ws, review_findings as _review_findings, review_key as _review_key


# The automatic rejection text. English on purpose: the earlier implementation task 4 forbids new Korean literals
# in server modules, and build_review_mention's own review instructions are English in every
# locale, so the rejection the same reviewer's findings produce matches what it reads.
REVIEW_REJECT_HEADING = "## Automated review rejection"

REVIEW_LOCUS_UNSPECIFIED = "(locus unspecified)"


def finding_line(finding) -> str:
    """One finding as a list line: its place and its note."""
    if isinstance(finding, dict):
        locus = _normalize_ws(finding.get("locus")) or REVIEW_LOCUS_UNSPECIFIED
        note = str(finding.get("note") or "").strip()
    else:
        locus, note = REVIEW_LOCUS_UNSPECIFIED, str(finding).strip()
    return f"- {locus}: {note}"


def build_auto_reject_reason(review: Optional[dict], slot: dict, api_base_url: Optional[str]) -> str:
    """The rejection text of a review that has no row id to name, and the text that items
    without a `review_id` key are matched by (_review_already_rejected).

    transition_document_review refuses an empty reason, and an `issues` verdict is allowed to
    carry neither a comment nor findings — so the heading is unconditional and the reason can
    never come out blank. Over-length is trimmed from the TAIL: the heading and the first
    findings are the part a reworker needs, and the full set stays one GET away.
    """
    findings = _review_findings(review)
    # a test card's scenario with cases left: the server's return, not a reviewer's rejection
    lines = [ai_run_ports.CASES_LEFT_HEADING if _cases_left(findings) else REVIEW_REJECT_HEADING]
    comment = (review or {}).get("comment")
    if comment and str(comment).strip():
        lines += ["", str(comment).strip()]
    shown = findings[:REVIEW_REASON_MAX_FINDINGS]
    if shown:
        lines.append("")
        lines += [finding_line(finding) for finding in shown]
    if len(findings) > REVIEW_REASON_MAX_FINDINGS:
        lines.append(
            f"({len(findings) - REVIEW_REASON_MAX_FINDINGS} further finding(s) omitted here.)"
        )
    lines += ["", f"GET {(api_base_url or '').rstrip('/')}/document/{slot['doc_id']}/reviews"]
    text = "\n".join(lines)
    return text[:REVIEW_REASON_MAX_CHARS] if len(text) > REVIEW_REASON_MAX_CHARS else text


def _cases_left(findings: list) -> bool:
    """The server's return of the cases left, which come first; the reviewer's questions may follow them."""
    first = findings[0] if findings else None
    return isinstance(first, dict) and first.get("cause") == ai_run_ports.CASES_LEFT


def _review_already_rejected(
    review: Optional[dict], slot: dict, api_base_url: Optional[str]
) -> bool:
    """Has THIS review row already been turned into a rejection?

    The unit of a rejection is one `document_reviews` row, not the document's momentary
    status. `('rejected', 'submit') -> 'revised'` erases the status the old guard read
    alone, so every landed rework could re-open the same complaint for a second rejection.

    Two item shapes answer the question, checked per item in stored order:

    * items that CARRY the `review_id` key are matched by that id and by nothing else --
      two different review rows with byte-identical findings are two separate rejections,
      as they should be (A8). A `review_id` key present but null/blank/whitespace/invalid
      names no row: it must not fall through to the legacy reason match below (A9), or a
      LATER review row that happens to render the same text would be swallowed by it.
    * items with NO `review_id` key at all are the pre-the earlier implementation shape, matched by their exact
      `reason` against the text this review would produce. `build_auto_reject_reason` is
      pure, so the same row always renders the same string, and a human-written reason
      never equals one (every automatic reason opens with a heading of its own).
    """
    review_key = _review_key((review or {}).get("id"))
    legacy_reason = None
    for item in slot.get("rejection_history") or []:
        if "review_id" in item:
            item_key = _review_key(item.get("review_id"))
            if review_key and item_key == review_key:
                return True
            continue        # a different (or unidentifiable) review row -- never fall through
        if legacy_reason is None:
            legacy_reason = build_auto_reject_reason(review, slot, api_base_url)
        if str(item.get("reason") or "") == legacy_reason:
            return True
    return False


def _auto_reject(slot: dict, review: Optional[dict], bundle: dict) -> dict:
    """Turn an `issues` verdict into a real rejection.

    Goes through pipeline_service.transition_document_review — the SINGLE writer of
    doc_review_status — with the chain issuer's real permissions, resolved by the same
    resolver the inbox auto-approve uses. Approval is never bypassed here and neither is
    rejection: an issuer without document.reject stops the chain instead of forcing it.
    """
    actor_user_id = bundle.get("issued_to")
    try:
        from flowgate.account.identity.repository import users as db_users
        from flowgate.flow.workflow.pipeline.routes import (
            _get_user_permissions as _resolve_user_permissions,
        )

        actor = db_users.get_by_id(actor_user_id) or {"user_id": actor_user_id, "is_admin": 0}
        permissions = _resolve_user_permissions(actor)
    except Exception as exc:  # noqa: BLE001
        logger.exception("review gate permission resolution failed for %s", actor_user_id)
        _svc()._log_review_annotation_failure("write", slot, bundle, exc)
        return {"ok": False, "stop_code": REVIEW_REJECT_DENIED_STOP_CODE, "detail": str(exc)}
    if "document.reject" not in permissions:
        detail = "issuer lacks document.reject"
        _svc()._log_review_annotation_failure("write", slot, bundle, detail)
        return {"ok": False, "stop_code": REVIEW_REJECT_DENIED_STOP_CODE,
                "detail": detail}
    # The review row holds the text; only a review without a row id has it copied into the rejection.
    reason = (None if _review_key((review or {}).get("id"))
              else build_auto_reject_reason(review, slot, bundle.get("api_base_url")))
    try:
        from flowgate.flow.workflow.pipeline.service import transition_document_review

        def reject() -> None:
            transition_document_review(
                doc_id=slot["doc_id"],
                action="reject",
                actor_user_id=actor_user_id,
                user_permissions=permissions,
                comment=reason,
                # 2.1.5: the review row this rejection is FOR, so the stored history item
                # carries a `review_id` key the next gate pass can match against
                # (_review_already_rejected above). A missing review, or a row without an id,
                # passes None -- the pre-existing behaviour: the item is written without the
                # key and falls back to legacy reason matching for it.
                review_id=(review or {}).get("id"),
            )

        if (review or {}).get("actual_provider_id"):
            # (T-1): the rejection and its attribution to the reviewing AI, one transaction.
            from flowgate.infra.db.connection import get_store

            with get_store().transaction():
                reject()
                _attribute_rejection(slot["doc_id"], review, actor_user_id)
        else:
            reject()                       # no provider evidence: the item is written as before (the issuer)
    except Exception as exc:  # noqa: BLE001 — the stored document is never touched
        logger.warning("review gate auto-reject failed for %s", slot["doc_id"], exc_info=True)
        _svc()._log_review_annotation_failure("write", slot, bundle, exc)
        return {"ok": False, "stop_code": REVIEW_REJECT_FAILED_STOP_CODE, "detail": str(exc)}
    return {"ok": True}


def _attribute_rejection(doc_id: str, review: Optional[dict], issuer: Optional[str]) -> None:
    """(T-1): the automatic rejection just written names the AI provider whose review rejected it
    as ``rejected_by`` (``rejected_by_kind`` ``ai``), the chain issuer only as ``requested_by``. In the rejection's own
    transaction; a review with no provider evidence leaves the item as the transition wrote it (the issuer)."""
    provider = (review or {}).get("actual_provider_id")
    review_id = (review or {}).get("id")
    if not provider:
        return
    from flowgate.flow.workflow.pipeline.service import parse_rejection_history, rejection_review_key

    doc = db_docs.get_by_id(doc_id) or {}
    history = parse_rejection_history(doc.get("rejection_history"))
    wanted = rejection_review_key(review_id) if review_id is not None else None
    target = next((item for item in reversed(history) if isinstance(item, dict)
                   and (wanted is None or rejection_review_key(item.get("review_id")) == wanted)), None)
    if target is None:
        return
    target["rejected_by"] = str(provider)
    target["rejected_by_kind"] = "ai"
    target["requested_by"] = issuer
    db_docs.update(doc_id, {"rejection_history": json.dumps(history, ensure_ascii=False)})
