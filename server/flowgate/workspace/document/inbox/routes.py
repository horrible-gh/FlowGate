"""Inbound endpoint.

POST /api/v1/inbox
Auth: Authorization: Bearer {raw_token}
action: "new" | "edit"
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import pathlib
import re
import shutil
from typing import Any, Optional

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, model_validator

from flowgate.workspace.document.core import header_lint as _linter
from flowgate.workspace.document.workflow import process as process_service
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.workspace.document.repository import document_revisions as db_revisions
from flowgate.account.settings.repository import system_settings as db_settings
from flowgate.account.settings.system import runtime_values as _runtime_values
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.workspace.project.numbering.id_formatter import parse_doc_code
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.core.constants import (
    HEAD_TYPE_GUARD_EXEMPT_TYPES,
    WORK_PLAN_TYPE,
    is_server_assembled_type,
)
from flowgate.workspace.document.core.type_code import doc_code_type as canonical_doc_code_type, DOC_CODE_RE
from flowgate.delivery.report.tr2 import service as tr2_service
from flowgate.delivery.report.tr2.errors import TR2_ERRORS, error_payload
from flowgate.account.identity.rbac.decorators import _has_permission, require_permission
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.delivery.gate.merge import review as git_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.infra.storage.paths import (
    get_storage_root,
    group_path,
    document_path,
    to_storage_relative,
    resolve_storage_path,
    resolve_storage_dir,
)
from flowgate.shared.id_validators import (
    validate_doc_id,
    validate_group_id,
)

# Names of this module that live in the routes_* modules next to it: every one of them, private ones included,
# stays importable from here.
from flowgate.workspace.document.inbox.routes_common import (  # noqa: F401 - re-exported
    _build_doc_id, _content_max, _CONTENT_MAX_DEFAULT, _DRY_RUN_COPY, _dryrun_max, _DRYRUN_MAX_DEFAULT,
    _extract_bearer, _fail, _help_url, _is_valid_doc_type, _LEGACY_DOC_CODE_RE, _LEGACY_DOC_ID_RE,
    _LEGACY_GROUP_ID_RE, _LEGACY_GROUP_SEQ_RE, _maybe_dry_run, _NEW_PERM_DEFAULT, _NEW_PERM_MAP, _normalize_doc_id,
    _normalize_group_name, _permission_for_new, _resolve_group, _resolve_storage_path, _token_scratch_dir, _truthy,
    document_write_ports, InboxEditRequest, InboxNewRequest, router, validate_doc_path,
)
from flowgate.workspace.document.inbox.routes_source import (  # noqa: F401 - re-exported
    _editable_source_path, _editable_source_root, _emit_source_edit_refresh, _group_path_is_deleted, _source_etag,
    _source_group_meta, DeletedGroupFileRestore, EditableSourceUpdate, get_editable_group_blob,
    get_editable_source_content, restore_deleted_group_file, update_editable_source_content,
)
from flowgate.workspace.document.inbox.routes_git_archive import (  # noqa: F401 - re-exported
    _archive_group_git, _archive_preserve_locked, _archive_purge_locked, _archive_restore_locked,
    _emit_git_archive_refresh, _GATE_ARCHIVE_LOG, _git_archive_error, _git_archive_existing_ref, _git_archive_key,
    _git_archive_line_plan, _git_archive_line_refs, _git_archive_record_lines,
    _GIT_ARCHIVE_KEY_PREFIX, _GIT_ARCHIVE_ORIGINAL_COMPLETE, _GIT_ARCHIVE_ORIGINAL_FINALIZE,
    _GIT_ARCHIVE_ORIGINAL_GET_FINALIZE, _GIT_ARCHIVE_ORIGINAL_PRECHECK, _git_archive_record, _git_archive_ref_segment,
    _git_archive_run, _git_archive_service, _GIT_ARCHIVE_STATUSES, _project_git_archives, _purge_group_git_archive,
    _require_git_archive_group_permission, _restore_group_git_archive, _save_git_archive_record, GitArchiveBody,
    GitArchiveRestoreBody,
)
from flowgate.workspace.document.inbox.routes_git_archive_api import (  # noqa: F401 - re-exported
    _complete_approve_git_action_with_archive, _git_finalize_state_with_archive, _git_finalize_with_archive,
    _install_git_archive_finalize_extension, _precheck_approve_git_action_with_archive, archive_group_git,
    list_git_archives, purge_group_git_archive, restore_group_git_archive,
)
from flowgate.workspace.document.inbox.routes_body import (  # noqa: F401 - re-exported
    _content_fingerprint, _content_fingerprints, _doc_code_alternates, _doc_code_type, _doc_id_suffix, _dup_min_chars,
    _DUP_MIN_CHARS_DEFAULT, _extract_title_from_content, _find_body_twin, _frontmatter_guard_internal_error,
    _frontmatter_identity_mismatch, _FRONTMATTER_MALFORMED_COPY, _frontmatter_submission_guard, _group_short_code,
    _normalize_body, _normalize_submission_body, _submission_text, _write_submission_body,
)
from flowgate.workspace.document.inbox.routes_encoding import (  # noqa: F401 - re-exported
    _document_probe, _ENCODING_FIELD_LABELS, _encoding_guard, _ENCODING_GUARD_COPY, _encoding_validation_result,
    _fingerprint_mismatches, _probe_copy,
)
from flowgate.workspace.document.inbox.routes_checks import (  # noqa: F401 - re-exported
    _attach_rejection_response, _build_change_summary, _check_context_binding, _conversation_full_body_edit_fail,
    _converted_root_fail,
    _DESIGN_TEMPLATE_SUBMISSION_COPY, _design_template_submission_error, _disposed_group_fail, _permission_denied,
    _prior_tr_declared, _record_change_summary, _resolve_origin_provider_name, _SERVER_ASSEMBLED_NEW_COPY,
    _spec_ts_submission_failure, _submitted_rejection_id, _submitted_review_id, _TR_SCOPE_FALLBACK_COPY,
    _TR_SCOPE_FILE_MANIFEST_MAX, _tr_scope_meta, _TR_SCOPE_META_MAX_PATHS, _WORKFLOW_HEAD_MISMATCH_COPY,
    register_binding,
)
from flowgate.workspace.document.inbox.routes_new_checks import (  # noqa: F401 - re-exported
    check_content, check_document, check_request, check_type, db_events, db_wfseq, dry_run_report, NewSubmission,
    tool_registry, worker_step_type_hooks,
)
from flowgate.workspace.document.inbox.routes_new_finish import build_response, publish_events
from flowgate.workspace.document.inbox.routes_new_store import register, store_file
from flowgate.workspace.document.inbox.routes_handlers import (  # noqa: F401 - re-exported
    _handle_edit, _handle_failure_origin_review, _handle_spec_test_results, _handle_test_run,
    _park_chain_on_test_gate,
)
from flowgate.workspace.document.inbox.routes_review import (  # noqa: F401 - re-exported
    _handle_review, _review_provenance, _review_provenance_impl, _review_receipt_failure, _REVIEW_RECEIPT_MESSAGES,
    _review_round_duplicate, _REVIEW_ROUND_DUPLICATE_MESSAGES, _ReviewReceiptClaimFailed, _ReviewTokenAlreadyClaimed,
)
from flowgate.workspace.document.inbox.routes_chain import (  # noqa: F401 - re-exported
    _CHAIN_END_MESSAGES, _CHAIN_END_TRIAGE_MESSAGE, _chain_message, _inbox_api_base, _normalize_continuation_target,
    settle_completed_step,
)


# ── Main endpoint ────────────────────────────────────────────────────────────

@router.post("/inbox")
async def inbox(request: Request):
    """Inbound endpoint.

    Step 1: Form validation
    Step 2: Authentication (token verification)
    Step 3: Context binding validation
    Step 4: Permission check
    Step 5: Referential integrity + body validation
    Step 6: Storage processing
    Step 7: DB registration/update
    Step 8: Token consumption
    Step 9: Screen push [Phase 2 deferred — leave hook empty]
    Step 10: Return response

    Every non-dry-run outcome for a token bound to a live
    AI run is appended, in order, to that run's submission ledger (_note_run_submission),
    so finalize can tell "the last submission failed" from "a later one landed".
    """
    seen: dict = {}
    response = await _inbox_dispatch(request, seen)
    if seen.get("report_policy_unmet"):
        await anyio.to_thread.run_sync(_record_report_policy_unmet, seen, response)
    _note_run_submission(seen, response)
    return response


def _record_report_policy_unmet(seen: dict, response: Any) -> None:
    """The policy-unmet mark of a report let through at the policy cap is written only when
    its handler stored it (2xx, ``ok`` not false). A refused store (revision conflict, validation, Step 3) leaves no
    mark, so the run read never shows an attempt as passed on a submission that was not stored. Never raises."""
    try:
        status = int(getattr(response, "status_code", 0) or 0)
        if not 200 <= status < 300:
            return
        payload: Any = {}
        content = getattr(response, "body", None)
        if isinstance(content, (bytes, bytearray)) and content:
            try:
                payload = json.loads(content.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                payload = {}
        if not isinstance(payload, dict) or payload.get("ok") is False:
            return
        from flowgate.workspace.question import report_policy_check
        doc_id = payload.get("doc_id")
        report_policy_check.record_unmet(seen["report_policy_unmet"], doc_id if isinstance(doc_id, str) else None)
    except Exception:
        logging.getLogger(__name__).warning("inbox: report policy unmet mark failed", exc_info=True)


def _note_run_submission(seen: dict, response: Any) -> None:
    """Feed one inbox outcome to the run ledger (submission_ledger). Never raises.

    Only identifiers, status and the answered doc_id / revision are recorded; no body,
    no raw token. A 401 (spent / expired token) has no verified record, so the token row
    is looked up by its hash the same way verify() does.
    """
    try:
        body = seen.get("body")
        raw = seen.get("raw")
        if not isinstance(body, dict) or not raw or _truthy(body.get("dry_run")):
            return
        token_rec = seen.get("token") or None
        status = int(getattr(response, "status_code", 0) or 0)
        if not token_rec and status == 401:
            token_rec = token_service._find_token_by_raw(raw)
        if not token_rec or not str(token_rec.get("ai_run_id") or "").strip():
            return
        payload: Any = {}
        content = getattr(response, "body", None)
        if isinstance(content, (bytes, bytearray)) and content:
            try:
                payload = json.loads(content.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                payload = {}
        from flowgate.ai.invoke.engine import submission_ledger

        submission_ledger.note_inbox_response(token_rec, body, status, payload)
    except Exception:
        logging.getLogger(__name__).warning("inbox: run submission ledger update failed",
                                            exc_info=True)


async def _inbox_dispatch(request: Request, seen: dict):
    # ── Step 1: Form validation ─────────────────────────────────────────────────────
    raw = _extract_bearer(request)
    if raw is None:
        from flowgate.flow.graph.ports import card_document_ports
        status, payload = card_document_ports.card_edit("normalize", 401,
            {"error_message": "Authorization header is required"})
        return JSONResponse(status_code=status, content=payload)

    try:
        body = await request.json()
    except Exception:
        body = None
    seen.update(raw=raw, body=body)
    try:
        dispatch_token = token_service.verify(raw)
    except HTTPException as exc:
        if not isinstance(body, dict) or body.get("action") == "edit":
            from flowgate.flow.graph.ports import card_document_ports
            status, payload = card_document_ports.card_edit("normalize", exc.status_code,
                {"error_message": str(exc.detail)})
            return JSONResponse(status_code=status, content=payload)
        dispatch_token = {}
    seen["token"] = dispatch_token
    refused = await anyio.to_thread.run_sync(_report_policy_gate, dispatch_token, body, seen)
    if refused is not None:
        return refused
    if dispatch_token.get("action_scope") == "edit" or (isinstance(body, dict) and body.get("action") == "edit"):
        return await anyio.to_thread.run_sync(_in_write_session, _handle_edit, request, raw, body)
    if not isinstance(body, dict):
        return _fail(400, "Request body is not valid JSON")
    action = body.get("action", "")
    # "test_run" was dispatched below but missing from this allowlist, so the inbox
    # rejected every action:test_run POST with 400 before reaching _handle_test_run
    # (the chain entrance was dead code).
    if action not in ("new", "edit", "review", "test_run", "failure_origin_review"):
        return _fail(400, "action must be new, edit, review, test_run, or failure_origin_review")

    if action == "new":
        return await anyio.to_thread.run_sync(_in_write_session, _handle_new, request, raw, body)
    elif action == "review":
        return await anyio.to_thread.run_sync(_in_write_session, _handle_review, request, raw, body)
    elif action == "failure_origin_review":
        return await anyio.to_thread.run_sync(
            _in_write_session, _handle_failure_origin_review, request, raw, body
        )
    elif action == "test_run":
        return await anyio.to_thread.run_sync(_in_write_session, _handle_test_run, request, raw, body)
    else:
        return await anyio.to_thread.run_sync(_in_write_session, _handle_edit, request, raw, body)


def _report_policy_gate(token_rec: Optional[dict], body: Any, seen: Optional[dict] = None) -> Optional[JSONResponse]:
    """The report section's check of a card work AI's report, before
    the write session (its AI call never holds the Stop gate, the Flow guard or a transaction). None: the submission
    goes on to its handler, which judges everything as before; a 422 ``report_policy_rejected``: the work AI rewrites.
    A submission let through at the cap leaves its pending "Policy unmet" mark in ``seen``; ``inbox`` writes it only
    if the handler stored the report (``_record_report_policy_unmet``).
    A dry run, a non-report submission and every doubt go on unchecked (``report_policy_check``)."""
    if not isinstance(body, dict) or not token_rec or _truthy(body.get("dry_run")):
        return None
    action = body.get("action") or ("edit" if token_rec.get("action_scope") == "edit" else None)
    if action not in ("new", "edit"):
        return None

    def read_text() -> Optional[str]:
        content = body.get("content")
        if isinstance(content, str):
            return content
        doc_path = body.get("doc_path")
        if not isinstance(doc_path, str) or not doc_path or not token_rec.get("token_id"):
            return None
        scratch_dir = token_rec.get("scratch_dir") or _token_scratch_dir(token_rec.get("project") or "",
                                                                          token_rec["token_id"])
        if not validate_doc_path(doc_path, scratch_dir) or not os.path.isfile(doc_path):
            return None                         # the handler refuses it with its own message
        return _submission_text(doc_path, None)

    from flowgate.workspace.question import report_policy_check
    refused, unmet = report_policy_check.check(token_rec, action, body, read_text)
    if refused is not None:
        return JSONResponse(status_code=422, content=refused)
    if unmet is not None and seen is not None:
        seen["report_policy_unmet"] = unmet
    return None


def _in_write_session(handler, request: Request, raw: str, body: dict) -> JSONResponse:
    """One handler is one attempt-token write session. A Graph attempt token's Step 3
    judgement (``_check_context_binding``) keeps the Stop gate's shared hold it was made under until the handler
    returns, so numbering, storage, registration, receipt / token consumption and their commits all happen before a
    Stop's ``stopping`` commits, or are refused at Step 3 after it. Other tokens take no hold."""
    from flowgate.flow.graph.ports import graph_source_hooks
    with graph_source_hooks.write_session():
        response = handler(request, raw, body)
        if (isinstance(body, dict) and body.get("action") in ("new", "edit")
                and not _truthy(body.get("dry_run")) and 200 <= response.status_code < 300):
            from flowgate.flow.graph.ports import first_names_hooks
            try:
                token = token_service.inspect_for_replay(raw)
                # new.title belongs exclusively to the registered document; a card submission
                # only names the flow (the card and chats are named from their own content).
                naming_title = body.get("title") if body.get("action") == "edit" else body.get("flow_title")
                first_names_hooks.submitted(token, None, body.get("doc_id"), flow_title=naming_title)
            except Exception as exc:
                logging.getLogger(__name__).warning("flow naming submission exception_type=%s", type(exc).__name__)
        return response


