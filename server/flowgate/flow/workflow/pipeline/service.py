"""Pipeline service — group/document lifecycle management.

Responsibilities:
- Group creation and state transitions (draft→in_progress→clarifying→approved→closed)
- CAS (Compare-And-Swap) handling for document state transitions
- Automatic Q state management
- Group completion candidate checks

Because T_documents is incomplete, this module directly uses the documents DB layer
(db.documents). The TR059 stub status is explicitly documented.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.document.core.constants import (
    AUTO_COMPLETE_TYPES,
    FILELESS_APPROVABLE_TYPES,
)

from flowgate.flow.workflow.pipeline.event_logger import (
    EVT_GROUP_APPROVED,
    log_group_completion_candidate,
    log_state_changed,
)
from flowgate.flow.workflow.pipeline.rejection_identity import new_rejection_id
from flowgate.flow.workflow.pipeline.transition_rules import (
    check_permission,
    get_doc_review_rule,
    get_doc_rule,
)
# The parts split out of this module; imported back so every name stays importable from here.
from flowgate.flow.workflow.pipeline.errors import (
    TransitionError, WorkflowSlotConflictError, WorkflowDocumentAlreadyLinkedError, PermissionError,
)
from flowgate.flow.workflow.pipeline.group_service import (
    create_group, transition_group, _collect_incomplete_warnings, _get_group_project,
)
from flowgate.flow.workflow.pipeline.approval_checks import (
    _EMPTY_BODY_APPROVAL_MESSAGES, _FILELESS_APPROVAL_STRUCTURE_MESSAGES, _NOT_WORKFLOW_HEAD_APPROVAL_MESSAGES,
    _WORKFLOW_HEAD_UNAVAILABLE_MESSAGES, _WORKFLOW_REVERT_PENDING_MESSAGES, _APPROVED_REVIEW_STATUSES,
    _WORKFLOW_ROOT_TYPES, WorkflowHeadMismatchError, WorkflowHeadUnavailableError, WorkflowRevertPendingError,
    _require_no_revert_pending_for_approval, _require_workflow_head_for_approval, _empty_body_approval_message,
    _fileless_approval_structure_message, _require_fileless_approval_structure, approvable_text,
    _require_document_body_for_approval, _TEST_GATE_MESSAGES, _spec_asset_refusal, _require_test_gate_for_approval,
)
from flowgate.flow.workflow.pipeline.rejection_history import (
    AI_RESPONSE_MAX_LEN, _UnidentifiableReviewId, UNIDENTIFIABLE_REVIEW_ID, is_review_row_id, rejection_review_key,
    parse_rejection_history, rejection_provenance_view, enrich_rejection_history_provenance,
    resolve_rejection_target, record_rejection_response, rejection_reason, rejection_count, history_count,
    names_review_of,
)
from flowgate.flow.workflow.pipeline.result_registration import (
    _log_workflow_slot_conflict, register_workflow_result,
)

_log = logging.getLogger(__name__)


# ── Document transition service ───────────────────────────────────────────────

def transition_document(
    *,
    doc_id: str,
    action: str,
    actor_user_id: str,
    user_permissions: set[str],
    comment: str | None = None,
) -> dict:
    """Transition document state using the CAS (Compare-And-Swap) pattern.

    UPDATE documents SET status=? WHERE doc_id=? AND status=?
    If rowcount=0, treat it as a concurrent update and raise TransitionError.
    """
    doc = db_docs.get_by_id(doc_id)
    if not doc:
        raise ValueError(f"Document not found: {doc_id}")

    current_status = doc["status"]
    rule = get_doc_rule(current_status, action)
    if rule is None:
        raise TransitionError(
            f"Invalid transition: document status {current_status} + action {action}"
        )

    # own.draft permission check: allow operating on the caller's own draft
    # document even without document.update
    effective_perms = set(user_permissions)
    if doc.get("owner_id") == actor_user_id and current_status == "draft":
        effective_perms.add("own.draft")
    if doc.get("owner_id") == actor_user_id:
        effective_perms.add("document.delete.own.draft")

    if not check_permission(effective_perms, rule.required_permissions):
        raise PermissionError(
            f"Insufficient permissions: one of {rule.required_permissions} is required"
        )

    # comment is required for reject
    if action == "reject" and not comment:
        raise ValueError("Comment required when rejecting (reason for rejection).")

    next_status = rule.next_state
    store = get_store()

    # CAS UPDATE
    update_fields: dict[str, Any] = {"status": next_status, "updated_at": now_iso()}
    if comment:
        existing_meta = {}
        if doc.get("meta"):
            try:
                existing_meta = json.loads(doc["meta"])
            except (json.JSONDecodeError, TypeError):
                existing_meta = {}
        existing_meta["reject_comment"] = comment
        update_fields["meta"] = json.dumps(existing_meta, ensure_ascii=False)

    success = store.update_cas(
        table="documents",
        row_id=doc_id,
        id_col="doc_id",
        expected_col="status",
        expected_val=current_status,
        updates=update_fields,
    )
    if not success:
        raise TransitionError("State transition failed (no fields to update)")

    # Re-read to confirm the actual change and detect CAS races
    updated = db_docs.get_by_id(doc_id)
    if not updated or updated["status"] != next_status:
        raise TransitionError(
            "Concurrent transition conflict detected. Please retry."
        )

    # Record the event
    project_id = doc.get("project_id", "")
    group_id = doc.get("group_id")
    log_state_changed(
        project_id=project_id,
        actor_user_id=actor_user_id,
        from_state=current_status,
        to_state=next_status,
        group_id=group_id,
        document_id=doc.get("id"),
        action_code=action,
    )

    # Handle automatic follow-up actions
    _handle_side_effects(
        doc=updated,
        action=action,
        actor_user_id=actor_user_id,
        user_permissions=user_permissions,
    )

    return updated


def _handle_side_effects(
    *,
    doc: dict,
    action: str,
    actor_user_id: str,
    user_permissions: set[str],
) -> None:
    """Automatic follow-up after a document transition (group updates, Q handling, etc.)."""
    doc_type = doc.get("type_code", "")
    group_id = doc.get("group_id")
    project_id = doc.get("project_id", "")

    # Workflow-root submit → group draft → in_progress
    if doc_type in {"R", "B"} and action == "submit" and group_id:
        group = db_groups.get_by_id(group_id)
        if group and group.get("status") == "draft":
            try:
                transition_group(
                    group_id=group_id,
                    action="start",
                    actor_user_id=actor_user_id,
                    user_permissions=user_permissions,
                )
            except (TransitionError, PermissionError):
                pass  # Ignore if it is already at in_progress or beyond

    # Q document creation (open) → group in_progress → clarifying
    if doc_type == "Q" and action == "submit" and group_id:
        group = db_groups.get_by_id(group_id)
        if group and group.get("status") == "in_progress":
            try:
                transition_group(
                    group_id=group_id,
                    action="clarify",
                    actor_user_id=actor_user_id,
                    user_permissions=user_permissions,
                )
            except (TransitionError, PermissionError):
                pass

    # A document submit → linked Q.status = 'answered'
    if doc_type == "A" and action == "submit" and group_id:
        _auto_answer_linked_q(doc=doc, actor_user_id=actor_user_id, user_permissions=user_permissions)

    # Q document approve → Q.status = 'closed'
    if doc_type == "Q" and action == "approve":
        pass  # Already handled in transition_document

    # When a Q document closes, check group clarifying → in_progress
    if doc_type == "Q" and action in ("approve", "close") and group_id:
        _check_clarifying_resume(
            group_id=group_id,
            actor_user_id=actor_user_id,
            user_permissions=user_permissions,
            project_id=project_id,
        )

    # Emit group_completion_candidate when all child documents are complete
    if action in ("approve", "close") and group_id:
        _check_group_completion(
            group_id=group_id,
            project_id=project_id,
            actor_user_id=actor_user_id,
        )


def _auto_answer_linked_q(
    *,
    doc: dict,
    actor_user_id: str,
    user_permissions: set[str],
) -> None:
    """Set the Q linked by an A document's target_id or triggered_by to 'answered'."""
    q_doc_id = doc.get("target_id") or doc.get("triggered_by")
    if not q_doc_id:
        return
    q_doc = db_docs.get_by_id(q_doc_id)
    if q_doc and q_doc.get("type_code") == "Q" and q_doc.get("status") == "open":
        store = get_store()
        now = now_iso()
        store.update_cas(
            table="documents",
            row_id=q_doc_id,
            id_col="doc_id",
            expected_col="status",
            expected_val="open",
            updates={"status": "answered", "updated_at": now},
        )
        log_state_changed(
            project_id=q_doc.get("project_id", ""),
            actor_user_id=actor_user_id,
            from_state="open",
            to_state="answered",
            group_id=q_doc.get("group_id"),
            document_id=q_doc.get("id"),
            action_code="auto_answered",
        )


