"""Inbox handlers for failure-origin reviews, test runs and spec test results, and the edit hand-off.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import json
from typing import Optional

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.infra.db.connection import now_iso
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.account.identity.tokens import service as token_service

from flowgate.workspace.document.inbox.routes_common import _fail, _maybe_dry_run
from flowgate.workspace.document.inbox.routes_checks import _check_context_binding, _permission_denied
from flowgate.workspace.document.inbox.routes_chain import _inbox_api_base


def _handle_failure_origin_review(
    request: Request, raw_token: str, body: dict
) -> JSONResponse:
    """Persist only canonical run-level failure-origin evidence."""
    from flowgate.delivery.verify.repository import ts_runs as db_test_runs
    from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service
    from flowgate.delivery.verify.runs import service as test_run_service

    project = str(body.get("project") or "")
    doc_id = str(body.get("doc_id") or "")
    run_id = str(body.get("run_id") or "")
    classification = body.get("classification")
    findings = body.get("findings", [])
    comment = body.get("comment")
    if not project or not doc_id or not run_id:
        return _fail(422, "project, doc_id, and run_id are required")
    if classification not in failure_origin_review_service.CLASSIFICATIONS:
        return _fail(422, "classification must be one of: product_defect, test_defect, hold")
    if not isinstance(findings, list):
        return _fail(422, "findings must be a list")

    try:
        token_rec = token_service.verify(raw_token)
    except HTTPException as exc:
        return _fail(exc.status_code, exc.detail)
    binding_failure = _check_context_binding(
        action_handler="failure_origin_review", project=project, doc=doc_id,
        token_rec=token_rec, target_doc_id=doc_id,
    )
    if binding_failure is not None:
        return binding_failure
    actor_user_id = token_rec["issued_to"]
    if not has_permission(actor_user_id, project, "project.document.update"):
        return _permission_denied("Insufficient permissions for this operation")

    doc = db_docs.get_by_id(doc_id)
    run = db_test_runs.get_run(run_id)
    if doc is None or run is None:
        return _fail(422, "failure-origin target does not exist")
    if (
        doc.get("project_id") != project
        or doc.get("group_id") != token_rec.get("group_id")
        or run.get("doc_id") != doc_id
        or run.get("status") != "failed"
        or token_rec.get("failure_origin_target_run_id") != run_id
        or token_rec.get("failure_origin_before_marker") != run.get("failure_origin_reviewed_at")
    ):
        return _fail(409, "failure_origin_target_mismatch")
    if run.get("failure_origin") is not None:
        return _fail(409, "failure_origin_already_classified")

    # classifier provenance comes only from the verified token-bound run.
    # Keep the actor in failure_origin_reviewer_id and persist this independent provider
    # snapshot in the same UPDATE as the classification.
    from flowgate.ai.invoke.engine.provenance import (
        resolve_run_provenance,
        to_api_payload,
    )
    failure_origin_provenance = resolve_run_provenance(
        token_rec.get("ai_run_id"), doc_id=doc_id,
        allowed_action_scopes=("failure_origin_review",),
    )
    reviewed_at = now_iso()
    db_test_runs.store_failure_origin(
        run_id=run_id, reviewer_id=actor_user_id, classification=classification,
        findings_json=json.dumps(findings, ensure_ascii=False),
        comment=comment if comment is None or isinstance(comment, str) else str(comment),
        reviewed_at=reviewed_at,
        ai_run_id=failure_origin_provenance.get("ai_run_id"),
        actual_provider_id=failure_origin_provenance.get("actual_provider_id"),
        actual_provider_name=failure_origin_provenance.get("actual_provider_name"),
    )
    saved = db_test_runs.get_run(run_id) or {}
    if saved.get("failure_origin_reviewed_at") != reviewed_at:
        return _fail(409, "failure_origin_write_conflict")
    token_service.consume(
        token_id=token_rec["token_id"], project_id=project, doc_id=doc_id
    )
    branch = test_run_service.resume_failure_origin_branch(doc, saved)
    return JSONResponse(status_code=200, content={
        "ok": True, "action": "failure_origin_review", "run_id": run_id,
        "doc_id": doc_id, "classification": classification,
        "failure_origin_reviewed_at": reviewed_at,
        "failure_origin_provider": to_api_payload(failure_origin_provenance),
        "continuation": branch,
    })


def _handle_test_run(request: Request, raw_token: str, body: dict) -> JSONResponse:
    """Start a TS test run through a test_run-scoped worker token."""
    from flowgate.delivery.verify.runs import service as test_run_service

    project = body.get("project")
    doc_id = body.get("doc_id") or body.get("doc_ref") or body.get("target_id")
    if not project:
        return _fail(400, "Required field missing: project")
    if not doc_id:
        return _fail(400, "Required field missing: doc_id")

    try:
        token_rec = token_service.verify(raw_token)
    except HTTPException as exc:
        return _fail(exc.status_code, str(exc.detail))

    # ── Step 3: Context binding (action, project, group, doc — in that order) ──
    binding_failure = _check_context_binding(
        action_handler="test_run", project=project, doc=doc_id,
        token_rec=token_rec, target_doc_id=doc_id,
    )
    if binding_failure is not None:
        return binding_failure
    # Same semantics as the UI routes (is_admin bypass OR RBAC): a raw has_permission
    # here re-created the 0086 trap — live RBAC tables are unpopulated, so the admin
    # issuer's chain token 403'd at the very entrance it was minted for (the earlier change).
    if not test_run_service.token_can_run_tests(token_rec["issued_to"], project):
        return _permission_denied("Permission denied: project.run required")

    doc = db_docs.get_by_id(str(doc_id))
    if doc is None:
        return _fail(404, f"Document {doc_id} does not exist")

    # the worker-token test_run path is the continuous-chain hand-off itself (see the
    # continuation_target_seq branch below), so it must resolve locale with the same
    # priority as every other continuation-token consumer (test_run_routes.py's
    # repair_token branch) — token's own continuation_locale first, then the request's
    # X-Locale header, then the "ko" service default. This must happen before the
    # dry-run short-circuit so dry-run and the real test run share one effective_locale.
    effective_locale = template_provision.normalize_locale(
        token_rec.get("continuation_locale") or request.headers.get("x-locale")
    )

    dry_resp = _maybe_dry_run(
        body,
        token_rec,
        {
            "action": "test_run",
            "doc_id": doc_id,
            "checks_passed": ["auth", "context_binding", "permission", "referential_integrity"],
        },
        effective_locale,
    )
    if dry_resp is not None:
        return dry_resp

    is_chain = token_rec.get("continuation_target_seq") is not None
    chain_context = (
        {"api_base_url": _inbox_api_base(request), "locale": effective_locale}
        if is_chain else None
    )
    # The chain entrance preserves the contract boundary: contract 1 uses the legacy
    # executable runner; contract 2 accepts results or starts spec execution when none
    # are supplied. The structured TS body never enters the legacy parser.
    if test_run_service.ts_contract_version(doc) == 2:
        return _handle_spec_test_results(
            request, token_rec, body, doc, project=project, doc_id=str(doc_id),
            locale=effective_locale, chain_context=chain_context,
        )

    try:
        result = test_run_service.validate_and_create_run(
            doc_id=str(doc_id),
            runner_id=token_rec["issued_to"],
            triggered_via="token",
            locale=effective_locale,
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"error_message": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content=detail)

    token_service.consume(
        token_id=token_rec["token_id"],
        project_id=project,
        doc_id=str(doc_id),
    )
    if is_chain:
        _park_chain_on_test_gate(token_rec, str(doc_id), result.get("run_id"), chain_context)
    # Unmanned-chain hand-off (the earlier change): a continuation-carrying test_run token was
    # minted by advance_workflow's TSR-head wiring, not the manned test-run-request path.
    # The run is async, so no next token can ride on this 202 — the worker's part of the
    # chain ends at this POST. Server side takes over: all-green auto-assembles the TSR
    # and passes the gate itself (test_run_service._maybe_chain_auto_approve_tsr); on
    # failure the chain pauses for a human. Say so explicitly instead of leaving the
    # chain dangling on a bare run receipt.
    if token_rec.get("continuation_target_seq") is not None:
        result = {
            **result,
            "continuation": True,
            "continuation_async": True,
            "continuation_target_seq": token_rec.get("continuation_target_seq"),
            "message": (
                f"{result.get('message', '')} Continuous chain hand-off complete: FlowGate "
                "now executes the TS server-side. On all-green the TSR is auto-assembled "
                "and auto-approved, and the chain resumes with a fresh worker when its "
                "target lies beyond the TSR; on failure the chain pauses for a human. Do NOT "
                "write the TSR yourself — your chain step ends here."
            ).strip(),
        }
    return JSONResponse(status_code=202, content=result)


def _park_chain_on_test_gate(
    token_rec: dict, doc_id: str, run_id: Optional[str], chain_context: Optional[dict],
    *, stop_code: Optional[str] = None,
) -> None:
    """Tag the live chain hop so its finalization parks the durable row (0549 T0008).

    The hop's worker ends at this POST; the test outcome arrives later (legacy async run)
    or right now (specification results). ``test_run_pending`` makes finalize park the
    ordinary system row with the chain's target, and ``test_gate_doc_id`` lets its
    finalization hook ask the gate whether to resume. A copy-mention chain has no engine
    run to tag — nothing to resume server-side, exactly as before.
    """
    from flowgate.delivery.verify.repository import ts_runs as db_test_runs
    from flowgate.ai.invoke import service as _ai_invoke
    from flowgate.ai.invoke.engine.runtime import TEST_RUN_PENDING_STOP_CODE

    try:
        if run_id and chain_context:
            existing = db_test_runs.get_run(run_id) or {}
            if not existing.get("result_meta"):
                db_test_runs.set_run_result_meta(
                    run_id, json.dumps({"chain": chain_context}, ensure_ascii=False)
                )
        _ai_invoke.mark_chain_stop(
            token_rec.get("group_id"),
            stop_code or TEST_RUN_PENDING_STOP_CODE,
            None,
            extra={"test_gate_doc_id": doc_id},
        )
    except Exception:
        import LogAssist.log as logger
        logger.warning("[inbox] test-gate chain tagging failed (ignored)")


def _handle_spec_test_results(
    request: Request,
    token_rec: dict,
    body: dict,
    doc: dict,
    *,
    project: str,
    doc_id: str,
    locale: str,
    chain_context: Optional[dict],
) -> JSONResponse:
    """Record specification-TS results through the test_run token (0549 T0008)."""
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.ai.invoke.engine.runtime import (
        TEST_GATE_BLOCKED_STOP_CODE,
        TEST_RUN_PENDING_STOP_CODE,
    )
    if body.get("results") in (None, []) and not body.get("junit_xml"):
        from flowgate.ai.invoke import spec_execution as spec_execution_service
        try:
            result = spec_execution_service.admit(
                doc_id, case_id=body.get("case_id"), runner_id=token_rec["issued_to"],
                locale=locale, triggered_via="token", chain_context=chain_context,
            )
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {"error_message": str(exc.detail)}
            return JSONResponse(status_code=exc.status_code, content=detail)
        token_service.consume(token_id=token_rec["token_id"], project_id=project, doc_id=doc_id)
        if chain_context is not None:
            _park_chain_on_test_gate(token_rec, doc_id, result["run_id"], chain_context)
            result.update({"continuation": True, "continuation_async": True,
                           "continuation_target_seq": token_rec.get("continuation_target_seq")})
            if result.get("finished"):
                # the approval's run already passed the gate before this chain
                # token existed; with the token consumed the chain moves on now.
                outcome = test_run_service.continue_attached_chain(
                    db_docs.get_by_id(doc_id) or doc, result.get("tsr_doc_id"),
                    api_base_url=chain_context.get("api_base_url"), locale=locale,
                )
                result["continuation_action"] = outcome.get("action")
        return JSONResponse(status_code=202, content=result)

    try:
        recorded = test_run_service.record_spec_results(
            doc_id=doc_id,
            runner_id=token_rec["issued_to"],
            triggered_via="token",
            results=body.get("results"),
            junit_xml=body.get("junit_xml"),
            source_identity=body.get("source_identity"),
            replace=bool(body.get("replace")),
            locale=locale,
            chain_context=chain_context,
            submitted_overall=body.get("overall"),
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"error_message": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content=detail)

    token_service.consume(token_id=token_rec["token_id"], project_id=project, doc_id=doc_id)
    run = recorded["run"]
    outcome = test_run_service.finalize_spec_results(recorded["doc"], run, locale=locale)
    content = test_run_service.spec_result_response(run["run_id"], outcome)
    if chain_context is not None:
        action = (outcome.get("continuation") or {}).get("action")
        if outcome.get("gate_passed") and action == "ended":
            stop = "chain_completed"
        elif outcome.get("gate_passed"):
            stop = TEST_RUN_PENDING_STOP_CODE
        else:
            stop = TEST_GATE_BLOCKED_STOP_CODE
        _park_chain_on_test_gate(token_rec, doc_id, run["run_id"], None, stop_code=stop)
        content.update({
            "continuation": True,
            "continuation_target_seq": token_rec.get("continuation_target_seq"),
            "continuation_stop_code": stop,
            "message": (
                f"{content.get('message', '')} Your chain step ends here: "
                + (
                    "the chain target is reached." if stop == "chain_completed"
                    else "a fresh worker continues with the next workflow step."
                    if stop == TEST_RUN_PENDING_STOP_CODE
                    else "the test gate did not pass, so the chain stops for "
                         "failure-origin review or a human."
                )
                + " Do NOT write the TSR yourself."
            ).strip(),
        })
    return JSONResponse(status_code=201, content=content)


def _handle_edit(request: Request, raw_token: str, body: dict) -> JSONResponse:
    """T#2: ordered validation, decisions and storage belong to the registered edit service."""
    from flowgate.flow.graph.ports import card_document_ports
    return card_document_ports.card_edit("edit", request, raw_token, body)