def _continuation_self_chain(
    request: Request,
    token_rec: dict,
    project: str,
    canonical_doc_id: str,
    doc_type: str,
) -> Optional[dict]:
    """Server-driven self-chaining for continuous (unmanned) work.

    After an inbox `new` submission consumes a *continuation* token, decide what the
    worker does next without a human re-issuing a token:

      • Ordinary token (no continuation_target_seq) → return None: nothing changes.
      • Review mode → PAUSE. Review mode is the pre-flight
        Q-registration phase, not "go": it never auto-approves or advances. The worker
        registers clarifying Qs (or a "no blockers, confirm to proceed" Q) and the run waits
        for the human go (review mode off → non-review auto-run).
      • Non-review (go) → auto-approve the just-submitted document (the user accepts
        this gate relaxation in the UI warning dialog) so the head advances, then, if the target is reached, stop with the last step already approved
        (the last step must also be approved before final approval);
        otherwise advance_workflow
        mints the next token + continuous mention. Auto-approve uses the issuer's REAL
        document.approve permission (approval is never bypassed); if they genuinely
        lack it, pause honestly instead of forcing it.

    Returns an envelope merged into the inbox 201 response, or None for ordinary tokens.
    Any failure degrades to a paused envelope (the submitted document is already saved;
    only the *continuation* stops), never a 500.
    """
    target_seq = token_rec.get("continuation_target_seq")
    if target_seq is None:
        return None  # ordinary token — not a continuation chain

    review_mode = bool(token_rec.get("continuation_review_mode"))
    instruction_mode = token_rec.get("continuation_instruction_mode")
    # db/tokens.py decodes this back to a list on every read, so the
    # consumed token record already carries a plain list (possibly empty) here.
    auto_approve_item_seqs = token_rec.get("continuation_auto_approve_item_seqs") or []
    spine_doc_ref = token_rec.get("doc_ref")
    actor_user_id = token_rec["issued_to"]
    chain_group = token_rec.get("group_id")

    envelope: dict = {
        "continuation": True,
        "continuation_review_mode": review_mode,
        "continuation_target_seq": target_seq,
        "continuation_instruction_mode": instruction_mode or "auto_approved",
        "continuation_auto_approve_item_seqs": auto_approve_item_seqs,
    }

    def _stop(stop_code: str, *, detail: Optional[str] = None,
              item_seq: Optional[int] = None) -> dict:
        """Every branch below that does not hand out a token ends through here."""
        from flowgate.ai.invoke import service as _ai_invoke
        return _ai_invoke.stamp_chain_stop(
            envelope,
            stop_code,
            project_id=project,
            group_id=chain_group,
            actor_user_id=actor_user_id,
            anchor_doc_id=canonical_doc_id,
            token_id=token_rec.get("token_id"),
            item_seq=item_seq,
            detail=detail,
        )

    # Review mode is the PRE-FLIGHT Q-registration phase, not "go". It must
    # NOT auto-approve or advance:
    # the worker registers clarifying Qs (or a "no blockers, confirm to proceed" Q) and the run
    # waits for the human to give the explicit go (turn review mode off → non-review auto-run).
    # The review-phase mention already tells the worker not to create documents, so reaching
    # this self-chain in review mode is unexpected; pause honestly rather than producing work.
    if review_mode:
        envelope["continuation_paused"] = True
        envelope["continuation_reason"] = (
            "review mode (pre-flight Q phase): register clarifying questions; the run advances "
            "only after the human gives the go."
        )
        return _stop("review_hold")

    from flowgate.flow.workflow.repository import workflow_sequences as _wfseq
    completed_item = _wfseq.get_item_by_result_doc_id(canonical_doc_id)
    completed_seq = completed_item.get("item_seq") if completed_item else None

    # task 1/4: a consumed token always stores a concrete resolved number —
    # never a "this was run-to-end" fact — so that fact is asked from the still-live engine
    # run for this hop instead (a copy-mention chain has no such run and keeps the token's
    # own frozen target unchanged, exactly as before). Task 2's lazy re-check: re-resolve
    # against the CURRENT sequence right here, at this hop's own decision point, so a WP or
    # human/worker expansion that landed after this token was minted is picked up now
    # rather than staying frozen at whatever number an earlier hop saw.
    from flowgate.ai.invoke import service as _ai_invoke

    to_end = bool(chain_group) and _ai_invoke.is_active_run_to_end(chain_group)
    if to_end:
        try:
            target_seq = _ai_invoke.resolve_continuation_target(
                spine_doc_ref, target_seq, to_end=True,
            )
        except HTTPException as exc:
            envelope["continuation_paused"] = True
            envelope["continuation_reason"] = (
                f"continuation target rebase failed: {exc.detail}"
            )
            return _stop("advance_blocked", detail=str(exc.detail))

    target_seq = _normalize_continuation_target(
        target_seq,
        instruction_mode,
        completed_item,
        _wfseq,
    )
    envelope["continuation_target_seq"] = target_seq

    # : a submission that did NOT fill the current head
    # slot (e.g. a doc_type differing from the head) proves no progress toward the
    # target — the old flow skipped the target-reached check below entirely and
    # advanced anyway, minting another token every hop past the target (the actual
    # "endless run"). Pause honestly instead: the stray document stays saved (and
    # unapproved — this runs before the auto-approve) for the human to triage.
    if completed_seq is None:
        envelope["continuation_paused"] = True
        envelope["continuation_reason"] = (
            f"submitted document ({doc_type}) did not fill the current workflow head "
            "slot; progress toward the target cannot be verified, so the chain pauses "
            "instead of advancing."
        )
        return _stop("head_slot_mismatch")

    # (Q153 opt-1): HOW the chain continues depends on who drives it.
    #  • Engine-driven unmanned run (a live start_run worker exists for this group): do NOT
    #    hand the next token to the running worker — that single provider process would write
    #    every remaining hop, pinning the whole chain to hop-1's provider (the exact rejection:
    #    3 documents, all "Anthropic Claude Sonnet 5"). Instead queue the next hop and withhold
    #    next_token so this hop's worker stops; the engine re-spawns a fresh worker for the next
    #    hop once this one settles, and that start_run re-resolves the hop's OWN provider.
    #  • Copy-mention semi-manned run (no engine worker to re-spawn): keep minting next_token so
    #    the human's external AI self-continues exactly as before.
    def _hand_off_to_engine(*, review_pending: bool) -> dict:
        """Queue the next hop, tell the browser, and end this worker's step.

        Both engine boundaries end here — the ordinary "this step is done, run the next one"
        handoff and the 0414 review gate's "this step is done but has to be reviewed first".
        They differ only in WHAT the engine does next, which is the gate's decision and not
        the inbox's, so no new stop_code is minted for either: this is a normal hop handoff
        and the miniplayer's existing grace window applies unchanged.
        """
        # Snapshot the current hop before queueing the next one. The worker will emit its
        # ordinary ai_invoke_finished event before the replacement worker can start, so the
        # browser needs this explicit handoff marker to keep the chain-level monitor live
        # across that intentional run-id boundary.
        _handoff_status = _ai_invoke.get_active_status(chain_group)
        _ai_invoke.request_auto_resume(chain_group, {
            "doc_ref": spine_doc_ref,
            "target_seq": target_seq,
            # finding: the ORIGINAL gap. Without this key, _spawn_auto_resume's
            # `to_end = bool(pending.get("to_end") or pending.get("target_seq") is None)`
            # is always False on this — the ordinary, most common — hop-to-hop path, since
            # target_seq above is always a concrete number by this point. Carrying the flag
            # this hop already resolved (via is_active_run_to_end, just above) is what lets
            # the re-spawned next hop re-resolve against the latest sequence instead of
            # freezing on today's number.
            "to_end": to_end,
            "review_mode": review_mode,
            "instruction_mode": instruction_mode,
            # carry the selection forward the same way instruction_mode
            # already does, so a re-spawned hop (_spawn_auto_resume) re-applies it.
            "auto_approve_item_seqs": auto_approve_item_seqs,
            "locale": (
                token_rec.get("continuation_locale")
                or request.headers.get("x-locale")
                or "ko"
            ),
            "issued_to": actor_user_id,
            "api_base_url": _inbox_api_base(request),
        })
        # No next_token: the worker stops after this hop; the engine re-spawns the next hop's
        # worker (re-resolving its provider) once this one settles.
        envelope["continuation_pending"] = True
        envelope["continuation_respawn"] = True
        # the next hop is BY DEFINITION the slot after the one just filled, so
        # this is stated rather than re-queried — the worker reads where the chain went from
        # the response alone instead of inferring it from the mention. Under the review gate
        # that is not true yet: the next hop reviews the slot just filled, and the chain only
        # moves on once it passes, so no next slot is announced.
        envelope["continuation_completed_item_seq"] = completed_seq
        if review_pending:
            envelope["continuation_review_pending"] = True
        else:
            envelope["continuation_next_item_seq"] = completed_seq + 1
        # Reuse the existing lifecycle channel so deployed clients that do not know the
        # marker simply refresh the same running run, while MainPanel can distinguish this
        # from a real start through continuation_pending. Best-effort: the queue above is the
        # source of truth and an SSE delivery failure must never stop unattended work.
        try:
            from flowgate.infra.events.publisher import (
                FlowEvent,
                broadcast_event_threadsafe,
            )
            from flowgate.infra.events.event_types import EventType

            _handoff_run_id = _handoff_status.get("run_id")
            if _handoff_run_id:
                broadcast_event_threadsafe(FlowEvent(
                    event_type=EventType.AI_INVOKE_STARTED,
                    payload={
                        "run_id": _handoff_run_id,
                        "group_id": chain_group,
                        "doc_ref": _handoff_status.get("doc_ref") or spine_doc_ref,
                        "mode": "continuous",
                        "status": "running",
                        "docs_target": _handoff_status.get("docs_target"),
                        "docs_reached_so_far": _handoff_status.get("docs_reached_so_far"),
                        "chain_id": _handoff_status.get("chain_id"),
                        "chain_docs_target": _handoff_status.get("chain_docs_target"),
                        "chain_docs_reached": _handoff_status.get("chain_docs_reached"),
                        "provider": _handoff_status.get("provider"),
                        "attempt_no": _handoff_status.get("attempt_no"),
                        "started_at": _handoff_status.get("started_at"),
                        "elapsed_ms": _handoff_status.get("elapsed_ms"),
                        "continuation_pending": True,
                        "continuation_completed_doc_id": canonical_doc_id,
                        "continuation_completed_item_seq": completed_seq,
                        "continuation_target_seq": target_seq,
                        "continuation_review_pending": review_pending,
                    },
                    audience="*",
                    project=project,
                    group_id=chain_group,
                    doc_id=spine_doc_ref,
                ))
        except Exception as _handoff_exc:  # noqa: BLE001 — presentation signal only
            import LogAssist.log as logger
            logger.warning(
                f"[inbox] continuation handoff signal failed (ignored): {_handoff_exc}"
            )
        return _stop("hop_handoff", item_seq=completed_seq)

    # The review gate goes here — after review mode and the head-slot check,
    # immediately before the auto-approve. All four conditions must hold:
    #   1. review mode is off. It already returned review_hold above, and it WINS: review
    #      mode means "not go yet", and there is nothing to gate while the chain is not
    #      allowed to advance at all. The two maps still reach the paused row,
    #      so turning review mode off and resuming starts reviewing.
    #   2. the filled slot is known (head_slot_mismatch already returned above).
    #   3. an engine run drives this group — somebody has to launch the review hop. A
    #      copy-mention semi-manned chain has nobody, so it keeps today's behaviour instead
    #      of silently deciding to review and then never reviewing.
    #   4. this slot's review count is not 0 -- or the hop submitting it still has
    #      a question of its own open: a document resting on an unanswered assumption is not
    #      approved on submission. The engine holds the chain on that question and, after
    #      the answer, its gate approves the document or holds it for a human.
    # When it holds, the document is NOT auto-approved: it stays pending_review and the
    # engine's gate takes it from here. Invariant R1 lives on this branch.
    _review_counts, _reviewer_overrides = _ai_invoke.active_review_selection(chain_group)
    if (
        _ai_invoke.has_active_run(chain_group)
        and (
            _ai_invoke.resolve_review_count(
                _review_counts, completed_seq, spine_doc_ref
            ) != 0
            or _ai_invoke.hop_left_own_question_open(chain_group, token_rec.get("ai_run_id"))
        )
    ):
        return _hand_off_to_engine(review_pending=True)

    # Auto-approve the just-submitted document so the head can advance, then the
    # target-reached check, then the boundary pause — one extracted helper now,
    # so a step that got here through a `pass` verdict and a step that was never reviewed at
    # all are settled by exactly the same code.
    settled = settle_completed_step(
        project=project,
        group_id=chain_group,
        doc_id=canonical_doc_id,
        doc_type=doc_type,
        actor_user_id=actor_user_id,
        completed_seq=completed_seq,
        target_seq=target_seq,
        to_end=to_end,
        user_paused_probe=lambda: bool(
            chain_group and _ai_invoke.mark_user_paused(chain_group, token_rec.get("ai_run_id"))
        ),
        # task 4: the chain's own language, for the approval-failure sentence
        # this worker reads back in continuation_reason.
        locale=token_rec.get("continuation_locale"),
    )
    # a TR approved on the unmanned path reports its commit to the worker
    # too, on every outcome that got as far as approving.
    if settled.get("tr_commit") is not None:
        envelope["tr_commit"] = settled["tr_commit"]
    if settled["outcome"] == "stopped":
        envelope["continuation_paused"] = True
        envelope["continuation_reason"] = settled["reason"]
        return _stop(settled["stop_code"], detail=settled.get("detail"))
    if settled["outcome"] == "completed":
        envelope["continuation_remaining"] = 0
        envelope["continuation_done"] = True
        return _stop(settled["stop_code"], item_seq=completed_seq)
    if settled["outcome"] == "paused":
        envelope["continuation_paused"] = True
        envelope["continuation_reason"] = settled["reason"]
        return _stop(settled["stop_code"], item_seq=completed_seq)

    if _ai_invoke.has_active_run(chain_group):
        return _hand_off_to_engine(review_pending=False)

    # Advance: mint the next step's token + continuous mention (carry the review flag so the
    # next step keeps its review latitude — the requirement [AI Review Mode] stays on for the whole run).
    from flowgate.flow.workflow.decision import service as workflow_decision_service
    api_base_url = _inbox_api_base(request)
    # Prefer the locale persisted on the continuation token: the unmanned
    # AI worker's inbox POST carries no x-locale header, so relying on the header alone always
    # folded to 'ko' and discarded the dialog-chosen locale on every hop. Legacy tokens
    # (NULL continuation_locale) fall back to the header / 'ko' — prior behavior preserved.
    locale = token_rec.get("continuation_locale") or request.headers.get("x-locale") or "ko"
    try:
        adv = workflow_decision_service.advance_workflow(
            doc_id=spine_doc_ref,
            issued_to=actor_user_id,
            api_base_url=api_base_url,
            locale=locale,
            continuous=True,
            continuation_target_seq=target_seq,
            continuation_review_mode=review_mode,
            continuation_instruction_mode=instruction_mode,
            continuation_auto_approve_item_seqs=auto_approve_item_seqs,
        )
    except (LookupError, ValueError) as exc:
        envelope["continuation_paused"] = True
        envelope["continuation_reason"] = f"advance blocked: {exc}"
        return _stop("advance_blocked", detail=str(exc), item_seq=completed_seq)

    envelope.update({
        "next_token": adv["token"],
        "next_token_id": adv["token_id"],
        "next_mention": adv["mention"],
        "next_expires_at": adv.get("expires_at"),
        "continuation_remaining": adv.get("continuation_remaining"),
    })
    return envelope