def _check_clarifying_resume(
    *,
    group_id: str,
    actor_user_id: str,
    user_permissions: set[str],
    project_id: str,
) -> None:
    """Return clarifying → in_progress when the group has no open Q documents."""
    open_qs = db_docs.list_documents(
        project_id=project_id,
        group_id=group_id,
        type_code="Q",
        status="open",
    )
    if open_qs:
        return
    group = db_groups.get_by_id(group_id)
    if group and group.get("status") == "clarifying":
        try:
            transition_group(
                group_id=group_id,
                action="resume",
                actor_user_id=actor_user_id,
                user_permissions=user_permissions,
            )
        except (TransitionError, PermissionError):
            pass


def _check_group_completion(
    *,
    group_id: str,
    project_id: str,
    actor_user_id: str,
) -> None:
    """Emit completion_candidate when all group child documents are in terminal states."""
    terminal = {"approved", "closed", "cancelled"}
    docs = db_docs.list_documents(project_id=project_id, group_id=group_id)
    incomplete = [d for d in docs if d.get("status") not in terminal]
    log_group_completion_candidate(
        project_id=project_id,
        actor_user_id=actor_user_id,
        group_id=group_id,
        incomplete_count=len(incomplete),
    )


# ── Document review-state transition service ─────────────────────────────────

