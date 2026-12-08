"""Inbound endpoint (D020 §3).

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
from flowgate.flow.workflow.repository import workflow_events as db_events
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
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
from flowgate.ai.source.snapshot import access as snapshot_access_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source.tools import registry as tool_registry
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.ai.invoke import worker_step_type_hooks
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
    document_write_ports, InboxEditRequest, InboxNewRequest, router, validate_doc_path, work_plan_service,
)
from flowgate.workspace.document.inbox.routes_source import (  # noqa: F401 - re-exported
    _editable_source_path, _editable_source_root, _emit_source_edit_refresh, _group_path_is_deleted, _source_etag,
    _source_group_meta, DeletedGroupFileRestore, EditableSourceUpdate, get_editable_group_blob,
    get_editable_source_content, restore_deleted_group_file, update_editable_source_content,
)
from flowgate.workspace.document.inbox.routes_git_archive import (  # noqa: F401 - re-exported
    _archive_group_git, _archive_preserve_locked, _archive_purge_locked, _archive_restore_locked,
    _emit_git_archive_refresh, _GATE_ARCHIVE_LOG, _git_archive_error, _git_archive_existing_ref, _git_archive_key,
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
    _DESIGN_TEMPLATE_SUBMISSION_COPY, _design_template_submission_error, _disposed_group_fail, _permission_denied,
    _prior_tr_declared, _record_change_summary, _resolve_origin_provider_name, _SERVER_ASSEMBLED_NEW_COPY,
    _submitted_rejection_id, _submitted_review_id, _TR_SCOPE_FALLBACK_COPY, _TR_SCOPE_FILE_MANIFEST_MAX,
    _tr_scope_meta, _TR_SCOPE_META_MAX_PATHS, _WORKFLOW_HEAD_MISMATCH_COPY, register_binding,
)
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
    """Inbound endpoint (D020 §3).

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

    flowgate.v02.0137 TR0005 rev1: every non-dry-run outcome for a token bound to a live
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
    """F57-5 (done criterion 5): the "방침 미충족" mark of a report let through at the policy cap is written only when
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
    """F57-5 (0057 0001-R 3.3, done criteria 5 and 6): the report section's check of a card work AI's report, before
    the write session (its AI call never holds the Stop gate, the Flow guard or a transaction). None: the submission
    goes on to its handler, which judges everything as before; a 422 ``report_policy_rejected``: the work AI rewrites.
    A submission let through at the cap leaves its pending "방침 미충족" mark in ``seen``; ``inbox`` writes it only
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
    """flowgate.v02.0061 T#7: one handler is one attempt-token write session. A Graph attempt token's Step 3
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
    """Server-driven self-chaining for continuous (unmanned) work (group 0051 / NR0003 option B).

    After an inbox `new` submission consumes a *continuation* token, decide what the
    worker does next without a human re-issuing a token:

      • Ordinary token (no continuation_target_seq) → return None: nothing changes.
      • Review mode (group 0086 TR0004 rework rev4) → PAUSE. Review mode is the pre-flight
        Q-registration phase, not "go": it never auto-approves or advances. The worker
        registers clarifying Qs (or a "no blockers, confirm to proceed" Q) and the run waits
        for the human go (review mode off → non-review auto-run).
      • Non-review (go) → auto-approve the just-submitted document (NR0003 §6-①: the
        deliberate gate relaxation the FE warning dialog made the user accept) so the head
        advances, then, if the target is reached, stop with the last step already approved
        (point 2: up until final approval, the last step must also end up approved);
        otherwise advance_workflow
        mints the next token + continuous mention. Auto-approve uses the issuer's REAL
        document.approve permission (P0005 §4 — approve is never bypassed); if they genuinely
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
        """Every branch below that does not hand out a token ends through here (§2.12)."""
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

    # Review mode is the PRE-FLIGHT Q-registration phase, not "go" (the earlier implementation rework
    # rev4: review mode = not go yet, it is pre-flight question-registration time). It must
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

    # 0414 L0008 §2.8: the [검수] gate goes HERE — after review mode and the head-slot check,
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


def _spec_ts_submission_failure(raw: Optional[str], existing: Optional[str] = None, *,
                                card_scenario: bool = False) -> Optional[JSONResponse]:
    """400 for a TS body with no case a run can take, else None.

    A specification TS (test_contract_version: 2) must validate (0549 T0008). A TS without the marker (legacy
    executable) must hold one or more ``## Test Cases`` blocks that parse: a description with no case block used to
    pass here as "legacy" and leave a scenario of zero cases (F134). The refusal names each problem (case and field)
    and the TS authoring help, so the writer can fix it and send it again.

    ``existing``: the body an edit replaces (None: a new document, or not read). F134: the TS help keeps the legacy
    grammar "only when revising an existing legacy executable TS"; a description or an empty body has no marker either,
    so a writer took it for a legacy TS and wrote legacy cases a card's approval and test run never take. A legacy
    body now replaces only a legacy body that holds cases; anything else is written as a specification.

    ``card_scenario``: the document is a TEST card's scenario line. F134: the card's approval and its test run take a
    specification only, so a legacy body is refused there whatever it replaces -- a legacy scenario with cases was
    saved again as legacy, passed its review and was then refused by the approval on every run."""
    from flowgate.delivery.verify.runs import spec as test_spec_service

    text = raw or ""
    legacy_text = test_spec_service.detect_contract_version(text) == test_spec_service.CONTRACT_LEGACY
    if legacy_text and (card_scenario or (existing is not None and not (
            test_spec_service.detect_contract_version(existing) == test_spec_service.CONTRACT_LEGACY
            and test_spec_service.has_cases(existing)))):
        return _fail(
            400,
            ("A test card's scenario is saved as a specification only" if card_scenario else
             "TS is not a legacy executable TS") + ", so it cannot be written in the legacy grammar: write it as a "
            f"specification ({test_spec_service.CONTRACT_KEY}: {test_spec_service.CONTRACT_SPEC} in the frontmatter, "
            f"a '## {test_spec_service.SPEC_SECTION_NAMES[0]}' section and one or more '### TC-001: <title>' cases).",
            help_url="/flowgate/api/v1/help/items/authoring_guide/TS",
            error={
                "code": "invalid_spec",
                "details": {"reason": "invalid_spec", "errors": [
                    {"code": "legacy_not_revisable",
                     "message": ("A test card's scenario is a specification (test_contract_version: 2), never a "
                                 "legacy executable TS." if card_scenario else
                                 "Only a legacy executable TS with test cases is revised in the legacy grammar.")}]},
            },
        )
    errors = test_spec_service.case_errors(text)
    if not errors:
        return None
    legacy = test_spec_service.detect_contract_version(text) == test_spec_service.CONTRACT_LEGACY
    head = ("TS has no test case" if legacy
            else "Specification TS (test_contract_version: 2) is invalid")
    return _fail(
        400,
        head + ": " + "; ".join(err["message"] for err in errors[:10]),
        help_url="/flowgate/api/v1/help/items/authoring_guide/TS",
        error={
            "code": "invalid_spec",
            "details": {"reason": "invalid_spec", "errors": errors[:50]},
        },
    )


