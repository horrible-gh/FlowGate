"""Inbox review handler: review round and receipt replies, review provenance and the review submission.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import json
import os
from typing import Any, Optional

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.account.identity.tokens import service as token_service

from flowgate.workspace.document.inbox.routes_common import (
    _CASE_REVIEW_CONFIRM_COPY, _DRY_RUN_COPY, _dryrun_max, _fail, _help_url, _token_scratch_dir, _truthy,
    validate_doc_path,
)
from flowgate.workspace.document.inbox.routes_body import _submission_text
from flowgate.workspace.document.inbox.routes_encoding import (
    _ENCODING_FIELD_LABELS, _encoding_guard, _ENCODING_GUARD_COPY, _encoding_validation_result,
)
from flowgate.workspace.document.inbox.routes_checks import (
    _check_context_binding, _converted_root_fail, _disposed_group_fail, _permission_denied,
)


class _ReviewTokenAlreadyClaimed(Exception):
    """Raised inside the review transaction when the token was consumed elsewhere."""


class _ReviewReceiptClaimFailed(Exception):
    """Raised when a validated receipt loses its single-use CAS race."""


class _ReviewRoundMoved(Exception):
    """Raised inside the review transaction when the document left the review round its receipt was issued for."""


class _ReviewRootConverted(Exception):
    """Raised inside the review transaction when the document was converted meanwhile; carries the refusal."""

    def __init__(self, response: JSONResponse):
        super().__init__("root_superseded")
        self.response = response


_REVIEW_ROUND_DUPLICATE_MESSAGES = {
    "ko": "이 AI 검수 회차에는 이미 등록된 결과가 있어 두 번째 검수 결과를 등록하지 않았습니다.",
    "en": "This AI review round already has a registered verdict; no second review was added.",
    "ja": "このAIレビューラウンドには既に結果が登録されているため、二番目のレビューは登録しませんでした。",
}


def _review_round_duplicate(existing: Optional[dict], doc_id: str, locale: str) -> JSONResponse:
    """The answer to a second submission for one review round.

    The first durable verdict IS that round's result: nothing is inserted, nothing is
    overwritten, and the response names the row that already won so the caller reads a
    finished round rather than a transient failure worth retrying.
    """
    messages = _REVIEW_ROUND_DUPLICATE_MESSAGES
    return JSONResponse(status_code=409, content={
        "ok": False,
        "http_status": 409,
        "code": "review_round_already_registered",
        "doc_id": doc_id,
        "registered": False,
        "review_id": (existing or {}).get("id"),
        "verdict": (existing or {}).get("verdict"),
        "reviewed_at": (existing or {}).get("reviewed_at"),
        "error_message": messages.get(locale) or messages["ko"],
        "help_url": _help_url(),
    })


_REVIEW_RECEIPT_MESSAGES = {
    "ko": {
        "receipt_missing": "review receipt가 필요합니다.",
        "receipt_invalid": "review receipt가 유효하지 않습니다.",
        "receipt_expired": "review receipt가 만료되었습니다.",
        "receipt_superseded": "review receipt가 새 dry-run으로 대체되었습니다.",
        "receipt_used": "review receipt가 이미 사용되었습니다.",
        "receipt_binding_mismatch": "review receipt가 현재 token/context/target에 바인딩되지 않았습니다.",
        "receipt_stale_revision": "review receipt의 대상 revision이 더 이상 현재 revision이 아닙니다.",
        "receipt_payload_mismatch": "review receipt의 검증 payload와 제출 payload가 다릅니다.",
    },
    "en": {
        "receipt_missing": "A review receipt is required.",
        "receipt_invalid": "The review receipt is invalid.",
        "receipt_expired": "The review receipt has expired.",
        "receipt_superseded": "The review receipt was superseded by a newer dry-run.",
        "receipt_used": "The review receipt has already been used.",
        "receipt_binding_mismatch": "The review receipt is not bound to this token/context/target.",
        "receipt_stale_revision": "The review receipt targets a stale document revision.",
        "receipt_payload_mismatch": "The submitted review payload does not match the receipt.",
    },
    "ja": {
        "receipt_missing": "review receiptが必要です。",
        "receipt_invalid": "review receiptが無効です。",
        "receipt_expired": "review receiptの有効期限が切れています。",
        "receipt_superseded": "review receiptは新しいdry-runに置き換えられました。",
        "receipt_used": "review receiptは使用済みです。",
        "receipt_binding_mismatch": "review receiptが現在のtoken/context/targetに紐付いていません。",
        "receipt_stale_revision": "review receiptの対象revisionは現在のrevisionではありません。",
        "receipt_payload_mismatch": "提出payloadがreview receiptの検証内容と一致しません。",
    },
}


def _review_receipt_failure(reason: str, locale: str) -> JSONResponse:
    messages = _REVIEW_RECEIPT_MESSAGES.get(locale) or _REVIEW_RECEIPT_MESSAGES["ko"]
    return JSONResponse(status_code=409 if reason != "receipt_missing" else 400, content={
        "ok": False,
        "http_status": 409 if reason != "receipt_missing" else 400,
        "code": "review_receipt_rejected",
        "reason": reason,
        "error_message": messages[reason],
        "help_url": _help_url(),
    })


def _review_provenance_impl(token_rec: dict, doc_id: str) -> dict[str, Any]:
    """Server-owned provider evidence for one review submission.

    The three states of ``fallback_used`` are decided ONLY from the ai-invoke run
    record this token is bound to — never from the submitted payload, never from the
    project's current provider settings:

    ==========================================  =============  ==========
    evidence in the verified review run         fallback_used  API reads
    ==========================================  =============  ==========
    both provider ids present and different     True           true
    both present and equal                      False          false
    anything else                               (row omitted)  null
    ==========================================  =============  ==========

    "Anything else" is a run missing either provider id. Those store every provider
    column NULL: with one id missing there is no evidence that the requested provider is
    what actually ran, and the old ``bool(requested and actual and requested != actual)``
    collapsed exactly that unknown into ``False`` - "we checked, no fallback happened" -
    which is a different claim from "we could not check". provider_source is derived from
    the same two ids, so it must not be guessed ("fallback"/the run's selected source)
    from evidence too incomplete to decide, and attempt_no is snapshotted only alongside
    the evidence it belongs to.

    ``review_run_id`` is deliberately NOT part of that table. It
    is the run's IDENTITY, not evidence about a provider, and it is what makes a review
    row belong to a round: the document-review loop reads its own verdicts back by it
    (``review._document_loop_review_view``) and the duplicate barrier keys on it. While
    it was folded into the provider block, a run with an incomplete provider snapshot
    wrote a verdict nothing could attribute - so it is now stamped from the verified run
    alone, and the provider columns stay independently NULL-able.

    Which runs may stamp it:

    * a top-level review run (``action_scope == "review"``);
    * a document review loop currently executing its REVIEW stage. Such a loop is
      admitted under the scope of its FIRST hop, so a loop that ``starts_with_rework``
      - the shape the UI posts for a rejected document (action_scope=rework, folded to
      ``edit``) - is an edit-scope run for its whole life. Gating on that admission scope
      dropped the provenance of reviews those loops wrote: their verdicts read back as a
      foreign run's, the hop showed no durable progress, and the loop relaunched the same
      review round. The stage, not the admission scope, is the axis here; the submitted token is review-scoped and bound to this run
      and this document either way (Step 3 above), so no non-review caller reaches here.

    For that loop stage the requested provider is the loop's own ``reviewer_provider_id``
    rather than the run's first-hop snapshot - otherwise a rework-first loop would report
    its ordinary rework -> review stage switch as a provider ``fallback``.

    Lookup failures degrade gracefully (empty provenance) rather than failing the whole
    registration: a review that reached this point is a real result, and the provider
    columns are provenance, not the artifact.
    """
    run_id = token_rec.get("ai_run_id")
    if not run_id:
        return {}
    try:
        from flowgate.ai.invoke.engine.runtime import (
            REVIEW_HOP_KIND,
            get_run_record,
        )
        review_run = get_run_record(run_id)
        if not review_run or review_run.get("doc_ref") != doc_id:
            return {}
        loop = review_run.get("document_review_loop") or {}
        loop_review_hop = bool(loop) and REVIEW_HOP_KIND in (
            loop.get("current_stage"), review_run.get("hop_kind"),
        )
        if review_run.get("action_scope") != "review" and not loop_review_hop:
            return {}
        provenance: dict[str, Any] = {"review_run_id": run_id}
        review_intent = review_run.get("review_intent")
        if review_intent in ("normal", "rerun"):
            provenance["review_intent"] = review_intent
            superseded_id = review_run.get("review_admission_superseded_review_id")
            if review_intent == "rerun" and superseded_id is not None:
                provenance["superseded_review_id"] = int(superseded_id)

        requested_id = (
            loop.get("reviewer_provider_id") if loop_review_hop
            else review_run.get("requested_provider_id")
        )
        actual_id = review_run.get("provider_id")
        if not requested_id or not actual_id:
            return provenance
        fallback_used = requested_id != actual_id
        provenance.update({
            "requested_provider_id": requested_id,
            "actual_provider_id": actual_id,
            "actual_provider_name": (review_run.get("provider") or {}).get("name"),
            "provider_source": (
                "fallback" if fallback_used else review_run.get("selected_provider_source")
            ),
            "attempt_no": int(review_run.get("attempt_no") or 0) or None,
            "fallback_used": fallback_used,
        })
        return provenance
    except Exception:
        return {}


def _review_provenance(token_rec: dict, doc_id: str) -> dict[str, Any]:
    """Public entry point for review provenance.

    ``_review_provenance_impl`` above is main's own 0583 review-round-aware body, kept
    byte-for-byte as main has it so this file merges against main without conflict.
    Its own early guard is blind to one shape ``effective_action_scope`` (the common
    0582 provenance helper) already knows how to read: a document_review_loop hop can
    rewrite ``hop_kind`` to "review"/"rework" without leaving a ``document_review_loop``
    record behind to read a ``current_stage`` from, and the impl's guard treats that as
    a plain non-review run, returning ``{}`` before it ever looks at the provider ids.

    This wrapper only re-derives provenance through the common helper
    (``resolve_run_provenance``) when the impl came back empty -- an ordinary
    submission (impl succeeds on its own) still calls ``get_run_record`` exactly once.
    """
    provenance = _review_provenance_impl(token_rec, doc_id)
    if provenance:
        return provenance
    run_id = token_rec.get("ai_run_id")
    if not run_id:
        return {}
    try:
        from flowgate.ai.invoke.engine.provenance import (
            effective_action_scope,
            resolve_run_provenance,
        )
        from flowgate.ai.invoke.engine.runtime import get_run_record

        review_run = get_run_record(run_id)
        if not review_run or review_run.get("doc_ref") != doc_id:
            return {}
        if effective_action_scope(review_run) != "review":
            return {}
        loop = review_run.get("document_review_loop") or {}
        requested_id = loop.get("reviewer_provider_id") or review_run.get("requested_provider_id")
        run_for_resolve = {**review_run, "requested_provider_id": requested_id}
        snapshot = resolve_run_provenance(run_id, doc_id=doc_id, run=run_for_resolve)
        result: dict[str, Any] = {"review_run_id": run_id}
        review_intent = review_run.get("review_intent")
        if review_intent in ("normal", "rerun"):
            result["review_intent"] = review_intent
            superseded_id = review_run.get("review_admission_superseded_review_id")
            if review_intent == "rerun" and superseded_id is not None:
                result["superseded_review_id"] = int(superseded_id)
        if snapshot:
            result.update({k: v for k, v in snapshot.items() if k != "ai_run_id"})
        return result
    except Exception:
        return {}


_VERDICTS = ("pass", "issues", "hold")
_VERDICT_REFUSED = "verdict must be one of: pass, issues, hold"


def _verdict_left_out(verdict: Any) -> bool:
    return verdict is None or verdict == ""


def _ends_by_its_cases(doc_id: str) -> bool:
    """``doc_id`` is a test card's scenario, kept by the scenario API or by its document: its review ends by its cases,
    whatever verdict is sent (``_case_review_answer``)."""
    from flowgate.delivery.verify.repository import scenario_store
    from flowgate.delivery.verify.runs import spec_results

    doc = db_docs.get_by_id(doc_id)
    return spec_results.scenario_only(doc) or scenario_store.scenario_of_anchor(doc) is not None


def _case_review_answer(doc: dict, verdict: Optional[str], ai_run_id: Optional[str], locale: str) -> dict:
    """What the cases of the test scenario ``doc`` answer to the end of its review (through ``ai_run_ports``).

    ``{"refused": response}``: a case has no verdict yet, the round's one question, or cases that cannot be read (the
    card never moves on case results that could not be confirmed). ``{"verdict", "findings"}``: what the server stores
    instead of what was sent; ``findings`` None keeps the ones sent. ``{}``: what was sent stands (a ``hold``, a TS on
    no test card)."""
    from flowgate.shared import ai_run_ports

    if verdict == "hold":
        return {}
    try:
        answer = ai_run_ports.case_review_end(doc, ai_run_id) or {}
    except Exception:  # noqa: BLE001 — not confirmed: refused, the reviewer submits again
        import logging
        logging.getLogger(__name__).warning("case results not read for the review of %s", doc["doc_id"], exc_info=True)
        answer = {"code": "case_reviews_unreadable", "cases": []}
    code = answer.get("code")
    if code is None:
        return answer
    if code == ai_run_ports.CASE_REVIEW_CONFIRM:
        copy = _CASE_REVIEW_CONFIRM_COPY.get(locale) or _CASE_REVIEW_CONFIRM_COPY["ko"]
        return {"refused": _fail(
            409, copy["ask"] + (copy["last"] if answer["last_registration"] else ""),
            error={"code": code, "details": {"last_registration": answer["last_registration"]}})}
    url = answer.get("reviews") or f"/flowgate/api/v1/documents/{doc['doc_id']}/test-spec/case-reviews"
    message = "The case results of this scenario could not be read; submit the verdict again."
    if code == ai_run_ports.CASE_REVIEWS_MISSING:
        item = '{"case_id", "exec_id", "verdict"}' if answer.get("reviews") else '{"case_id", "result"}'
        message = (f"Write a result (pass / fail) for every case before the end of the review: POST {url} "
                   f'{{"results": [{item}]}}. '
                   + ("A case that is itself wrong is a fail with a remark. " if answer.get("reviews") else "")
                   + "Cases without a result: " + ", ".join(case["case_id"] for case in answer["cases"]))
    return {"refused": _fail(409, message, error={
        "code": code, "details": {"cases": answer["cases"], "case_reviews": url}})}


def _question_findings(findings: list) -> list:
    """The findings sent that are declared as a question's (``"cause": "question"``)."""
    return [item for item in findings if isinstance(item, dict) and item.get("cause") == "question"]