def _handle_new(request: Request, raw_token: str, body: dict) -> JSONResponse:
    """Processing flow for action: new."""
    new = NewSubmission()
    refusal = check_request(new, raw_token, body)
    if refusal is not None:
        return refusal
    refusal = check_document(new, request)
    if refusal is not None:
        return refusal
    refusal = check_content(new, request, body)
    if refusal is not None:
        return refusal
    refusal = check_type(new)
    if refusal is not None:
        return refusal

    # ── Step 5.9: block real registration of corrupted text + body-fingerprint match ──
    # Before the side effect (document-number reservation), and before the dry-run
    # branch, so a rejection leaves no trace.
    _encoding_fields: dict[str, Optional[str]] = {"body": new.probed_submission_text}
    if new.title_override:
        _encoding_fields["title"] = new.title_override
    elif new.body_for_guards:
        _title_line = _extract_title_from_content(new.body_for_guards)
        if _title_line:
            _encoding_fields["title_line"] = _title_line
    for _qi, _q in enumerate(body.get("questions") or []):
        if isinstance(_q, dict):
            if _q.get("title"):
                _encoding_fields[f"questions[{_qi}].title"] = _q.get("title")
            if _q.get("body"):
                _encoding_fields[f"questions[{_qi}].body"] = _q.get("body")
    _encoding_fail = _encoding_guard(
        fields=_encoding_fields,
        fingerprint_field="body",
        body_sha256=body.get("body_sha256"),
        body_chars=body.get("body_chars"),
        force_encoding_reason=body.get("force_encoding_reason"),
        locale=new.locale,
        probe_status=new.probe_status,
        probe_received=new.probe_received,
        fingerprint_texts=[new.raw_submission_text or "", new.probed_submission_text or ""],
    )
    if _encoding_fail is not None:
        return _encoding_fail

    # ── Dry-run short-circuit ──
    # All validation has passed; bail out before the first side effect (reserve_document).
    dry_resp = _maybe_dry_run(body, new.token_rec, dry_run_report(new), new.locale)
    if dry_resp is not None:
        return dry_resp

    failure = store_file(new, body)
    if failure is not None:
        return failure
    failure = register(new, body)
    if failure is not None:
        return failure

    # a Graph-owned Flow hands the document to the result binder.
    from flowgate.flow.graph.http import v01_contact as _graph_contact
    _graph_contact.after_inbox_registered(new.group["group_id"], new.canonical_doc_id, new.doc_type,
                                          new.token_rec.get("token_id"))

    # ── Step 8: Token consumption ────────────────────────────────────────────────────
    token_service.consume(
        token_id=new.token_rec["token_id"],
        project_id=new.project,
        doc_id=new.canonical_doc_id,
    )

    # T-B4d: the AI's card title candidate, read apart from the document, after the commit and
    # the consume. It never changes this response, the document, the token or a review (never raises).
    from flowgate.flow.card.identity import node_title_hooks
    node_title_hooks.after_registration(new.group["group_id"], new.canonical_doc_id, new.token_rec.get("token_id"),
                                        body.get("node_title"), "new")

    publish_events(new)
    resp_content = build_response(new)
    # Continuous work self-chain (the review option B): for a continuation token,
    # embed next_token/next_mention/continuation_remaining so the worker proceeds to the
    # next step without a human re-issuing a token. No-op for ordinary tokens. Never
    # fails the (already-saved) submission — degrades to a paused envelope on any error.
    try:
        chain = _continuation_self_chain(
            request, new.token_rec, new.project, new.canonical_doc_id, new.doc_type
        )
        if chain:
            resp_content.update(chain)
            _chain_msg = _chain_message(chain, new.canonical_doc_id)
            if _chain_msg:
                resp_content["message"] = _chain_msg
    except Exception as _chain_exc:  # noqa: BLE001
        import LogAssist.log as logger
        logger.warning(f"[inbox new] continuation self-chain failed (ignored): {_chain_exc}")

    if new.created_doc.get("question_precheck") is not None:
        resp_content["question_precheck"] = new.created_doc["question_precheck"]
    return JSONResponse(content=resp_content, status_code=201)
