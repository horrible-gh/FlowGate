"""Checks of a new document submission (``action: new``), in the order they run, and what a dry run reports.

Split out of ``routes.py``, whose ``_handle_new`` runs them before a document number is reserved. Each check answers
the refusal, or None when the submission goes on; ``NewSubmission`` carries what later steps read.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.flow.workflow.repository import workflow_events as db_events
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.workspace.document.core.constants import (
    HEAD_TYPE_GUARD_EXEMPT_TYPES,
    WORK_PLAN_TYPE,
    is_server_assembled_type,
)
from flowgate.delivery.report.tr2 import service as tr2_service
from flowgate.delivery.report.tr2.errors import TR2_ERRORS, error_payload
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.delivery.gate.merge import review as git_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source.tools import registry as tool_registry
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.ai.invoke import worker_step_type_hooks

from flowgate.workspace.document.inbox.routes_common import (
    _fail, _is_valid_doc_type, _normalize_doc_id, _normalize_group_name, _permission_for_new, _resolve_group,
    _token_scratch_dir, _truthy, validate_doc_path,
)
from flowgate.workspace.document.inbox.routes_body import (
    _content_fingerprints, _find_body_twin, _frontmatter_guard_internal_error, _frontmatter_submission_guard,
    _normalize_submission_body, _submission_text,
)
from flowgate.workspace.document.inbox.routes_encoding import _document_probe
from flowgate.workspace.document.inbox.routes_checks import (
    _check_context_binding, _design_template_submission_error, _disposed_group_fail, _permission_denied,
    _prior_tr_declared, _SERVER_ASSEMBLED_NEW_COPY, _spec_ts_submission_failure, _TR_SCOPE_FALLBACK_COPY,
    _WORKFLOW_HEAD_MISMATCH_COPY,
)


@dataclass
class NewSubmission:
    """One new document submission: each step sets the values the steps after it read."""

    # check_request
    project: str = ""
    module: str = ""                            # the request's value until check_document sets the group row's
    group_name: str = ""
    prev_doc_id: str = ""
    doc_type: str = ""
    doc_path: Optional[str] = None
    content: Optional[str] = None
    related_doc_ids: Any = None
    title_override: Optional[str] = None
    commit_message_raw: str = ""
    commit_message_draft: Optional[str] = None
    commit_message_styled: bool = False         # check_content: received with the person's commit message style
    token_rec: dict = field(default_factory=dict)
    actor_user_id: str = ""
    # check_document
    group: dict = field(default_factory=dict)
    raw_submission_text: Optional[str] = None   # as sent: a fingerprint basis
    probed_submission_text: Optional[str] = None  # without the encoding probe: encoding check, fingerprint basis
    body_for_guards: Optional[str] = None       # header normalized as well: every other check, and what is stored
    probe_status: Any = None
    probe_received: Any = None
    normalizations: list[dict] = field(default_factory=list)
    tr2_body: Optional[dict] = None
    # check_content
    fingerprints: dict = field(default_factory=dict)
    tr_scope_result: Optional[dict] = None
    worktree_untracked: Optional[dict] = None
    locale: str = ""
    # check_type
    workflow_head: Optional[dict] = None
    node_token_type: Optional[str] = None
    # store_file
    canonical_doc_id: str = ""
    seq: int = 0
    branch: str = ""
    stored_path: pathlib.Path = field(default_factory=pathlib.Path)
    extracted_title: str = ""
    now: str = ""
    meta_value: Optional[str] = None
    origin_run_id: Optional[str] = None
    origin_provider_name: Optional[str] = None
    submission_file_identity: Any = None
    # register
    created_doc: dict = field(default_factory=dict)
    tr2_saved: Optional[dict] = None


def check_request(new: NewSubmission, raw_token: str, body: dict) -> Optional[JSONResponse]:
    """Steps 1 to 4: required fields, the token and what it is bound to, and the permission."""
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
    if doc_type.upper() == WORK_PLAN_TYPE:
        return _fail(410, "Work plan (WP) documents are retired and can no longer be created.",
                     error={"code": "work_plan_retired"})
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

    if doc_type.upper() == "TS":
        # a test card whose scenario lives in the scenario tables writes no TS document: its cases go through the API
        from flowgate.shared import ai_run_ports  # the card owns the cycle
        _api_only = ai_run_ports.new_scenario_refusal(token_rec)
        if _api_only is not None:
            _message = ("This test card's scenario is managed through the scenario API: "
                        f"{_api_only.get('scenario') or _api_only['card_scenario']}")
            if _api_only.get("migration"):
                # the card's scenario line holds a TS of the document era: securing refuses it until it is migrated
                _message += ". " + _api_only["migration"]["message"]
            return _fail(409, _message, error={"code": ai_run_ports.SCENARIO_API_ONLY, "details": _api_only})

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

    new.project = project
    new.module = module
    new.group_name = group_name
    new.prev_doc_id = prev_doc_id
    new.doc_type = doc_type
    new.doc_path = doc_path
    new.content = content
    new.related_doc_ids = related_doc_ids
    new.title_override = title_override
    new.commit_message_raw = commit_message_raw
    new.commit_message_draft = commit_message_draft
    new.token_rec = token_rec
    new.actor_user_id = actor_user_id
    return None


def check_document(new: NewSubmission, request: Request) -> Optional[JSONResponse]:
    """Step 5: the document type, the documents and group it refers to, and the form of the body."""
    project = new.project
    module = new.module
    group_name = new.group_name
    prev_doc_id = new.prev_doc_id
    doc_type = new.doc_type
    doc_path = new.doc_path
    content = new.content
    token_rec = new.token_rec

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

    # From here on the module is the group row's module, not the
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

    # a specification TS (test_contract_version: 2) is validated at submission,
    # before dry-run and numbering — a malformed spec never gets a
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

    new.module = module
    new.group = group
    new.raw_submission_text = _raw_submission_text
    new.probed_submission_text = _probed_submission_text
    new.body_for_guards = body_for_guards
    new.probe_status = _probe_status
    new.probe_received = _probe_received
    new.normalizations = normalizations
    new.tr2_body = tr2_body
    return None


def check_content(new: NewSubmission, request: Request, body: dict) -> Optional[JSONResponse]:
    """Step 5 continued: a body copied from another group, the commit message and the TR scope."""
    project = new.project
    prev_doc_id = new.prev_doc_id
    doc_type = new.doc_type
    doc_path = new.doc_path
    content = new.content
    commit_message_raw = new.commit_message_raw
    commit_message_draft = new.commit_message_draft
    token_rec = new.token_rec
    actor_user_id = new.actor_user_id
    group = new.group
    body_for_guards = new.body_for_guards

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
        twin = _find_body_twin(fingerprints, exclude_group_id=group["group_id"])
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
        from flowgate.shared import ai_run_ports
        style = ai_run_ports.chat_commit_style(token_rec.get("issued_to"))
        check = tr_commit_message.validate_styled if style else tr_commit_message.validate
        new.commit_message_styled = bool(style)
        try:
            commit_message_draft = check(commit_message_raw)
        except ValueError as exc:
            return _fail(422, tr_commit_message.refusal_message(
                    style, exc, token_rec.get("continuation_locale") or request.headers.get("x-locale") or "ko"),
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
    # Share the normalized locale through encoding validation. Priority: the token's
    # continuation_locale (unmanned worker) > the request's x-locale header > ko.
    _locale = template_provision.normalize_locale(
        token_rec.get("continuation_locale") or request.headers.get("x-locale")
    )
    if doc_type.upper() in tool_registry.SOURCE_WRITE_STEP_TYPES:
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

    new.commit_message_draft = commit_message_draft
    new.fingerprints = fingerprints
    new.tr_scope_result = tr_scope_result
    new.worktree_untracked = worktree_untracked
    new.locale = _locale
    return None


def check_type(new: NewSubmission) -> Optional[JSONResponse]:
    """Step 5 continued: whether the type may be written by hand and is the one the workflow or the card expects."""
    project = new.project
    doc_type = new.doc_type
    token_rec = new.token_rec
    group = new.group
    _locale = new.locale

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

    new.workflow_head = workflow_head
    new.node_token_type = node_token_type
    return None


def dry_run_report(new: NewSubmission) -> dict:
    """What a dry run answers as ``would_register``."""
    doc_type = new.doc_type
    doc_path = new.doc_path
    commit_message_draft = new.commit_message_draft
    group = new.group
    body_for_guards = new.body_for_guards
    normalizations = new.normalizations
    fingerprints = new.fingerprints
    tr_scope_result = new.tr_scope_result
    worktree_untracked = new.worktree_untracked
    workflow_head = new.workflow_head
    node_token_type = new.node_token_type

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
    return would_register