def _handle_review_submission(request: Request, raw_token: str, body: dict) -> JSONResponse:
    """Store an AI review result for action: review (document_reviews child record).

    A review belongs to its target document rather than being a document itself.
    Collection is automatic, while a person makes the approval or rejection decision.
    Payload: {project, doc_id, verdict(pass|issues|hold), findings:[{locus,note}], comment?}
    The server derives the finding count from findings; the AI does not provide the number.
    On a test card's scenario the submission is the end of the review: ``pass``, ``issues`` and no verdict are the
    same, and the server stores what the cases come to (step 5.93). ``hold`` stays a verdict.
    """
    from flowgate.workspace.document.repository import document_reviews as db_reviews

    # ── Step 1: Field validation ──
    project = body.get("project")
    doc_id_raw = body.get("doc_id") or body.get("doc_ref") or body.get("target_id")
    verdict = body.get("verdict")
    findings = body.get("findings", [])
    comment = body.get("comment")

    # a verdict may now arrive as a FILE. The overall comment is long
    # Korean prose, and squeezing it through a command line is how it gets mangled into the
    # ???? the encoding guard then rejects. Document registration also supports `doc_path`.
    #
    # Deliberate scope note: only the doc_path × content pair is exclusive. Sending NEITHER
    # stays legal and keeps meaning "the verdict is inline in this request" — that is the
    # shape the [Copy Mention] review path uses and must remain supported.
    # A request with neither a source nor an inline verdict still fails, on the verdict
    # check below.
    review_doc_path: Optional[str] = body.get("doc_path")
    review_content: Optional[str] = body.get("content")
    if review_doc_path is not None and review_content is not None:
        return _fail(400, "Exactly one of doc_path or content must be provided")
    external_source = review_doc_path is not None or review_content is not None

    if not project:
        return _fail(400, "Required field missing: project")
    if not doc_id_raw:
        return _fail(400, "Required field missing: doc_id")
    # Only the review of a test card's scenario may leave the verdict out; which document this is, is read once the
    # token is bound to it. Until then the missing verdict stays the answer.
    no_verdict: Optional[JSONResponse] = None
    if not external_source:
        if verdict not in _VERDICTS:
            no_verdict = _fail(400, _VERDICT_REFUSED)
            if not _verdict_left_out(verdict):
                return no_verdict
        if not isinstance(findings, list):
            return no_verdict or _fail(400, "findings must be a list")
    project = str(project)
    doc_id = str(doc_id_raw)

    # ── Step 2: Authentication ──
    try:
        token_rec = token_service.verify(raw_token)
    except HTTPException as exc:
        return no_verdict or _fail(exc.status_code, exc.detail)

    # ── Step 3: Context binding (action, project, group, doc — in that order) ──
    # The scope guard is what stops an "edit" token from being replayed as a review (and,
    # conversely, a review token from editing). It is the `action`
    # axis of the shared check now, so it reads the same here as in the other three.
    #
    # The old third line let ANY token through on an empty doc_ref. The shared check
    # narrows that waiver to a human legacy token — one whose row names no AI run
    # and no provider — and writes an audit line when it is used. A provider-run review
    # token must now match its document exactly.
    binding_failure = _check_context_binding(
        action_handler="review", project=project, doc=doc_id,
        token_rec=token_rec, target_doc_id=doc_id,
    )
    if binding_failure is not None:
        return no_verdict or binding_failure
    if no_verdict is not None and not _ends_by_its_cases(doc_id):
        return no_verdict

    # ── Step 3.5: load the verdict from its file / inline blob ──
    # Same three failure messages as _handle_new/_handle_edit, and the same two reusable
    # pieces (validate_doc_path + _submission_text) — a second implementation of "is this
    # path inside the scratch dir" is exactly how one of them drifts open.
    if external_source:
        if review_doc_path is not None:
            scratch_dir = token_rec.get("scratch_dir") or _token_scratch_dir(
                token_rec["project"], token_rec["token_id"]
            )
            if not validate_doc_path(review_doc_path, scratch_dir):
                return _fail(422, f"doc_path is not accessible: {review_doc_path}")
            if not os.path.isfile(review_doc_path):
                return _fail(422, f"doc_path file does not exist: {review_doc_path}")
        try:
            raw_payload = _submission_text(review_doc_path, review_content)
        except OSError as exc:
            return _fail(422, f"doc_path is not readable: {review_doc_path} ({exc})")
        try:
            parsed_payload = json.loads(raw_payload or "")
        except ValueError as exc:
            return _fail(400, f"Review payload is not valid JSON: {exc}")
        if not isinstance(parsed_payload, dict):
            return _fail(400, "Review payload must be a JSON object")
        # The file wins for the verdict itself; project/doc_id stay bound to what the
        # request declared, because the token was already checked against those two.
        merged = {k: v for k, v in body.items() if k not in ("doc_path", "content")}
        merged.update(parsed_payload)
        body = merged
        verdict = body.get("verdict")
        findings = body.get("findings")
        comment = body.get("comment")
        if findings is None:
            findings = []
        if verdict not in _VERDICTS and not (_verdict_left_out(verdict) and _ends_by_its_cases(doc_id)):
            return _fail(400, _VERDICT_REFUSED)
        if not isinstance(findings, list):
            return _fail(400, "findings must be a list")

    actor_user_id: str = token_rec["issued_to"]

    # ── Step 4: Permission ──
    if not has_permission(actor_user_id, project, "project.document.update"):
        return _permission_denied("Insufficient permissions for this operation")

    # ── Step 5: Referential integrity ──
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(422, f"Referenced document {doc_id} does not exist")

    # Disposed-group guard: a review is a forward action on the
    # target document; reject it when the group has been discarded.
    disposed = _disposed_group_fail(doc.get("group_id"), "Review")
    if disposed is not None:
        return disposed

    # A root succeeded by an R<->B conversion is history: its review belongs to the live root.
    converted = _converted_root_fail(doc)
    if converted is not None:
        return converted

    # ── Step 5.9: block real registration of corrupted text + body-fingerprint match ──
    # Normalize the locale using the same rule as new/edit after token verification.
    _locale = template_provision.normalize_locale(
        token_rec.get("continuation_locale") or request.headers.get("x-locale")
    )
    _review_encoding_fields: dict[str, Optional[str]] = {}
    if isinstance(comment, str) and comment:
        _review_encoding_fields["comment"] = comment
    for _fi, _finding in enumerate(findings):
        if isinstance(_finding, dict):
            if _finding.get("note"):
                _review_encoding_fields[f"findings[{_fi}].note"] = _finding.get("note")
            if _finding.get("locus"):
                _review_encoding_fields[f"findings[{_fi}].locus"] = _finding.get("locus")
    _review_encoding_fail = _encoding_guard(
        fields=_review_encoding_fields,
        fingerprint_field="comment",
        body_sha256=body.get("body_sha256"),
        body_chars=body.get("body_chars"),
        force_encoding_reason=body.get("force_encoding_reason"),
        locale=_locale,
        fingerprint_bypasses_corruption=False,
        # review is the one path where an AI-authored
        # force_encoding_reason can never bypass a real corruption signal.
        allow_force_bypass=False,
        # review fields are JSON values, not a body file, so they
        # carry no probe; with no escape hatch the legacy rule alone stays in force.
        hard_signals=False,
    )
    if _review_encoding_fail is not None:
        return _review_encoding_fail

    # ── Step 5.92: a review names documents by their card, never by a document number ──
    # The comment and the findings are read by the user. Before the dry-run gate, like the
    # encoding guard, so a dry-run answers what the real submission would.
    from flowgate.flow.card.identity import document_mentions
    _review_numbers = document_mentions.find(
        doc.get("group_id"),
        [_review_encoding_fields[_key] for _key in sorted(_review_encoding_fields)], _locale)
    if _review_numbers:
        return _fail(
            422,
            document_mentions.message(_review_numbers, _locale, field="comment"),
            error={"code": "invalid_content", "details": document_mentions.details(_review_numbers)},
        )

    # ── Step 5.93: a test card's scenario ends by its cases, not by the verdict sent ──
    # Before the dry-run gate, so a dry-run answers what the real submission would. The cases left are always told and
    # are a reason of their own, so the round counts; the reviewer's questions are kept after them.
    if str(doc.get("type_code") or "").upper() == "TS":
        ended = _case_review_answer(doc, verdict, token_rec.get("ai_run_id"), _locale)
        if ended.get("refused") is not None:
            return ended["refused"]
        verdict = ended.get("verdict") or verdict
        if ended.get("findings") is not None:
            findings = [*ended["findings"], *_question_findings(findings)]

    # ── Step 5.95: provider provenance ──
    # The token binds this submission to a live run. Provider evidence is server-owned;
    # model payload and mutable project settings never participate. Computed BEFORE the
    # dry-run gate so a dry-run performs exactly the server-side resolution a real
    # submit does — it just never writes any of it. It is a read of in-memory run state
    # and cannot fail the request (see _review_provenance).
    review_provider = _review_provenance(token_rec, doc_id)

    # The identity is computed only after external JSON has been merged and every current
    # validation has passed. Key order/whitespace are immaterial; findings order and all
    # semantically relevant review/encoding values remain significant.
    #
    # The receipt is bound to the review ROUND (``db_rounds.round_revision``), not the bare document revision: a test
    # card's scenario anchor keeps its revision while its scenario changes, so a revision-bound receipt issued in one
    # round would register the same verdict in the next one. The dry run binds the round it saw; a scenario changed
    # before the real submission is ``receipt_stale_revision`` (dry-run again), and the transaction below checks the
    # round once more at the write. Every other document's round is its revision, as before.
    from flowgate.delivery.report.review import review_receipt as review_receipt_service
    from flowgate.workspace.document.repository import document_review_rounds as db_rounds
    round_revision = db_rounds.round_revision(doc)
    receipt_identity = review_receipt_service.payload_identity(
        doc_id=doc_id, revision_no=round_revision, verdict=verdict, findings=findings,
        comment=comment, body_sha256=body.get("body_sha256"),
        body_chars=body.get("body_chars"),
        force_encoding_reason=body.get("force_encoding_reason"),
    )

    if _truthy(body.get("dry_run")):
        limit = _dryrun_max()
        cnt = int(token_rec.get("dry_run_count") or 0)
        copy = _DRY_RUN_COPY.get(_locale) or _DRY_RUN_COPY["ko"]
        if cnt >= limit:
            return JSONResponse(status_code=429, content={
                "ok": False, "http_status": 429,
                "error_message": copy["limit"].format(limit=limit),
                "help_url": _help_url(), "dry_run_count": cnt, "dry_run_remaining": 0,
            })
        _review_validation = _encoding_validation_result(
            fields=_review_encoding_fields,
            fingerprint_field="comment",
            body_sha256=body.get("body_sha256"),
            body_chars=body.get("body_chars"),
            force_encoding_reason=body.get("force_encoding_reason"),
            fingerprint_bypasses_corruption=False,
        )
        # second, independent fail-closed layer. Step 5.9 above
        # (allow_force_bypass=False) already rejects a corrupted review before
        # this point is ever reached, but this refuses to mint a receipt on the same
        # corruption_detected fact too -- so a future caller of issue() outside this
        # route, or a regression in the Step 5.9 guard, still cannot make it durable.
        if _review_validation.get("corruption_detected"):
            _display_name = _ENCODING_FIELD_LABELS[_locale].get("body", "body")
            return _fail(422, _ENCODING_GUARD_COPY[_locale]["corrupted_no_force"].format(field=_display_name))
        issued = review_receipt_service.issue(
            token_rec=token_rec, project_id=project, group_id=token_rec.get("group_id"),
            doc_id=doc_id, revision_no=round_revision, identity=receipt_identity,
            validation=_review_validation,
        )
        return JSONResponse(status_code=200, content={
            "ok": True, "dry_run": True,
            "would_register": {
                "action": "review", "doc_id": doc_id, "verdict": verdict,
                "finding_count": len(findings),
                "checks_passed": ["auth", "context_binding", "permission", "referential_integrity"],
            },
            "dry_run_count": cnt + 1, "dry_run_remaining": limit - (cnt + 1),
            "message": copy["ok"], **issued,
        })

    receipt_reason = review_receipt_service.classify(
        body.get("receipt"), token_rec=token_rec, project_id=project,
        group_id=token_rec.get("group_id"), doc_id=doc_id, revision_no=round_revision,
        identity=receipt_identity,
    )
    if receipt_reason != "ok":
        return _review_receipt_failure(receipt_reason, _locale)

    # ── Step 5.97: one durable verdict per AI review round ──
    # The receipt/token CAS below guarantees "one review per TOKEN". That is a
    # different unit from a review ROUND: the document-review loop reissues a token
    # per stage retry, so a second token for the same (run, document, revision) is
    # a shape that previously caused duplicate verdicts. The round
    # identity is server-owned -- it comes from _review_provenance above, never from
    # the submitted payload -- and attempt_no / a requested-vs-actual provider
    # difference are movements INSIDE one round, not evidence of a new one.
    #
    # A run id is what makes a round addressable, so a submission without one (a
    # human/legacy/copy-mention review) is left exactly as it was: unclaimed, and
    # unaffected by this barrier.
    #
    # "Already registered" is read from BOTH durable records of the round -- its claim
    # and its document_reviews row -- because the claim table is born empty. Migration
    # 113 backfills the identities that exist when it runs, and this read covers the
    # rest of the deployment boundary: a verdict an old process writes after 113 has
    # already run carries no claim, and a review token issued before the deploy can
    # submit after it.
    #
    # The round's revision is ``db_rounds.round_revision`` (read once, above, and bound into
    # the receipt): a test card's scenario anchor is reworked through the scenario API
    # without a new revision, so its scenario's change number is added (0 for any other
    # document, whose round stays its revision). The review row below records the same
    # value, which is what the loop's round view and every revision match of the review
    # rows read.
    round_run_id = review_provider.get("review_run_id")
    if round_run_id and db_rounds.is_registered(round_run_id, doc_id, round_revision):
        # Cheap pre-write answer for the ordinary duplicate. The claim INSERT inside
        # the transaction is what actually closes the race; this only keeps a known
        # duplicate from touching the receipt or the token on its way to the same
        # conclusion.
        return _review_round_duplicate(
            db_reviews.get_for_round(doc_id, round_revision, round_run_id), doc_id, _locale
        )

    # ── Step 6+7: claim receipt + token and store review atomically ──
    # One transaction covers the token claim, the review row, its readback and the
    # token_consumed event, so a submission is all of it or none of it:
    #
    #   * the token is claimed with a CAS UPDATE, so a token another request already
    #     consumed loses here (409) instead of adding a second review for one token;
    #   * an INSERT failure, a readback failure, or an event-write failure rolls the
    #     claim back with it — the token stays unconsumed and re-submittable, and no
    #     partial review row survives;
    #   * the 201 below is only reached after the commit returned.
    #
    # The claim goes first on purpose: it is the cheap statement that decides who owns
    # this submission, and every writer after it is inside the same rollback boundary.
    findings_json = json.dumps(findings, ensure_ascii=False)
    try:
        with get_store().transaction():
            if not review_receipt_service.db_receipts.claim(
                receipt_id=body["receipt"], token_id=token_rec["token_id"],
                project_id=project, group_id=token_rec.get("group_id"), doc_id=doc_id,
                revision_no=round_revision, payload_identity=receipt_identity,
                claimed_at=now_iso(),
            ):
                raise _ReviewReceiptClaimFailed()
            if not token_service.consume(
                token_id=token_rec["token_id"],
                project_id=project,
                doc_id=doc_id,
                require_claim=True,
            ):
                raise _ReviewTokenAlreadyClaimed()
            if round_run_id:
                # Atomic, and inside this transaction on purpose: the claim and the
                # review row commit together or not at all, so a rolled-back
                # registration never leaves a claim that would block the retry it is
                # entitled to. Its PRIMARY KEY is the barrier -- the loser of a race
                # between two review tokens raises here instead of inserting a second
                # verdict for the round -- and claim() also absorbs an already-durable
                # verdict that carries no claim (the deployment boundary), reading it
                # inside this same transaction.
                db_rounds.claim(
                    review_run_id=round_run_id, doc_id=doc_id,
                    revision_no=round_revision, token_id=token_rec["token_id"],
                )
            db_reviews.insert_review(
                doc_id=doc_id,
                revision_no=round_revision,
                # (T-1): the reviewer is the AI provider that ran the review (its run's issuer
                # stays the token's ``issued_to``); a review with no provider evidence keeps the issuer as before.
                reviewer_id=review_provider.get("actual_provider_id") or actor_user_id,
                verdict=verdict,
                findings_json=findings_json,
                comment=comment if (comment is None or isinstance(comment, str)) else str(comment),
                reviewed_at=now_iso(),
                **review_provider,
            )
            # The round the receipt was issued for -- and this row records -- must still be the
            # document's when the registration writes. Read last, inside this transaction, so a
            # scenario change that committed after the receipt check rolls the whole registration
            # back (receipt, token, claim and row): that verdict judged a round that is gone.
            fresh = db_docs.get_by_id(doc_id)
            converted = _converted_root_fail(fresh)      # a conversion committed since the check above
            if converted is not None:
                raise _ReviewRootConverted(converted)
            if db_rounds.round_revision(fresh) != round_revision:
                raise _ReviewRoundMoved()
    except _ReviewRootConverted as exc:
        return exc.response
    except _ReviewRoundMoved:
        return _review_receipt_failure("receipt_stale_revision", _locale)
    except _ReviewReceiptClaimFailed:
        # Re-read only after rollback to classify a concurrent winner without exposing the
        # opaque credential. No business write made by this request survives.
        reason = review_receipt_service.classify(
            body.get("receipt"), token_rec=token_rec, project_id=project,
            group_id=token_rec.get("group_id"), doc_id=doc_id, revision_no=round_revision,
            identity=receipt_identity,
        )
        return _review_receipt_failure(
            reason if reason != "ok" else "receipt_invalid", _locale
        )
    except _ReviewTokenAlreadyClaimed:
        return _fail(409, "This review token has already been consumed; no review was added.")
    except db_rounds.RoundAlreadyClaimed as exc:
        # Same rollback-then-classify shape as the receipt CAS above: on PostgreSQL the
        # failing INSERT aborts the transaction, so the statement cannot be interrogated
        # from inside it. Re-read the round only once nothing this request wrote
        # survives; a claim or a durable verdict that is really there is a winner (a
        # concurrent one, or one that predates the claim table), and anything else was a
        # genuine DB fault wearing the same exception.
        if db_rounds.is_registered(round_run_id, doc_id, round_revision):
            return _review_round_duplicate(
                db_reviews.get_for_round(doc_id, round_revision, round_run_id), doc_id, _locale
            )
        return _fail(500, f"DB registration error: {exc}")
    except Exception as exc:
        return _fail(500, f"DB registration error: {exc}")

    # ── Step 8: Screen push — notify reviewers an AI verdict arrived ──
    # Without this, a review lands silently: the human's open tab shows no "AI review arrived"
    # pill and no refresh (review submission is not a doc_review_status change, so it was
    # emitting nothing). Broadcast (audience="*") since the reviewer may be a different user.
    try:
        from flowgate.infra.events.publisher import broadcast_event_threadsafe, FlowEvent
        from flowgate.infra.events.event_types import EventType
        group_id_val = doc.get("group_id")

        def _push():
            broadcast_event_threadsafe(FlowEvent(
                event_type=EventType.AI_REVIEW_ARRIVED,
                payload={
                    "doc_id": doc_id,
                    "title": doc.get("title"),
                    "verdict": verdict,
                    "finding_count": len(findings),
                },
                audience="*",
                doc_id=doc_id,
                project=project,
                group_id=group_id_val,
            ))
            # Refresh open document tabs / group view so the pill surfaces without a
            # manual reload (rides the fg:open_docs_refresh path on the client).
            broadcast_event_threadsafe(FlowEvent(
                event_type=EventType.GROUP_VIEW_REFRESH,
                payload={"group_id": group_id_val, "reason": "review_added"},
                audience="*",
                doc_id=doc_id,
                project=project,
                group_id=group_id_val,
            ))

        # _push is now synchronous and the *_threadsafe publishers
        # schedule onto the captured main loop themselves, so the old
        # get_event_loop/ensure_future/asyncio.run dance is gone. That dance was
        # also unsound from a worker thread: it would have built a NEW loop and
        # published into queues owned by the main loop, delivering nothing —
        # exactly the failure publish_event_threadsafe was written to fix.
        _push()
    except Exception as _push_exc:
        import LogAssist.log as logger
        logger.warning(f"[inbox review] Step 9 SSE publish failed (ignored): {_push_exc}")

    # ── Step 9: Response (finding count computed server-side) ──
    return JSONResponse(content={
        "ok": True,
        "doc_id": doc_id,
        "verdict": verdict,
        "finding_count": len(findings),
        "message": f"Review for {doc_id} registered.",
    }, status_code=201)