def transition_document_review(
    *,
    doc_id: str,
    action: str,
    actor_user_id: str,
    user_permissions: set[str],
    comment: str | None = None,
    locale: str = "ko",
    review_id: Any = None,
    dry_run: bool = False,
    mutation_principal: Any = None,
    expected_revision: int | None = None,
    request_key: str | None = None,
    expected_command_admission_fingerprint: str | None = None,
) -> dict:
    """Transition the document review state (doc_review_status column).

    Based on the DOC_REVIEW_TRANSITIONS rules.
    action: approve | reject | mark_revised

    2.1.5: `review_id` is the `document_reviews.id` an AUTOMATIC review rejection
    came from. Optional, defaults to None, so every existing caller -- the human [Reject]
    button above all -- keeps writing exactly the item shape it wrote before. When given
    and identifiable, the new rejection_history item carries the key, which is what lets
    the review gate tell "this review row was already rejected" from "the document is
    momentarily not in `rejected`" apart.
    """
    doc = db_docs.get_by_id(doc_id)
    if not doc:
        raise ValueError(f"Document not found: {doc_id}")

    # (S3): approval follows the authoritative workflow head, whoever asks
    # (the button is only a hint). Checked before the TR2 branch so a reopened, later TR2
    # cannot be approved out of order either.
    if action == "approve":
        _require_workflow_head_for_approval(doc, locale)

    # TR2 alone needs a source-changing approval. All other actions and document
    # types keep the established review transition and TR commit semantics.
    if action == "approve" and doc.get("type_code") == "TR2":
        from flowgate.delivery.report.tr2 import approval_service as tr2_approval_service
        return tr2_approval_service.approve(
            doc_id=doc_id, actor_user_id=actor_user_id,
            user_permissions=user_permissions, mutation_principal=mutation_principal,
            expected_revision=expected_revision, request_key=request_key, locale=locale,
            expected_command_admission_fingerprint=expected_command_admission_fingerprint,
        )

    # no TR2 review round any more. A TR2 not yet approved cannot be rejected or
    # resubmitted (an approved one's rewind belongs to the Time Machine).
    if (doc.get("type_code") == "TR2" and action in ("reject", "mark_revised", "submit")
            and doc.get("doc_review_status") not in ("approved", "wf_done")):
        from flowgate.delivery.report.tr2 import retirement
        if retirement.is_retired():
            retirement.refuse("review")

    current_review_status = doc.get("doc_review_status") or ""
    next_status = get_doc_review_rule(current_review_status, action)
    if next_status is None:
        raise TransitionError(
            f"Invalid review transition: doc_review_status={current_review_status!r} + action={action!r}"
        )

    # Permission check
    if action == "reject":
        required = ("document.reject",)
    elif action in ("mark_revised", "submit"):
        required = ("document.update", "own.draft")
    else:
        required = ("document.approve",)
    if not check_permission(user_permissions, required):
        raise PermissionError(f"Insufficient permissions: one of {required} is required")

    # comment is required for reject, except when a review of this document holds the reason
    from_review = action == "reject" and names_review_of(doc["doc_id"], review_id)
    if action == "reject" and not comment and not from_review:
        raise ValueError("Comment required when rejecting (reason for rejection).")

    spec_approval = None
    if action == "approve":
        _require_document_body_for_approval(doc, locale)
        _require_test_gate_for_approval(doc, locale)
        if str(doc.get("type_code") or "").upper() == "TS":
            from flowgate.ai.invoke import spec_execution as spec_execution_service
            from flowgate.delivery.verify.runs import (
                service as test_run_service,
                spec as test_spec_service,
            )
            content = test_run_service._read_doc_content_or_empty(doc)
            if test_spec_service.detect_contract_version(content) == test_spec_service.CONTRACT_SPEC:
                lang = locale if locale in ("ko", "en", "ja") else "ko"
                parsed = test_spec_service.parse_spec(content)
                # approval fixes the specification and queues the test
                # run; it never captures, copies or hashes the source, so it answers in the
                # same short time whatever the worktree's size. The automated Cases' test
                # files only have to exist and be safe here -- the run measures what it
                # executes. The dry run (precheck) asks the same and writes nothing.
                selected = spec_execution_service.automated_selection(parsed["cases"])
                paired = test_run_service._active_tsr_for_ts(doc)
                if paired and (paired.get("doc_review_status") == "approved"
                               or test_run_service.tsr_gate_state(paired).get("passed")):
                    # A card can run before its instruction is approved. Approving that
                    # card must retain its current passing report, not queue another run.
                    selected = []
                if selected:
                    try:
                        spec_execution_service.check_automation_assets(doc, selected)
                    except ValueError as exc:
                        raise TransitionError(_spec_asset_refusal(str(exc), lang)) from exc
                    blocker = spec_execution_service.admission_blocker(doc_id)
                    if blocker:
                        raise TransitionError(_TEST_GATE_MESSAGES["ts_run"][lang].format(**blocker))
                spec_approval = (parsed, selected)

    update_fields: dict[str, Any] = {
        "doc_review_status": next_status,
        "updated_at": now_iso(),
    }
    if comment:
        existing_meta: dict = {}
        if doc.get("meta"):
            try:
                existing_meta = json.loads(doc["meta"])
            except (json.JSONDecodeError, TypeError):
                existing_meta = {}
        existing_meta["review_comment"] = comment
        update_fields["meta"] = json.dumps(existing_meta, ensure_ascii=False)
    if action == "reject":
        update_fields["rejection_reason"] = comment or None  # Compatibility: keep the latest reason
        existing_history: list = parse_rejection_history(doc.get("rejection_history"))
        # assign a time-sortable rejection_id at creation so the AI
        # response can later be attached to this exact item (index/time alone is
        # unsafe). The four response fields start null — they are filled in when
        # the AI re-submits the rejected document through the inbox edit path
        # (see record_rejection_response below), not via any manual-input UI.
        item: dict[str, Any] = {
            "rejection_id": new_rejection_id(),
            "reason": comment or "",
            "rejected_at": now_iso(),
            "rejected_by": actor_user_id,
            "ai_response": None,
            "responded_at": None,
            "response_recorded_by": None,
            "response_revision_no": None,
        }
        if from_review:
            # 2.1.5: only a review of this document earns the key. A human rejection never
            # passes review_id, so it never grows a key it did not have; readers that do
            # not know it (the client, older rejection_history items) simply ignore it.
            item["review_id"] = review_id
        from flowgate.delivery.verify.repository import scenario_store
        scenario = scenario_store.scenario_of_anchor(doc)
        if scenario is not None:
            # a test card's scenario is reworked through its API, never a new revision: the rework is told by the
            # scenario's change number moving past this one (``review_loop_view.scenario_reworked``)
            item["scenario_change_seq"] = int(scenario["change_seq"])
            # the change number also moves with evidence: what the cases were tells a rework made outside a rework hop
            # (``test_cycle.reworked_since_rejection``)
            item["scenario_work"] = scenario_store.work_digest(scenario["scenario_id"])
        existing_history.append(item)
        update_fields["rejection_history"] = json.dumps(existing_history, ensure_ascii=False)

    if dry_run:
        return {
            "document": doc,
            "current_review_status": current_review_status,
            "next_status": next_status,
            "update_fields": update_fields,
        }

    if spec_approval is not None:
        from flowgate.ai.invoke import spec_execution as spec_execution_service
        from flowgate.delivery.verify.runs import basis as test_basis_service
        from flowgate.delivery.verify.runs import service as _runner
        parsed, selected = spec_approval
        lang = locale if locale in ("ko", "en", "ja") else "ko"
        # The Basis an earlier approval captured judged an earlier revision; the run
        # admitted below measures this one. It is set aside for audit, never judged again.
        update_fields["meta"] = test_basis_service.metadata_without_basis(
            {"meta": update_fields.get("meta") or doc.get("meta")})
        admitted = None
        with _runner._admission_lock:
            def stage_spec_approval():
                admitted = None
                fresh = db_docs.get_by_id(doc_id)
                if (fresh or {}).get("doc_review_status") != current_review_status or (
                    fresh or {}
                ).get("revision_no") != doc.get("revision_no"):
                    raise TransitionError("TS changed during approval")
                blocker = spec_execution_service.admission_blocker(doc_id) if selected else None
                if blocker:
                    raise TransitionError(_TEST_GATE_MESSAGES["ts_run"][lang].format(**blocker))
                updated = db_docs.update(doc_id, update_fields)
                if not updated:
                    raise TransitionError("Review status transition failed")
                if selected:
                    # Same transaction as the approval (steps 5-6): the queued run and
                    # the report it opens exist exactly when the approval does.
                    admitted = spec_execution_service.admit_on_approval(
                        updated, parsed, selected, runner_id=actor_user_id, locale=locale)
                    from flowgate.flow.workflow.repository import events as db_events
                    db_events.insert_event(doc_id, "test_spec_execution_admitted", note=json.dumps({
                        "run_id": admitted["run"]["run_id"], "tsr_doc_id": admitted["tsr_doc_id"],
                        "admission": spec_execution_service.ADMISSION_APPROVAL,
                        "ts_revision_no": doc.get("revision_no"),
                        "case_ids": admitted["selected_case_ids"], "actor": actor_user_id,
                    }, ensure_ascii=False))
                updated["spec_execution"] = ({
                    "run_id": admitted["run"]["run_id"], "tsr_doc_id": admitted["tsr_doc_id"],
                    "selected_case_ids": admitted["selected_case_ids"], "status": "queued",
                } if admitted else None)
                return updated, admitted
            from flowgate.flow.graph.ports.card_document_ports import dedicated_write
            updated, admitted = dedicated_write("generated_boundary", doc, stage_spec_approval)
        if admitted:
            # After commit: the run and its report are visible before anyone is told.
            _runner._emit_started(updated, admitted["run"])
            _runner._broadcast("group_view_refresh", updated, {
                "group_id": updated.get("group_id"), "reason": "test_report_opened",
                "doc_id": admitted["tsr_doc_id"], "run_id": admitted["run"]["run_id"],
            })
    else:
        updated = db_docs.update(doc_id, update_fields)
        if not updated:
            raise TransitionError("Review status transition failed")

    log_state_changed(
        project_id=doc.get("project_id", ""),
        actor_user_id=actor_user_id,
        from_state=f"review:{current_review_status}",
        to_state=f"review:{next_status}",
        group_id=doc.get("group_id"),
        document_id=doc.get("id"),
        action_code=f"review_{action}",
    )

    # this is the forward way home. A rewind leaves a return
    # point behind whose snapshot documents are all pending_review; approving the last of them
    # here means the rewound range has been rebuilt without restore, so the ledger no longer
    # describes a state anyone can return to. Clearing it at THIS write boundary is what lets
    # the read APIs report only coherent return points (item 5.4). The helper refuses to act
    # while any snapshot document is still pending (live or nested rewind) and ignores
    # approvals of never-snapshotted types (R/B, Q, AC, M). Best effort: the approval has
    # already been written and must not be undone by a bookkeeping failure.
    group_id = doc.get("group_id")
    if next_status == "approved" and group_id:
        from flowgate.flow.workflow.decision import rework as workflow_rework_service

        try:
            workflow_rework_service.clear_return_point_if_complete(group_id, doc)
        except Exception as exc:  # pragma: no cover - bookkeeping stays best-effort
            _log.warning(
                "[return point] cleanup after approving %s failed: %s", doc_id, exc, exc_info=True
            )

    # A WP is expanded only after its review state has become final.  Re-read both the
    # document and canonical body here: review/rework can have changed the revision since
    # this transition began.  The converter supplies candidates; the domain edit service
    # owns persistence, race checks, provenance and the application record.
    if next_status == "approved" and str(doc.get("type_code") or "").upper() == "WP":
        # Approval is already durable at this point.  Final expansion is deliberately
        # best-effort, like the return-point cleanup above: a stale sequence/plan or an
        # unreadable body must not turn a completed approval into an approve_failed/400
        # response.  expand_final_work_plan itself has no partial sequence write on its
        # conflict path; logging retains the exact failure for operator recovery.
        try:
            fresh_plan_doc = db_docs.get_by_id(doc_id)
            if fresh_plan_doc is not None and fresh_plan_doc.get("doc_review_status") == "approved":
                from flowgate.flow.workplan.plan import sequence as _wpseq
                from flowgate.flow.workplan.plan import service as _wp
                plan_body = _wp.load_body(
                    _wp.plan_path_for_doc(fresh_plan_doc),
                    project_id=fresh_plan_doc.get("project_id"),
                    doc_id=fresh_plan_doc.get("doc_id"),
                )
                expansion = _wpseq.expand_final_work_plan(
                    doc=fresh_plan_doc, plan=plan_body, locale=locale,
                )
                # The review transition remains the authority for approval, but the client
                # needs this post-step outcome to refresh an automatic save, preserve the
                # mode picker when a tail exists, or offer a retry after a failed save.
                updated["work_plan_expansion"] = expansion
                if expansion.get("status") == "expanded":
                    # Eagerly refresh the live target. Durable paused/handoff rows retain
                    # None, their existing run-to-end marker, and resolve the same latest
                    # sequence max on resume.
                    from flowgate.ai.invoke import service as _ai_invoke
                    _ai_invoke.rebase_active_to_end(
                        fresh_plan_doc.get("group_id"),
                        expansion.get("result", {}).get("doc_id")
                        or fresh_plan_doc.get("target_id")
                        or fresh_plan_doc.get("triggered_by"),
                    )
        except Exception as exc:  # final expansion follows a durable approval
            if "work_plan_expansion" not in updated:
                updated["work_plan_expansion"] = {
                    "status": "failed",
                    "reason": type(exc).__name__,
                }
            _log.warning(
                "[work plan] final expansion after approving %s failed: %s", doc_id, exc, exc_info=True
            )
    return updated