def _handle_new(request: Request, raw_token: str, body: dict) -> JSONResponse:
    """Processing flow for action: new (D020 §3-3-2)."""

    # ── Step 1: Field validation ────────────────────────────────────────────────────
    project = body.get("project")
    module = body.get("module")
    group_raw = body.get("group_name") or body.get("group")
    prev_doc_raw = body.get("prev_doc_id") or body.get("target_id")
    doc_type = body.get("doc_type")

    required_pairs = {
        "project": project,
        "module": module,
        "group_name": group_raw,
        "prev_doc_id": prev_doc_raw,
        "doc_type": doc_type,
    }
    for field, value in required_pairs.items():
        if not value:
            return _fail(400, f"Required field missing: {field}")

    has_path = body.get("doc_path") is not None
    has_content = body.get("content") is not None
    if has_path == has_content:
        return _fail(400, "Exactly one of doc_path or content must be provided")

    project = str(project)
    module = str(module)
    doc_type = str(doc_type)
    try:
        group_name = _normalize_group_name(project, module, str(group_raw))
        prev_doc_id = _normalize_doc_id(group_name, str(prev_doc_raw))
    except ValueError as exc:
        return _fail(422, str(exc))
    doc_path: Optional[str] = body.get("doc_path")
    content: Optional[str] = body.get("content")
    related_doc_ids = body.get("related_doc_ids")
    title_override: Optional[str] = body.get("title")
    # Only TR uses this draft. Keep the raw text for validation before
    # normalization can hide line breaks or non-ASCII whitespace.
    commit_message_raw = ""
    commit_message_draft: Optional[str] = None
    if doc_type.upper() == "TR":
        commit_message_raw = str(body.get("commit_message") or "")
        commit_message_draft = re.sub(r"\s+", " ", commit_message_raw).strip() or None

    # NOTE: the Q document path is retired. Q is an inactive doc type
    # (migration 040) so _is_valid_doc_type blocks new Q docs at Step 5; AI queries are now
    # registered as document-bound data (POST /q/{doc_id}/questions), not Q documents.

    # ── Step 2: Authentication ─────────────────────────────────────────────────────────
    try:
        token_rec = token_service.verify(raw_token)
    except HTTPException as exc:
        return _fail(exc.status_code, exc.detail)

    # ── Step 3: Context binding (action, project, group, doc — in that order) ──
    # `group` is the already-normalized group_name, and the predecessor must belong to it:
    # a prev_doc_id from another group is a group fault, not a numbering surprise later.
    binding_failure = _check_context_binding(
        action_handler="new", project=project, doc=prev_doc_id,
        token_rec=token_rec, group=group_name, prev_doc_id=prev_doc_id,
    )
    if binding_failure is not None:
        return binding_failure

    # old mapped new tokens must be reissued, never silently converted to edits.
    from flowgate.flow.graph.engine.run import result_slot_binding
    from flowgate.flow.card.document_edit.errors import GraphApiError
    from flowgate.flow.card.document_edit.agent import errors as agent_errors
    try:
        result_slot_binding.reject_legacy_new(token_rec)
    except GraphApiError as exc:
        return agent_errors.response(exc)

    actor_user_id: str = token_rec["issued_to"]

    # ── Step 4: Permission check ────────────────────────────────────────────────────
    required_perm = _permission_for_new(doc_type)
    if not has_permission(actor_user_id, project, required_perm):
        return _permission_denied("Insufficient permissions for this operation")

    # ── Step 5: Referential integrity + body validation ──────────────────────────────────────
    if not _is_valid_doc_type(doc_type, project):
        return _fail(400, f"Invalid doc_type: {doc_type}")

    if db_docs.get_by_id(prev_doc_id) is None:
        return _fail(422, f"Referenced document {prev_doc_id} does not exist")

    group = _resolve_group(project, group_name)
    if group is None:
        return _fail(422, f"Group not found: {group_name}")

    # Disposed-group guard: no new documents in a discarded group.
    disposed = _disposed_group_fail(group["group_id"], "Creation")
    if disposed is not None:
        return disposed

    # v02gui.0012: from here on the module is the group row's module, not the
    # request's value — numbering, the storage path and documents.module must never split one
    # Flow across two module keys (a stale module from before a Group rename included).
    from flowgate.workspace.project.repository import module_identifiers
    module = module_identifiers.canonical_group_module(project, group, module) or module

    if doc_path is not None:
        scratch_dir = token_rec.get("scratch_dir") or _token_scratch_dir(
            token_rec["project"], token_rec["token_id"]
        )
        if not validate_doc_path(doc_path, scratch_dir):
            return _fail(422, f"doc_path is not accessible: {doc_path}")
        if not os.path.isfile(doc_path):
            return _fail(422, f"doc_path file does not exist: {doc_path}")

    # ── Step 5.5: Header normalization + frontmatter identity guards ─────────────
    # task 2.1/2.2: normalize the raw submission exactly once, right after
    # it is read, and use ONLY this normalized string from here through storage —
    # the identity/dup-body/TR-scope/title-extraction checks below, and the save
    # itself, must never diverge from what change_summary later reports.
    body_for_guards: Optional[str] = None
    normalizations: list[dict] = []
    _raw_submission_text: Optional[str] = None
    try:
        _raw_submission_text = _submission_text(doc_path, content)
    except OSError as exc:
        return _fail(422, f"doc_path file could not be read: {exc}")
    # the body file may end with this token's encoding probe. It
    # is split off here, once, so every guard below and the stored document see the
    # body without it; _raw_submission_text (the file as sent) stays the fingerprint
    # basis, and a broken probe is refused at Step 5.9.
    _probed_submission_text, _probe_status, _probe_received = _document_probe(
        token_rec, _raw_submission_text
    )
    if _probed_submission_text is not None:
        body_for_guards, normalizations = _normalize_submission_body(
            _probed_submission_text, where="new"
        )
    # stage 3: TR runs no longer reach Source Bundle (live source + Self-check),
    # so a TR body is never stamped with Bundle provenance; legacy Snapshot provenance stays.
    snapshot_provenance: list[dict] = []
    if doc_type.upper() == "TR" and body_for_guards is not None:
        body_for_guards, snapshot_provenance = snapshot_access_service.inject_tr_provenance(
            body_for_guards, str(token_rec.get("ai_run_id") or "")
        )
    _new_locale_for_guard = template_provision.normalize_locale(
        token_rec.get("continuation_locale") or request.headers.get("x-locale") or "ko"
    )
    try:
        frontmatter_fail = _frontmatter_submission_guard(
            body_for_guards,
            expected_project=project,
            expected_module=module,
            expected_group_id=group["group_id"],
            expected_doc_type=doc_type,
            expected_target_id=prev_doc_id,
            locale=_new_locale_for_guard,
        )
    except Exception as exc:  # noqa: BLE001 — reported, then rejected; never ignored
        return _frontmatter_guard_internal_error("new", exc)
    if frontmatter_fail is not None:
        return frontmatter_fail

    # Design documents must follow the active template now served by the help item.
    # This is a Step 5 validation, so dry-run and real submission make the same
    # decision before numbering, storage, token consumption, or any other side effect.
    design_error = _design_template_submission_error(
        project=project,
        doc_type=doc_type.upper(),
        locale=token_rec.get("continuation_locale") or request.headers.get("x-locale") or "ko",
        content=body_for_guards or "",
    )
    if design_error is not None:
        return design_error

    # ── Step 5.6: work-plan (WP) body interpretation ───────
    # When doc_type is WP, the body is not prose but the canonical JSON. It calls the
    # SAME validator as the human path (PUT /documents/{doc_id}/work-plan) — if the two
    # paths each had their own check, the rules would immediately diverge.
    # Since inbox only changes the format and reuses the same path as-is (the plan
    # decision 8), token verification, number issuance, and workflow linking all ride
    # the flow below unchanged.
    #
    # Placement matters. It sits *before* the dry-run branch, so the preview and the
    # real registration receive the same verdict, and a rejection happens before
    # numbering/storage, so neither the document number nor the token is consumed
    #. The title and the linked target take the inbox metadata as
    # canonical (decision 9); writing title or parent_doc_id into the body trips the
    # validator's unknown-field rule and gets rejected — silently ignoring it would let
    # the AI believe the title it wrote was applied.
    wp_plan: Optional[dict] = None
    if doc_type.upper() == WORK_PLAN_TYPE:
        wp_locale = work_plan_service.normalize_locale(
            token_rec.get("continuation_locale") or request.headers.get("x-locale")
        )
        wp_raw = body_for_guards
        if wp_raw is None:
            wp_raw = _submission_text(doc_path, content) or ""
        wp_parsed: object = None
        try:
            wp_parsed = json.loads(wp_raw)
        except (json.JSONDecodeError, ValueError) as exc:
            return _fail(
                400,
                work_plan_service.inbox_not_json_message(wp_raw, exc, wp_locale),
                help_url=work_plan_service.HELP_TEMPLATE_PATH,
            )
        if not isinstance(wp_parsed, dict):
            return _fail(
                400,
                work_plan_service.inbox_not_json_message(wp_raw, None, wp_locale),
                help_url=work_plan_service.HELP_TEMPLATE_PATH,
            )
        try:
            # a new body has nothing to compare against, so sent card
            # ids are kept and only missing ones are assigned by the server.
            wp_plan = work_plan_service.validate(
                work_plan_service.assign_card_ids(
                    wp_parsed, None, project_id=project, action="create",
                ),
                project_id=project,
                action="create",
                allow_pre_instruction_attachments=False,
            )
        except work_plan_service.WorkPlanValidationError as exc:
            return _fail(
                400,
                work_plan_service.inbox_error_message(exc, wp_locale),
                help_url=work_plan_service.HELP_TEMPLATE_PATH,
            )

    # a specification TS (test_contract_version: 2) is validated at submission,
    # before dry-run and numbering, like the WP body above — a malformed spec never gets a
    # document number. A TS without the marker is a legacy executable TS and is untouched.
    if doc_type.upper() == "TS":
        spec_failure = _spec_ts_submission_failure(
            body_for_guards if body_for_guards is not None else _submission_text(doc_path, content)
        )
        if spec_failure is not None:
            return spec_failure

    tr2_body = None
    if doc_type.upper() == "TR2":
        try:
            tr2_body = tr2_service.validate(
                tr2_service.parse(body_for_guards or ""), doc={})
            tr2_service.verify_pending_pair(
                project, group["group_id"], tr2_body["source_t2_doc_id"])
            tr2_root = tr2_service.resolve_source_root(project, group["group_id"])
            tr2_service.target_fingerprint(
                tr2_service.canonicalize(tr2_body)["edit_spec"], tr2_root)
        except tr2_service.Tr2ValidationError as exc:
            payload = error_payload(exc.code, details=exc.details)
            payload["help_url"] = "/flowgate/api/v1/help/items/authoring_guide/TR2"
            return JSONResponse(status_code=TR2_ERRORS[exc.code].http_status, content=payload)

    # Refuse a substantial body that is byte-identical to an existing document in a
    # *different* group — the submission-layer contamination signature (correct title,
    # stale/reused body). Runs in Step 5 so a validation *failure* (the 409 below) is
    # returned before the dry-run short-circuit, exactly like the other Step 5 checks
    # (failures never reach the dry-run path). fingerprint is reused at Step 7
    # to persist the body's hash into meta, making the guard effective going forward.
    # Fail-open on any read/lookup error — the guard must never 500 a real submission.
    fingerprints: dict = {}
    try:
        body_for_fp = body_for_guards if body_for_guards is not None else _submission_text(doc_path, content)
        fingerprints = _content_fingerprints(body_for_fp)
        # Work plans are excluded from this guard. the plan DEFERRED decided "we will not
        # build a path that copies a plan over from another group — the [Copy] on the
        # source view plus inbox creation stands in for it instead," so putting the same
        # plan into another group as-is is a **supported use**. Blocking it with the
        # same body-fingerprint judgment would close the one copy path the design chose.
        twin = (
            None if wp_plan is not None
            else _find_body_twin(fingerprints, exclude_group_id=group["group_id"])
        )
        if twin is not None:
            return _fail(
                409,
                "Duplicate body: this content matches "
                f"{twin['doc_id']} in another group. The submitted body looks like "
                "stale/reused content (correct title, wrong body). Re-send with this "
                "document's own content.",
            )
    except Exception:  # noqa: BLE001 — guard is defense-in-depth; never 500 a real submission
        fingerprints = {}  # unreadable doc_path / lookup error → skip; Step 6 still proceeds

    # TR validation precedes dry-run and all registration side effects.
    # Conventional-commit syntax is guidance, not a submission restriction.
    if doc_type.upper() == "TR":
        from flowgate.delivery.report.commit import commit_message as tr_commit_message
        try:
            commit_message_draft = tr_commit_message.validate(commit_message_raw)
        except ValueError:
            return _fail(422, tr_commit_message.ERROR_MESSAGE,
                error={"code": tr_commit_message.ERROR_CODE, "details": tr_commit_message.ERROR_DETAILS})

    # ── Step 5.7: TR scope validation ─────────────────────────────
    # TR-only. Cross-checks the body's Changed Files reported-list
    # against the changes the server actually observed in this group's worktree, so
    # work done outside the assigned scope is caught at submission time.
    #
    # Placement matters. It runs after the whole body has been read (the same material
    # as the Step 5.5 guards), and *before* the dry-run branch. Being before it means
    # dry-run and real registration get the same verdict, and the worker can preview
    # with dry_run before the real submission. A rejection happens before
    # numbering/storage/DB, so neither the document number nor the token is consumed.
    #
    # If validation itself fails (an unexpected exception), let the submission through
    # — a violation-detection feature dropping a normal submission with a 500 is worse
    # than the original incident it guards against.
    tr_scope_result: Optional[dict] = None
    worktree_untracked: Optional[dict] = None
    # task 1-5 / the review,4,5: the normalized locale shared from this
    # point through Step 5.9. Priority: the token's continuation_locale (unmanned
    # worker) > the request's x-locale header > ko (same order as the earlier implementation,
    # same reason as the regression).
    _locale = template_provision.normalize_locale(
        token_rec.get("continuation_locale") or request.headers.get("x-locale")
    )
    if doc_type.upper() in tool_registry.MUTATING_STEP_TYPES:
        try:
            scope_body = body_for_guards
            if scope_body is None:
                scope_body = _submission_text(doc_path, content)
            # a Graph attempt token is measured on its attempt tree (TRV-006 if
            # unresolvable — never the group worktree); a v0.1 token keeps the group.
            tr_scope_result = tr_scope_service.evaluate(
                project_id=project, group_id=group["group_id"], body=scope_body or "",
                locale=_locale,
                prior_declared=_prior_tr_declared(group["group_id"]),
                attempt_scope=tr_scope_service.resolve_attempt_scope(
                    token_rec, project, group["group_id"]),
            )
        except Exception:  # noqa: BLE001 — a validation failure must not block TR intake
            tr_scope_result = None
        # A project not subject to validation (git integration off) is an absence, not
        # a verdict. Carrying that into document meta and the dry-run response would
        # stamp a "not validated" card onto every TR of every integration-less project
        # — leave no indicator that nobody can ever clear.
        if tr_scope_result and tr_scope_result.get("verdict") == tr_scope_service.VERDICT_SKIPPED:
            tr_scope_result = None
        if tr_scope_result and tr_scope_result.get("verdict") == tr_scope_service.VERDICT_REJECT:
            # A rejected submission has no TR document ID (the number was never
            # reserved). Record it as a group-timeline event for later lookup — see
            # the tr_scope_service module docstring.
            try:
                db_events.create({
                    "event_type": "action_taken",
                    "project_id": project,
                    "group_id": group["group_id"],
                    "document_id": None,
                    "actor_user_id": actor_user_id,
                    "from_state": None,
                    "to_state": None,
                    "metadata": json.dumps({
                        "action_code": "tr_scope_rejected",
                        "prev_doc_id": prev_doc_id,
                        "token_id": token_rec.get("token_id"),
                        "dry_run": bool(_truthy(body.get("dry_run"))),
                        "stage": tr_scope_result.get("stage"),
                        "scope_source": tr_scope_result.get("scope_source"),
                        "attempt_id": tr_scope_result.get("attempt_id"),
                        "input_commit": tr_scope_result.get("input_commit"),
                        "codes": tr_scope_result.get("codes"),
                        "branch": tr_scope_result.get("branch"),
                        "out_of_scope": tr_scope_result.get("out_of_scope"),
                        "unconfirmed": tr_scope_result.get("unconfirmed"),
                        "unreported": tr_scope_result.get("unreported"),
                    }, ensure_ascii=False),
                })
            except Exception:  # noqa: BLE001 — a logging failure must not swallow the rejection itself
                pass
            return _fail(
                422,
                tr_scope_result.get("notice") or _TR_SCOPE_FALLBACK_COPY[_locale],
            )

        worktree_untracked = git_service.worktree_untracked_summary(
            project, group["group_id"]
        )

    # ── Step 5.75: Server-assembled type guard ─────────
    # A TSR is built by test_run_service.assemble_tsr() out of a finished run and is
    # registered through document_service directly — it never arrives here. So an
    # action:new submission naming one is, by construction, somebody writing it by hand.
    # Step 5.8 below cannot catch it: it only compares head type against submitted type,
    # and in the reported case both were TSR, so the manual document sailed through and
    # took the slot the run was going to fill. Placed before Step 5.8 and
    # before every side effect (numbering, storage, the document row), so a refusal —
    # dry-run or real — leaves the group exactly as it was.
    if is_server_assembled_type(doc_type):
        return _fail(
            409,
            _SERVER_ASSEMBLED_NEW_COPY[_locale].format(doc_type=doc_type.upper()),
        )

    # ── Step 5.8: Workflow-head type guard ────────────────────
    # Compare before the shared dry-run branch and before numbering/storage so a
    # mismatched preview and real submission fail identically without an orphan doc.
    # Standalone auto-complete types (M/CH) intentionally bypass this workflow-slot
    # constraint, matching their existing Step 7.5 behavior.
    # Work plans (WP) are also excluded from this check. A workflow head is a value
    # that pins down "the step document that comes next," which fits a step document,
    # but a work plan is advisory — it can be used at any point in the group and a
    # group can hold several of them (decision 5). Tying it to the head type
    # would make the AI-generation path the design chose 409 every time
    # the group is in progress.
    workflow_head: Optional[dict] = None
    if doc_type.upper() not in HEAD_TYPE_GUARD_EXEMPT_TYPES:
        try:
            workflow_head = db_wfseq.get_pending_head_by_group(group["group_id"], project)
        except Exception:
            # Step 7.5 is best-effort too; stores without workflow support retain the
            # legacy non-workflow creation path rather than failing unrelated submissions.
            workflow_head = None
        if workflow_head is not None:
            expected_head_type = str(workflow_head.get("type") or "").upper()
            submitted_type = doc_type.upper()
            if expected_head_type and expected_head_type != submitted_type:
                return _fail(
                    409,
                    _WORKFLOW_HEAD_MISMATCH_COPY[_locale].format(
                        expected_head_type=expected_head_type,
                        submitted_type=submitted_type,
                    ),
                )
    # a Graph node's token (mapped to a node open in its Flow's active run) writes the
    # type the server recorded for it (``worker_step_type_hooks.token_step_type``: the node's card, else the
    # node's own type, as the result binder binds it). A Graph Flow has no v0.1 sequence, so the head check
    # above never sees it; another type is refused the same way, before numbering / storage and for a
    # dry-run too. Only M / CH pass; a WP is not exempt here — a WP card's token writes its WP.
    # A local import as Step 7.5's below: this handler binds AUTO_COMPLETE_TYPES as a local name.
    from flowgate.workspace.document.core.constants import AUTO_COMPLETE_TYPES
    node_token_type: Optional[str] = None
    if doc_type.upper() not in AUTO_COMPLETE_TYPES:
        try:
            node_token_type = str(worker_step_type_hooks.token_step_type(token_rec) or "").upper() or None
        except Exception:
            # Same as the head lookup above: a failed lookup keeps the submission's legacy path.
            node_token_type = None
        if node_token_type is not None and node_token_type != doc_type.upper():
            return _fail(
                409,
                _WORKFLOW_HEAD_MISMATCH_COPY[_locale].format(
                    expected_head_type=node_token_type,
                    submitted_type=doc_type.upper(),
                ),
            )

    # ── Step 5.9: block real registration of corrupted text + body-fingerprint match
    # (proposal 3+4, the earlier implementation) ──
    # Before the side effect (document-number reservation), and before the dry-run
    # branch, so a rejection leaves no trace.
    _encoding_fields: dict[str, Optional[str]] = {"body": _probed_submission_text}
    if title_override:
        _encoding_fields["title"] = title_override
    elif body_for_guards:
        _title_line = _extract_title_from_content(body_for_guards)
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
        locale=_locale,
        probe_status=_probe_status,
        probe_received=_probe_received,
        fingerprint_texts=[_raw_submission_text or "", _probed_submission_text or ""],
    )
    if _encoding_fail is not None:
        return _encoding_fail

    # ── Dry-run short-circuit (dry-run, the earlier implementation) ──
    # All validation has passed; bail out before the first side effect (reserve_document).
    # new is not numbered yet, so doc_id is null and only group_name is echoed.
    # content_size is NOT a check here: _handle_new has no body-size validation.
    new_checks = ["auth", "context_binding", "permission", "doc_type", "referential_integrity"]
    if workflow_head is not None:
        new_checks.append("workflow_head")
    if node_token_type is not None:
        new_checks.append("node_token_type")
    if doc_path is not None:
        new_checks.append("doc_path")
    if body_for_guards is not None:
        new_checks.append("frontmatter_identity")
    if fingerprints:
        new_checks.append("dup_body")
    if commit_message_draft is not None:
        new_checks.append("commit_message")
    if wp_plan is not None:
        new_checks.append("work_plan_body")
    if normalizations:
        new_checks.append("header_normalized")
    would_register: dict = {
        "action": "new",
        "doc_id": None,
        "group_name": group["group_id"],
        "doc_type": doc_type,
        "checks_passed": new_checks,
    }
    # dry-run and real registration produce the same verdict. A
    # rejection has already returned above, so what lands here is pass/warn/observe;
    # when there is a warning reason, the verdict content is returned as-is so the
    # worker can fix the list before the real submission.
    if tr_scope_result is not None:
        new_checks.append("tr_scope")
        would_register["tr_scope"] = tr_scope_result
    if worktree_untracked is not None:
        would_register["worktree_untracked"] = worktree_untracked
    if normalizations:
        would_register["normalizations"] = normalizations
    dry_resp = _maybe_dry_run(body, token_rec, would_register, _locale)
    if dry_resp is not None:
        return dry_resp

    try:
        doc_code = numbering_service.reserve_document(
            group_id=group["group_id"],
            doc_type=doc_type,
            module=module,
        )
    except RuntimeError as exc:
        return _fail(503, f"Numbering lock timeout. Please retry shortly.: {exc}")

    canonical_doc_id = _build_doc_id(group["group_id"], doc_code)
    try:
        _, seq = parse_doc_code(doc_code)
    except ValueError:
        m = re.search(r"(\d+)$", doc_code)
        seq = int(m.group(1)) if m else 0
    project_settings = db_projects.get_settings(project)
    branch = (project_settings.get("branch") or "main").strip() if project_settings else "main"
    stored_path = _resolve_storage_path(
        project, module, group, canonical_doc_id, branch=branch, doc_type=doc_type,
    )

    try:
        stored_path.parent.mkdir(parents=True, exist_ok=True)
        if tr2_body is not None:
            pass  # tr2_service.save writes after workflow slot registration.
        elif wp_plan is not None:
            # The canonical body is written from the standard form the validator
            # returned, not the characters that were sent (decision 3-4).
            # If key order and whitespace wobbled on every save, the diff between
            # revisions would grow bigger than the value that actually changed. Writes
            # to a temp file then swaps it in wholesale, so a half-written canonical
            # body is never left behind.
            work_plan_service.write_body_atomically(stored_path, wp_plan)
            # the `doc_path` source in the token scratch is left in
            # place (see the plain-body branch below).
        else:
            # task 2.2: the canonical body is the single normalized string
            # every guard above already checked — never the pre-normalization
            # bytes, whether they arrived as `content` or as a `doc_path` file.
            # Writing those directly (the previous shutil.move/write_text(content))
            # let a collapsed header pass every check against the normalized text
            # and then save the un-repaired original, silently diverging from what
            # change_summary reports below.
            # newline="" is not decoration: text mode translates every "\n" to
            # os.linesep, so on Windows an LF body would land as CRLF and an
            # already-CRLF body as CRCRLF. The stored bytes must be exactly the
            # bytes that were normalized and checked.
            _write_submission_body(
                stored_path,
                body_for_guards if body_for_guards is not None else (_probed_submission_text or ""),
            )
            # the `doc_path` source (always inside the token scratch,
            # validate_doc_path) is no longer unlinked here. It used to go before the DB
            # registration below, so a failed db_docs.create / add_questions rolled back the
            # stored copy too and left neither file. The source now stays in the token
            # scratch and is reclaimed by the system scratch retention sweep.
    except OSError as exc:
        return _fail(500, f"Storage error: {exc}")

    try:
        file_content_for_title = stored_path.read_text(encoding="utf-8")
    except OSError:
        file_content_for_title = content if isinstance(content, str) else ""
    if wp_plan is not None:
        wp_title_locale = work_plan_service.resolve_title_locale(creation_locale=wp_locale)
        extracted_title = work_plan_service.derived_title(wp_plan, wp_title_locale)
    elif title_override:
        extracted_title = title_override
    else:
        extracted_title = _extract_title_from_content(file_content_for_title) or canonical_doc_id

    # ── Step 7: DB registration ──────────────────────────────────────────────────────
    now = now_iso()
    # D022: related_doc_ids → meta JSON. the regression: also persist the body fingerprint
    # ("content_sha256") so a later cross-group duplicate submission can be detected by
    # find_by_content_fingerprint. Insertion order keeps the value a stable substring
    # ('"content_sha256": "<hash>"') regardless of related_doc_ids, which the LIKE match
    # relies on (no schema migration; dialect-portable).
    meta_payload: dict = {}
    if related_doc_ids:
        meta_payload["related_doc_ids"] = related_doc_ids
    if fingerprints:
        meta_payload.update(fingerprints)
    # a pass/warn verdict is attached to the generated TR document and
    # looked up from the document detail view (a rejection has no document, so it goes
    # to events instead — see Step 5.7). Since this value is listed as-is on screen, the
    # list length is bounded here: putting the full reported/detected lists into meta
    # would balloon a single meta cell to tens of KB in a large group, and the screen
    # collapses it anyway.
    if tr_scope_result is not None:
        meta_payload["tr_scope"] = _tr_scope_meta(tr_scope_result)
    if snapshot_provenance:
        meta_payload["scratch_snapshot_provenance"] = snapshot_provenance
    # record the corruption/fingerprint bypass reason for audit purposes
    # (no new column/migration).
    _force_encoding_reason = str(body.get("force_encoding_reason") or "").strip()
    if _force_encoding_reason:
        meta_payload["force_encoding_reason"] = _force_encoding_reason
    # Authorship-path display (decision 7): the document info panel's
    # "Authored via: Human / AI" line reads this value. Human-
    # made and AI-made documents get the same review, but a reviewer must be able to
    # tell them apart. Also records which run made it.
    if wp_plan is not None:
        meta_payload["work_plan"] = {
            "origin": "ai",
            "origin_run_id": token_rec.get("ai_run_id"),
            "title_locale": wp_title_locale,
        }
    meta_value = json.dumps(meta_payload) if meta_payload else None
    # 081: freeze who authored this document at creation time. token_rec.ai_run_id
    # is only ever set on tokens issued to an AI run (0075) — an unmanned/manual token
    # leaves it unset, so origin_ai_run_id/origin_provider_name stay null rather than
    # guessing "human" or a provider.
    _origin_run_id = token_rec.get("ai_run_id")
    _origin_provider_name = _resolve_origin_provider_name(_origin_run_id)
    from flowgate.infra.storage.files import file_identity, remove_owned_file
    submission_file_identity = file_identity(stored_path) if stored_path.exists() else None

    def register_new():
        tr2_saved = None
        try:
            created_doc = db_docs.create({
                "doc_id": canonical_doc_id,
                "project_id": project,
                "module": module,
                "group_id": group["group_id"],
                "type_code": doc_type,
                "seq": seq,
                "title": extracted_title,
                "file_path": to_storage_relative(stored_path, project),
                "status": "open",
                "owner_id": actor_user_id,
                "triggered_by": prev_doc_id,
                "revision_no": 0,
                "created_at": now,
                "updated_at": now,
                "meta": meta_value,
                "commit_message": commit_message_draft,
                "origin_provider_name": _origin_provider_name,
                "origin_ai_run_id": _origin_run_id,
                # The TR2 canonical path is derived from the row (tr2_service.canonical_path_for_doc),
                # so the row must name the branch directory its file is stored under.
                **({"branch": branch} if tr2_body is not None else {}),
            })
            # / the design type ①: create document + query together. The AI
            # worker attaches low-confidence points as queries on that document
            # (asker_kind='ai'). On failure, roll back the document and file.
            new_questions = body.get("questions")
            if new_questions:
                from flowgate.workspace.question import q as q_service
                created_doc["question_precheck"] = q_service.add_questions(
                    doc_id=canonical_doc_id,
                    questions=new_questions,
                    asker_kind="ai",
                    project_id=project,
                    notify_audience=actor_user_id,
                    asker_provenance={"ai_run_id": _origin_run_id, "actual_provider_name": _origin_provider_name},
                    document_accompanied=True,
                )
            if wp_plan is not None:
                # persist the exact canonical AI-created bytes as r0 only
                # after the document row and any attached questions are registered.
                work_plan_service.ensure_revision_snapshot(
                    created_doc,
                    stored_path,
                    created_by=actor_user_id,
                    revision_no=0,
                )
        except Exception as exc:
            # storage/DB rollback: q_service validation failures must not leave a half-created
            # document, and their client-facing 4xx status must survive this route boundary.
            try:
                remove_owned_file(stored_path, submission_file_identity)
            except OSError:
                pass
            try:
                db_docs.delete(canonical_doc_id)
            except Exception:
                pass
            if isinstance(exc, HTTPException):
                detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
                return _fail(exc.status_code, detail)
            return _fail(500, f"DB registration error: {exc}")

        if snapshot_provenance:
            try:
                snapshot_access_service.attach_tr(
                    str(token_rec.get("ai_run_id") or ""), canonical_doc_id
                )
            except Exception:
                pass

        db_events.create({
            "event_type": "action_taken",
            "project_id": project,
            "group_id": group["group_id"],
            "document_id": None,
            "actor_user_id": actor_user_id,
            "from_state": None,
            "to_state": "open",
            "metadata": json.dumps({"action_code": "doc_created", "doc_id": canonical_doc_id}),
        })

        # ── Step 7.5: Workflow head processing (M: auto-complete / others: pending-review transition) ──────
        # T823: head-slot registration is best-effort (inside try/except);
        #       doc_review_status transition is mandatory for non-M (outside try/except).
        # /: auto-complete types (M memo, CH conversation) are the
        # single source of truth in AUTO_COMPLETE_TYPES; the literal "M" branches below
        # generalize to set membership so CH takes the same non-gate path as M.
        from flowgate.workspace.document.core.routes import AUTO_COMPLETE_TYPES
        try:
            from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq
            from flowgate.flow.workflow.pipeline.service import register_workflow_result
            head_item = _db_wfseq.get_pending_head_by_group(group["group_id"], project)
            if head_item is not None and head_item.get("type") == doc_type.upper():
                if doc_type.upper() in AUTO_COMPLETE_TYPES:
                    # M (memo) / CH (conversation): review step not needed — fill the
                    # result slot. Approval is set unconditionally below (L-AUTO §3.3).
                    _db_wfseq.set_item_result_doc_id(head_item["id"], canonical_doc_id)
                    # NOTE: do NOT silently finalize here even when this memo fills the
                    # last pending slot. AC (final approval) is an explicit review step
                    # (M042 §3.1 — PM rejected silent wf_done). With no pending slots
                    # left, head resolution surfaces AC/pending so the final-approval
                    # screen appears; wf_done is set only when AC is approved.
                    # the inbox path previously called mark_sequence_done +
                    # set the parent R to wf_done here, bypassing the AC gate and the
                    # "all steps approved" guard (a memo as the final slot finalized the
                    # whole workflow without review). Aligned with documents.py:819-827.
                else:
                    # Non-auto-complete with a matching head: register result slot.
                    # Status transition is handled unconditionally below (T823).
                    register_workflow_result(
                        item_id=head_item["id"],
                        registered_path=to_storage_relative(stored_path, project),
                        registered_doc_id=canonical_doc_id,
                        registered_at=now,
                        actor_user_id=actor_user_id,
                    )
        except Exception:
            pass

        # (L-AUTO): auto-complete types are created already-approved
        # regardless of whether a matching pending head slot existed above. A standalone-
        # opened conversation (CH) has no pre-seeded head, so without this its
        # doc_review_status would leak NULL — violating "approved on creation"
        #. Idempotent for M (already approved above).
        if doc_type.upper() in AUTO_COMPLETE_TYPES:
            try:
                from flowgate.workspace.document.repository import documents as _db_docs_ac
                _db_docs_ac.update(canonical_doc_id, {"doc_review_status": "approved"})
            except Exception:
                pass

        if tr2_body is not None:
            try:
                tr2_saved = tr2_service.create(
                    canonical_doc_id, tr2_body, actor=actor_user_id,
                    origin=tr2_service.ORIGIN_AI, token_id=token_rec.get("token_id"))
            except tr2_service.Tr2ValidationError as exc:
                db_docs.delete(canonical_doc_id)
                payload = error_payload(exc.code, details=exc.details)
                payload["help_url"] = "/flowgate/api/v1/help/items/authoring_guide/TR2"
                return JSONResponse(status_code=TR2_ERRORS[exc.code].http_status, content=payload)

        # T823: all non-auto-complete inbox docs must reach pending_review regardless of head.
        if doc_type.upper() not in AUTO_COMPLETE_TYPES:
            from flowgate.flow.workflow.pipeline.service import transition_document_review
            transition_document_review(
                doc_id=canonical_doc_id,
                action="submit",
                actor_user_id=actor_user_id,
                user_permissions={"document.update"},
            )

        return created_doc, tr2_saved

    if tr2_body is not None:
        from flowgate.flow.graph.ports.card_document_ports import dedicated_write
        try:
            registration = dedicated_write("tr2_registration", group["group_id"], canonical_doc_id,
                                           stored_path, register_new)
        except Exception:
            return _fail(500, "TR2 registration failed.")
    else:
        registration = register_new()
    if isinstance(registration, JSONResponse):
        return registration
    created_doc, tr2_saved = registration

    # a Graph-owned Flow hands the document to the result binder.
    from flowgate.flow.graph.http import v01_contact as _graph_contact
    _graph_contact.after_inbox_registered(group["group_id"], canonical_doc_id, doc_type, token_rec.get("token_id"))

    # ── Step 8: Token consumption ────────────────────────────────────────────────────
    token_service.consume(
        token_id=token_rec["token_id"],
        project_id=project,
        doc_id=canonical_doc_id,
    )

    # T-B4d: the AI's card title candidate, read apart from the document, after the commit and
    # the consume. It never changes this response, the document, the token or a review (never raises).
    from flowgate.flow.card.identity import node_title_hooks
    node_title_hooks.after_registration(group["group_id"], canonical_doc_id, token_rec.get("token_id"), body.get("node_title"),
                                        "new")

    # ── Step 9: Screen push (Phase 2) ──────────────────────────────────────────
    try:
        from flowgate.infra.events.publisher import publish_event_threadsafe, FlowEvent
        from flowgate.infra.events.event_types import EventType
        from flowgate.workspace.project.flows.routes import get_next_action_candidates

        def _push():
            base = dict(project=project, group_id=group["group_id"],
                        doc_id=canonical_doc_id, audience=actor_user_id)
            publish_event_threadsafe(FlowEvent(
                event_type=EventType.FILE_EXPLORER_REFRESH,
                payload={"operation": "created", "stored_path": str(stored_path)},
                **base,
            ))
            doc_rec = db_docs.get_by_id(canonical_doc_id)
            publish_event_threadsafe(FlowEvent(
                event_type=EventType.DOCUMENT_EXPLORER_REFRESH,
                payload={"operation": "created", "doc_id": canonical_doc_id,
                         "type": doc_type, "title": extracted_title,
                         "status": "open", "revision_no": 0},
                **base,
            ))
            publish_event_threadsafe(FlowEvent(
                event_type=EventType.GROUP_VIEW_REFRESH,
                payload={"group_id": group["group_id"], "reason": "document_added"},
                **base,
            ))
            # M026 Fix-4: SSE broadcast on None → pending_review transition.
            # : auto-complete types (M/CH) never reach pending_review,
            # so generalize the literal "M" guard to set membership.
            from flowgate.workspace.document.core.routes import AUTO_COMPLETE_TYPES
            if (
                doc_type.upper() not in AUTO_COMPLETE_TYPES
                and doc_rec
                and doc_rec.get("doc_review_status") == "pending_review"
            ):
                from flowgate.infra.events.publisher import broadcast_event_threadsafe
                broadcast_event_threadsafe(FlowEvent(
                    event_type=EventType.DOC_REVIEW_STATUS_CHANGED,
                    payload={
                        "doc_id": canonical_doc_id,
                        "prev_status": None,
                        "next_status": "pending_review",
                        "rejection_reason": None,
                    },
                    audience="*",
                    doc_id=canonical_doc_id,
                    project=project,
                    group_id=group["group_id"],
                ))
            candidates = get_next_action_candidates(group["group_id"])
            if candidates:
                publish_event_threadsafe(FlowEvent(
                    event_type=EventType.NOTIFICATION_NEW_ACTION_CANDIDATE,
                    payload={"doc_id": canonical_doc_id, "type": doc_type,
                             "title": extracted_title, "candidates": candidates},
                    **base,
                ))
            # D022 §3-3: Q-registration-only event (when doc_type='Q')
            if doc_type.upper() == "Q":
                publish_event_threadsafe(FlowEvent(
                    event_type=EventType.QNA_Q_REGISTERED,
                    payload={"q_doc_id": canonical_doc_id, "prev_doc_id": prev_doc_id,
                             "title": extracted_title, "status": "open"},
                    **base,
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
        logger.warning(f"[inbox new] Step 9 SSE publish failed (ignored): {_push_exc}")

    # ── Step 10: Response ─────────────────────────────────────────────────────────
    resp_content: dict = {
        "ok": True,
        "doc_id": canonical_doc_id,
        "stored_path": str(stored_path),
        "message": f"{canonical_doc_id} registered. You may end the session.",
    }
    if normalizations:
        resp_content["normalizations"] = normalizations
    # set 4 (scenario 15): counts the just-created file and attaches a change
    # summary. There is no old version to compare against, so before is null and
    # everything lands as an addition. The summary is not stored anywhere — it only
    # goes out in the response — so no new table or column is needed. Line numbers are
    # keyed to the **stored file**, so it re-reads stored_path rather than the sent
    # body — that way the outline lookup and the save summary agree on line numbers.
    if tr2_body is not None:
        spec = tr2_saved["body"]["edit_spec"]
        resp_content["change_summary"] = {
            "changed": f"edit {sum(e['kind'] == 'edit' for e in spec['edits'])}, "
                       f"create_file {sum(e['kind'] == 'create_file' for e in spec['edits'])}, "
                       f"deferred {len(spec['deferred'])}; {spec['termination']}; "
                       f"gate commands {len(spec['gate']['commands'])}"}
        resp_content.update({"doc_type": "TR2", "revision_no": tr2_saved["new_revision"],
                             "body": tr2_saved["body"]})
    elif wp_plan is not None:
        # A work plan has neither sections nor lines (decision 10). What an
        # unmanned worker needs to confirm is not "which section which line landed in"
        # but whether the quantities and assignments it sent were saved as-is, so it
        # distinguishes the format by kind and returns a dedicated summary.
        resp_content["change_summary"] = work_plan_service.change_summary(wp_plan, locale=_locale)
        resp_content.update({
            "doc_type": doc_type.upper(),
            "title": extracted_title,
            "revision_no": 0,
            "origin": "ai",
            "origin_run_id": token_rec.get("ai_run_id"),
        })
    else:
        resp_content["change_summary"] = _build_change_summary(
            doc_id=canonical_doc_id,
            after_path=stored_path,
            after_revision_no=0,
        )
    if worktree_untracked is not None:
        resp_content["worktree_untracked"] = worktree_untracked
    _record_change_summary(canonical_doc_id, tr2_saved["new_revision"] if tr2_body is not None else 0, resp_content["change_summary"], token_rec.get("issued_to"))
    # Continuous work self-chain (the review option B): for a continuation token,
    # embed next_token/next_mention/continuation_remaining so the worker proceeds to the
    # next step without a human re-issuing a token. No-op for ordinary tokens. Never
    # fails the (already-saved) submission — degrades to a paused envelope on any error.
    try:
        chain = _continuation_self_chain(
            request, token_rec, project, canonical_doc_id, doc_type
        )
        if chain:
            resp_content.update(chain)
            _chain_msg = _chain_message(chain, canonical_doc_id)
            if _chain_msg:
                resp_content["message"] = _chain_msg
    except Exception as _chain_exc:  # noqa: BLE001
        import LogAssist.log as logger
        logger.warning(f"[inbox new] continuation self-chain failed (ignored): {_chain_exc}")

    if created_doc.get("question_precheck") is not None:
        resp_content["question_precheck"] = created_doc["question_precheck"]
    return JSONResponse(content=resp_content, status_code=201)