def _note_review_outcome(raw_token: str, body: dict, response: JSONResponse) -> None:
    """Tell the review run whether the server refused its submission.

    A refused verdict leaves no review row, so the review gate cannot tell it from a
    reviewer that never submitted and stopped as ``review_no_verdict`` / "no expected
    durable progress" (F192-23: a ``receipt_missing`` refusal read as a silent reviewer).
    The refusal's code and reason go onto the live run (``ai_run_ports.note_review_submission``
    -> ``runtime.record_review_submission_rejection``) for the stop texts to name; a stored
    verdict clears it. The question a test card's review is answered with once (``case_review_confirm``) is no
    refusal and is not noted. Best effort: the answer to the caller never depends on this.
    """
    status = int(getattr(response, "status_code", 0) or 0)
    dry_run = _truthy((body or {}).get("dry_run"))
    if status < 400 and (dry_run or status != 201):
        return
    try:
        token_rec = token_service.inspect_for_replay(raw_token)
    except Exception:  # noqa: BLE001 - an unknown/revoked token has no run to tell
        return
    run_id = (token_rec or {}).get("ai_run_id")
    if not run_id:
        return
    try:
        from flowgate.shared import ai_run_ports

        if status < 400:
            ai_run_ports.note_review_submission(run_id, None)
            return
        try:
            payload = json.loads(bytes(response.body or b"").decode("utf-8"))
        except (TypeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
        if error.get("code") == ai_run_ports.CASE_REVIEW_CONFIRM:
            return                                     # a question to the reviewer, no failed submission
        message = payload.get("error_message") or error.get("message") or payload.get("detail")
        ai_run_ports.note_review_submission(run_id, {
            "http_status": status,
            "code": payload.get("code") or error.get("code"),
            "reason": payload.get("reason") or error.get("reason"),
            "message": str(message)[:300] if message else None,
            "dry_run": dry_run,
            "at": now_iso(),
        })
    except Exception:  # noqa: BLE001
        import LogAssist.log as logger
        logger.warning("[inbox review] could not note the review outcome on its run (ignored)")


def _handle_review(request: Request, raw_token: str, body: dict) -> JSONResponse:
    """``_handle_review_submission`` plus the refused-submission note on the review run."""
    response = _handle_review_submission(request, raw_token, body)
    _note_review_outcome(raw_token, body, response)
    return response