def precheck_document_review_transition(
    *,
    doc_id: str,
    action: str,
    actor_user_id: str,
    user_permissions: set[str],
    comment: str | None = None,
    locale: str = "ko",
    review_id: Any = None,
) -> dict:
    """Run the canonical review rules without writing documents or events."""
    return transition_document_review(
        doc_id=doc_id,
        action=action,
        actor_user_id=actor_user_id,
        user_permissions=user_permissions,
        comment=comment,
        locale=locale,
        review_id=review_id,
        dry_run=True,
    )


def commit_final_approval(
    *,
    doc_id: str,
    actor_user_id: str,
    user_permissions: set[str],
    locale: str = "ko",
    consume_hook: Any = None,
) -> dict:
    """Atomically approve one AC and finish its canonical R/B root.

    ``consume_hook`` is the earlier implementation seam: when supplied it runs inside the same
    transaction after both CAS updates and may raise (or return ``False``) to
    roll the whole unit back.
    """
    store = get_store()
    with store.transaction():
        plan = precheck_document_review_transition(
            doc_id=doc_id,
            action="approve",
            actor_user_id=actor_user_id,
            user_permissions=user_permissions,
            locale=locale,
        )
        doc = plan["document"]
        if str(doc.get("type_code") or "").upper() != "AC":
            raise TransitionError("Final approval requires an AC document")
        root = db_docs.get_by_id(doc.get("target_id") or "")
        if (
            root is None
            or root.get("group_id") != doc.get("group_id")
            or str(root.get("type_code") or "").upper() not in _WORKFLOW_ROOT_TYPES
            or root.get("doc_review_status") != "wf_in_progress"
        ):
            raise TransitionError("Workflow root is not in wf_in_progress")

        updated_doc = db_docs.update_review_status_cas(
            doc_id, plan["current_review_status"], plan["next_status"]
        )
        if updated_doc is None:
            raise TransitionError("Final approval document changed concurrently")
        updated_root = db_docs.update_review_status_cas(
            root["doc_id"], "wf_in_progress", "wf_done"
        )
        if updated_root is None:
            raise TransitionError("Workflow root changed concurrently")

        log_state_changed(
            project_id=doc.get("project_id", ""),
            actor_user_id=actor_user_id,
            from_state=f"review:{plan['current_review_status']}",
            to_state=f"review:{plan['next_status']}",
            group_id=doc.get("group_id"),
            document_id=doc.get("id"),
            action_code="review_approve",
        )
        log_state_changed(
            project_id=root.get("project_id", ""),
            actor_user_id=actor_user_id,
            from_state="review:wf_in_progress",
            to_state="review:wf_done",
            group_id=root.get("group_id"),
            document_id=root.get("id"),
            action_code="final_approval",
        )
        if consume_hook is not None and consume_hook(doc, root) is False:
            raise TransitionError("Final approval intent was already consumed")

    return {"document": updated_doc, "root": updated_root}
