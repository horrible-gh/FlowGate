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
from flowgate.flow.workflow.repository import workflow_item_results as db_wir
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.document.core.constants import (
    AUTO_COMPLETE_TYPES,
    FILELESS_APPROVABLE_TYPES,
)
from flowgate.workspace.document.core.lookup.content_search import _strip_frontmatter
from flowgate.infra.storage import paths as storage_paths

from flowgate.flow.workflow.pipeline.event_logger import (
    EVT_GROUP_APPROVED,
    EVT_WORKFLOW_SLOT_CONFLICT,
    log_event,
    log_group_approved,
    log_group_completion_candidate,
    log_state_changed,
)
from flowgate.flow.workflow.pipeline.rejection_identity import new_rejection_id
from flowgate.flow.workflow.pipeline.transition_rules import (
    check_permission,
    get_doc_review_rule,
    get_doc_rule,
    get_group_rule,
)

_log = logging.getLogger(__name__)


class TransitionError(Exception):
    """Attempted an invalid transition."""


class WorkflowSlotConflictError(Exception):
    """A workflow slot already holds a different document.

    Carries the three identifiers an operator needs to trace a refused eviction — which
    slot, what was in it, and what tried to take it — and exposes them in the same
    ``{"error": {"code": ...}}`` shape as
    :class:`flowgate.workspace.document.core.mutation_policy.MutationPolicyError`, so an API
    layer can answer 409 without parsing an English sentence back apart.
    """

    code = "workflow_slot_occupied"

    def __init__(
        self,
        *,
        item_id: int,
        existing_doc_id: str | None,
        requested_doc_id: str,
    ):
        message = (
            f"Workflow slot item_id={item_id} is already held by {existing_doc_id}; "
            f"refusing to overwrite it with {requested_doc_id}."
        )
        super().__init__(message)
        self.item_id = item_id
        self.existing_doc_id = existing_doc_id
        self.requested_doc_id = requested_doc_id
        self.error = {
            "code": self.code,
            "message": message,
            "item_id": item_id,
            "existing_doc_id": existing_doc_id,
            "requested_doc_id": requested_doc_id,
        }

    def body(self) -> dict:
        return {"error": self.error}


class WorkflowDocumentAlreadyLinkedError(WorkflowSlotConflictError):
    """The document being registered already occupies a *different* slot.

    The sibling refusal to :class:`WorkflowSlotConflictError`, and the mirror image of it.
    That one defends the target slot: it holds someone else's document, so do not evict it.
    This one defends the document: it is already somebody's slot's result, so do not link
    it to a second slot. B0001 produced exactly this shape — 0454's ``0005-TR`` sitting in
    slots 4 and 6 at once — and migration 090's uq_wfseq_items_result_doc now refuses it at
    the database. Raised here so the refusal arrives as an identified workflow conflict
    rather than as a driver's IntegrityError, and so the check does not depend on which
    engine is underneath.

    Deliberately a *subclass*: every caller that already answers 409 to a refused slot
    write answers 409 to this one without being taught about it, while ``code`` keeps the
    two distinguishable for anyone who looks. The occupancy conflict keeps its own meaning
    — it is still raised, unchanged, whenever the target slot holds another document.

    ``existing_item_id`` names the slot that already holds the document; ``item_id`` is the
    slot the caller was trying to write. ``existing_doc_id`` is None because the target
    slot's occupant is not what is wrong here.
    """

    code = "workflow_document_already_linked"

    def __init__(
        self,
        *,
        item_id: int,
        existing_item_id: int | None,
        requested_doc_id: str,
    ):
        message = (
            f"Document {requested_doc_id} already occupies workflow slot "
            f"item_id={existing_item_id}; refusing to link it to item_id={item_id} as well."
        )
        Exception.__init__(self, message)
        self.item_id = item_id
        self.existing_item_id = existing_item_id
        self.existing_doc_id = None
        self.requested_doc_id = requested_doc_id
        self.error = {
            "code": self.code,
            "message": message,
            "item_id": item_id,
            "existing_item_id": existing_item_id,
            "requested_doc_id": requested_doc_id,
        }


class PermissionError(Exception):
    """Insufficient permissions."""


# ── Group service ─────────────────────────────────────────────────────────────

def create_group(
    *,
    project_id: str,
    module: str,
    title: str,
    actor_user_id: str,
    user_permissions: set[str],
    group_id: str,
    priority: str | None = None,
    work_base_ref: str | None = None,
) -> dict:
    """Create a new group and register it in draft state.

    Parameters
    ----------
    group_id:
        Reserved group_id (determined by numbering_service).
    """
    if not check_permission(user_permissions, ("project.group.manage",)):
        raise PermissionError("Permission 'project.group.manage' is required.")

    from flowgate.delivery.gate.merge import review as git_service
    if work_base_ref is not None:
        work_base_ref = git_service.validate_group_work_base_ref(
            project_id, work_base_ref
        )
    else:
        # pin the creation-time project base (Git projects only).
        work_base_ref = git_service.default_work_base_ref_for_new_group(project_id)

    now = now_iso()
    return db_groups.create(
        {
            "group_id": group_id,
            "project_id": project_id,
            "module": module,
            "title": title,
            "priority": priority,
            "status": "draft",
            "created_at": now,
            "updated_at": now,
            "work_base_ref": work_base_ref,
        }
    )


def transition_group(
    *,
    group_id: str,
    action: str,
    actor_user_id: str,
    user_permissions: set[str],
    comment: str | None = None,
) -> dict:
    """Transition the group state.

    Returns
    -------
    dict
        Updated group row plus warning information.
    """
    group = db_groups.get_by_id(group_id)
    if not group:
        raise ValueError(f"Group not found: {group_id}")

    current_status = group["status"]
    rule = get_group_rule(current_status, action)
    if rule is None:
        raise TransitionError(
            f"Invalid transition: group {current_status} + action {action}"
        )

    if not check_permission(user_permissions, rule.required_permissions):
        raise PermissionError(
            f"Insufficient permissions: one of {rule.required_permissions} is required"
        )

    next_status = rule.next_state
    warnings: list[str] = []

    # Warn about incomplete child documents when approving the group
    if action == "approve":
        warnings = _collect_incomplete_warnings(group_id)

    # Update the database
    update_data: dict[str, Any] = {"status": next_status}
    if next_status == "closed":
        update_data["closed_at"] = now_iso()

    updated = db_groups.update(group_id, update_data)

    # Record the event
    log_state_changed(
        project_id=group["project_id"],
        actor_user_id=actor_user_id,
        from_state=current_status,
        to_state=next_status,
        group_id=group_id,
        action_code=action,
    )
    if action == "approve":
        log_group_approved(
            project_id=group["project_id"],
            actor_user_id=actor_user_id,
            group_id=group_id,
        )

    if str(next_status).lower() == "closed":
        try:
            from flowgate.ai.source.snapshot import (
                materialization as snapshot_materialization_service,
            )
            # actor_user_id is a real users.user_id FK; the group-close meaning lives in
            # cleanup_for_group's own trigger="group_finished" metadata, not in the actor.
            snapshot_materialization_service.cleanup_for_group(
                group_id, actor=actor_user_id
            )
        except Exception:
            # Group closure is already durable. Snapshot cleanup stays retryable via TTL.
            _log.warning("snapshot group-close cleanup failed for %s", group_id, exc_info=True)

    result = dict(updated or {})
    if warnings:
        result["__warnings"] = warnings
    return result


def _collect_incomplete_warnings(group_id: str) -> list[str]:
    """Return incomplete documents (open/draft/rejected) in the group."""
    terminal = {"approved", "closed", "cancelled"}
    docs = db_docs.list_documents(
        project_id=_get_group_project(group_id) or "",
        group_id=group_id,
    )
    incomplete = [d["doc_id"] for d in docs if d.get("status") not in terminal]
    return incomplete


def _get_group_project(group_id: str) -> str | None:
    g = db_groups.get_by_id(group_id)
    return g["project_id"] if g else None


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

_EMPTY_BODY_APPROVAL_MESSAGES = {
    "ko": "본문이 비어 있어 승인할 수 없습니다. 문서 내용을 채운 뒤 다시 승인하십시오.",
    "en": "The body is empty and cannot be approved. Fill in the document content, then approve again.",
    "ja": "本文が空のため承認できません。文書の内容を入力してから、もう一度承認してください。",
}
_FILELESS_APPROVAL_STRUCTURE_MESSAGES = {
    "ko": "최종 승인이 현재 워크플로 헤드가 아니어서 승인할 수 없습니다.",
    "en": "This final approval is not the current workflow head, so it cannot be approved.",
    "ja": "この最終承認は現在のワークフローヘッドではないため承認できません。",
}
_NOT_WORKFLOW_HEAD_APPROVAL_MESSAGES = {
    "ko": "이 문서는 현재 워크플로 단계(헤드)가 아니어서 승인할 수 없습니다. 앞선 단계 문서를 먼저 승인하십시오.",
    "en": "This document is not the current workflow step (head), so it cannot be approved. Approve the earlier step first.",
    "ja": "この文書は現在のワークフロー段階(ヘッド)ではないため承認できません。先の段階の文書を先に承認してください。",
}
_WORKFLOW_HEAD_UNAVAILABLE_MESSAGES = {
    "ko": "현재 워크플로 단계(헤드)를 확인할 수 없어 승인하지 않았습니다. 잠시 후 다시 시도하십시오.",
    "en": "The current workflow step (head) could not be read, so nothing was approved. Try again shortly.",
    "ja": "現在のワークフロー段階(ヘッド)を確認できないため承認しませんでした。しばらくしてから再試行してください。",
}
_WORKFLOW_REVERT_PENDING_MESSAGES = {
    "ko": "Time Machine 되돌리기의 승인 커밋 취소가 끝나지 않아 이 그룹의 워크플로를 진행할 수 없습니다. 반영안(TR2) 화면의 [커밋 취소 다시 시도]로 커밋 취소를 먼저 마치십시오.",
    "en": "A Time Machine rewind has not finished canceling an approved commit, so this group's workflow cannot advance. Finish the commit cancel with [Retry commit cancel] on the proposal (TR2) first.",
    "ja": "Time Machine の巻き戻しで承認コミットの取り消しが終わっていないため、このグループのワークフローは進められません。反映案(TR2)画面の[コミット取消を再試行]でコミット取り消しを先に完了してください。",
}
_APPROVED_REVIEW_STATUSES = {"approved", "wf_done"}
_WORKFLOW_ROOT_TYPES = {"R", "B"}


class WorkflowHeadMismatchError(TransitionError):
    """Approval of a workflow step that is not the sequence's effective head.

    A ``TransitionError`` so every approve surface already answers it with 409.
    """

    code = "workflow_not_head"


class WorkflowHeadUnavailableError(TransitionError):
    """The authoritative head of a slot document's sequence could not be read.

    The head guard fails closed. Without a readable head there is no
    way to tell an in-order approval from an out-of-order one, so nothing is approved.
    """

    code = "workflow_head_unavailable"


class WorkflowRevertPendingError(TransitionError):
    """A group whose Time Machine commit cancel is still pending cannot advance (RC3)."""

    code = "workflow_revert_pending"


def _require_no_revert_pending_for_approval(doc: dict, locale: str = "ko") -> None:
    """Refuse every approval in a group while a reopened TR2's commit is still live.

    (RC3, approach B): a blocked cancel leaves the group in an explicit
    pending state in which only the cancel retry may run. The pending TR2 itself is
    refused by its own rule (``tr2_revert_pending``); this closes the rest of the group,
    so no other step can be approved on top of a source that still carries the commit.
    Called for the workflow approvals only (slot results and the AC final approval), from
    :func:`_require_workflow_head_for_approval`; an unreadable ledger fails closed.
    """
    group_id = doc.get("group_id")
    if not group_id:
        return
    from flowgate.delivery.report.tr2 import service as tr2_service
    lang = locale if locale in _WORKFLOW_REVERT_PENDING_MESSAGES else "ko"
    try:
        pending = tr2_service.group_revert_pending(group_id)
    except Exception as exc:  # noqa: BLE001 — an unreadable ledger is not "nothing pending"
        _log.warning("[approval] revert-pending lookup failed for %s: %s", group_id, exc)
        raise WorkflowHeadUnavailableError(
            _WORKFLOW_HEAD_UNAVAILABLE_MESSAGES.get(lang) or _WORKFLOW_HEAD_UNAVAILABLE_MESSAGES["ko"]
        ) from exc
    if not pending or pending == [doc.get("doc_id")]:
        return
    raise WorkflowRevertPendingError(_WORKFLOW_REVERT_PENDING_MESSAGES[lang])


def _require_workflow_head_for_approval(doc: dict, locale: str = "ko") -> None:
    """Refuse to approve a slot result that sits after the authoritative workflow head.

    (S3): a Time Machine reopen re-pends every step from the target onward.
    The effective head is then the EARLIEST of them, yet nothing stopped a later N/NR/T
    from being approved first — out of order, ahead of the step the rewind returned to.
    Only documents that occupy a workflow slot are checked; non-slot documents (root,
    Q, AC, auto-complete M) keep their own rules — except that the AC final approval, like
    every slot result, is refused while the group's commit cancel is pending (RC3).
    """
    doc_id = doc.get("doc_id")
    if not doc_id or str(doc.get("type_code") or "").upper() in AUTO_COMPLETE_TYPES:
        return
    # An approved step is no longer anybody's head; approving it again is either an
    # idempotent replay (TR2 request_key) or refused by the review rules themselves.
    if doc.get("doc_review_status") in _APPROVED_REVIEW_STATUSES:
        return
    lang = locale if locale in _NOT_WORKFLOW_HEAD_APPROVAL_MESSAGES else "ko"
    # Fail closed: an unreadable sequence, or a slot whose sequence names no head, is
    # refused with its own code instead of being waved through as "probably the head".
    try:
        item = db_wfseq.get_item_by_result_doc_id(doc_id)
        if item is None:
            if str(doc.get("type_code") or "").upper() == "AC":
                _require_no_revert_pending_for_approval(doc, locale)
            return
        if item.get("sequence_id") is None:
            raise LookupError(f"workflow slot {item.get('id')} has no sequence")
        head = db_wfseq.get_effective_head(item["sequence_id"])
    except TransitionError:
        raise
    except Exception as exc:  # noqa: BLE001 — an unreadable sequence is not a head verdict
        _log.warning("[approval] workflow head lookup failed for %s: %s", doc_id, exc)
        raise WorkflowHeadUnavailableError(_WORKFLOW_HEAD_UNAVAILABLE_MESSAGES[lang]) from exc
    _require_no_revert_pending_for_approval(doc, locale)
    if head is None:
        _log.warning("[approval] workflow sequence %s has no effective head for %s",
                     item.get("sequence_id"), doc_id)
        raise WorkflowHeadUnavailableError(_WORKFLOW_HEAD_UNAVAILABLE_MESSAGES[lang])
    if head.get("id") == item.get("id"):
        return
    raise WorkflowHeadMismatchError(_NOT_WORKFLOW_HEAD_APPROVAL_MESSAGES[lang])


def _empty_body_approval_message(locale: str = "ko") -> str:
    return _EMPTY_BODY_APPROVAL_MESSAGES.get(locale) or _EMPTY_BODY_APPROVAL_MESSAGES["ko"]


def _fileless_approval_structure_message(locale: str = "ko") -> str:
    return (
        _FILELESS_APPROVAL_STRUCTURE_MESSAGES.get(locale)
        or _FILELESS_APPROVAL_STRUCTURE_MESSAGES["ko"]
    )


def _require_fileless_approval_structure(doc: dict, locale: str = "ko") -> None:
    """Require a file-less AC to be the structurally valid current group head."""
    type_code = str(doc.get("type_code") or "").upper()
    project_id = doc.get("project_id")
    group_id = doc.get("group_id")
    target_id = doc.get("target_id")
    if type_code != "AC" or not project_id or not group_id or not target_id:
        raise TransitionError(_fileless_approval_structure_message(locale))

    try:
        group_docs = db_docs.list_documents(
            project_id=project_id, group_id=group_id, limit=200
        ) or []
        root = next(
            (
                item
                for item in group_docs
                if item.get("doc_id") == target_id
                and str(item.get("type_code") or "").upper() in _WORKFLOW_ROOT_TYPES
            ),
            None,
        )
        sequence = db_wfseq.get_sequence_by_doc_id(target_id) if root else None
        effective_head = (
            db_wfseq.get_effective_head(sequence["id"])
            if sequence and sequence.get("id") is not None
            else None
        )
    except Exception as exc:
        raise TransitionError(_fileless_approval_structure_message(locale)) from exc

    if root is None or sequence is None or effective_head is not None:
        raise TransitionError(_fileless_approval_structure_message(locale))
    if root.get("doc_review_status") == "wf_done":
        raise TransitionError(_fileless_approval_structure_message(locale))
    if any(
        item.get("doc_id") != doc.get("doc_id")
        and str(item.get("type_code") or "").upper() == "AC"
        and item.get("status") != "archived"
        and item.get("doc_review_status") in _APPROVED_REVIEW_STATUSES
        for item in group_docs
    ):
        raise TransitionError(_fileless_approval_structure_message(locale))

    non_head_types = _WORKFLOW_ROOT_TYPES | {"Q"} | AUTO_COMPLETE_TYPES
    current_heads = [
        item
        for item in group_docs
        if str(item.get("type_code") or "").upper() not in non_head_types
        and item.get("status") != "archived"
        and item.get("doc_review_status") not in _APPROVED_REVIEW_STATUSES
    ]
    current_heads.sort(key=lambda item: (item.get("seq") or 0, item.get("doc_id") or ""))
    if not current_heads or current_heads[0].get("doc_id") != doc.get("doc_id"):
        raise TransitionError(_fileless_approval_structure_message(locale))


def approvable_text(doc: dict, content: str) -> bool:
    """Apply the existing non-blank body rule to text that was already read."""
    return bool(_strip_frontmatter(content).strip())


def _require_document_body_for_approval(doc: dict, locale: str = "ko") -> None:
    """Reject approval when a reviewable document has no readable, non-blank body."""
    type_code = str(doc.get("type_code") or "").upper()
    if type_code in FILELESS_APPROVABLE_TYPES:
        _require_fileless_approval_structure(doc, locale)
        return
    if type_code in AUTO_COMPLETE_TYPES:
        return

    stored_path = (doc.get("file_path") or "").strip()
    if not stored_path:
        raise TransitionError(_empty_body_approval_message(locale))

    branch = (doc.get("branch") or "main").strip() or "main"
    resolved = storage_paths.resolve_storage_path(
        stored_path,
        doc.get("project_id"),
        branch=branch,
    )
    if resolved is None or not resolved.is_file():
        raise TransitionError(_empty_body_approval_message(locale))

    try:
        content = resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise TransitionError(_empty_body_approval_message(locale)) from exc

    if not approvable_text(doc, content):
        raise TransitionError(_empty_body_approval_message(locale))


_TEST_GATE_MESSAGES = {
    "tsr": {
        "ko": "시험 gate를 통과하지 못한 시험성적서(TSR)는 승인할 수 없습니다. 서버 판정: {overall} (필수 Case 기준).",
        "en": "A test report (TSR) that has not passed the test gate cannot be approved. Server verdict: {overall} (required cases).",
        "ja": "試験ゲートを通過していない試験成績書(TSR)は承認できません。サーバー判定: {overall} (必須Case基準)。",
    },
    "ts": {
        "ko": "시험사양서(TS) 구조 검증 오류가 있어 승인할 수 없습니다: {errors}",
        "en": "The test specification (TS) has validation errors and cannot be approved: {errors}",
        "ja": "試験仕様書(TS)に構造検証エラーがあるため承認できません: {errors}",
    },
    # (step 4): which Case, which file -- checked for existence only.
    "ts_asset": {
        "ko": "자동 실행 Case {case_id}의 시험 파일 {path}을(를) 작업 공간에서 확인할 수 없어 승인할 수 없습니다 ({code}).",
        "en": "Automated Case {case_id}: its test file {path} cannot be confirmed in the workspace, so the TS cannot be approved ({code}).",
        "ja": "自動実行Case {case_id} の試験ファイル {path} を作業領域で確認できないため承認できません ({code})。",
    },
    "ts_run": {
        "ko": "이 TS의 시험 run {run_id}이(가) 아직 정리되지 않아 승인할 수 없습니다 ({error}).",
        "en": "Test run {run_id} of this TS is not settled yet, so the TS cannot be approved ({error}).",
        "ja": "このTSの試験run {run_id} がまだ整理されていないため承認できません ({error})。",
    },
}


def _spec_asset_refusal(raw: str, lang: str) -> str:
    """``check_automation_assets`` raises "<code>: <case_id>: <path>"."""
    code, _, rest = raw.partition(": ")
    case_id, _, path = rest.partition(": ")
    return _TEST_GATE_MESSAGES["ts_asset"][lang].format(
        code=code or raw, case_id=case_id or "-", path=path or "-")


def _require_test_gate_for_approval(doc: dict, locale: str = "ko") -> None:
    """approval is where the test gate becomes a workflow gate.

    * TSR — "the report exists" is not "the gate passed". A report whose newest result
      record is a specification result with a server-computed overall other than PASS is
      refused, whoever asks (a human, the chain, the review loop). The verdict is read from
      the server record, never from the report text, so an overall written into the body by
      anyone does not open the gate. Legacy executable TSRs are only assembled on all-green
      and keep their approval semantics.
    * TS — a specification TS (test_contract_version: 2) must validate before it can become
      the approved test basis.
    """
    type_code = str(doc.get("type_code") or "").upper()
    lang = locale if locale in ("ko", "en", "ja") else "ko"
    if type_code == "TSR":
        from flowgate.delivery.verify.runs import service as test_run_service

        gate = test_run_service.tsr_gate_state(doc)
        if gate.get("applies") and not gate.get("passed"):
            raise TransitionError(
                _TEST_GATE_MESSAGES["tsr"][lang].format(overall=gate.get("overall") or "NOT_RUN")
            )
    elif type_code == "TS":
        from flowgate.delivery.verify.repository import scenario_store
        from flowgate.delivery.verify.runs import (
            service as test_run_service,
            spec as test_spec_service,
        )

        scenario = scenario_store.scenario_of_anchor(doc)
        if scenario is not None:
            # a test card's scenario anchor: its cases are not in the body (the card's approval judges them)
            if not scenario_store.list_cases(scenario["scenario_id"]):
                raise TransitionError("scenario_no_cases")
            return
        content = test_run_service._read_doc_content_or_empty(doc)
        parsed = test_spec_service.parse_spec(content)
        if not parsed["cases"]:
            raise TransitionError("scenario_no_cases")
        if parsed["errors"]:
            raise TransitionError(
                _TEST_GATE_MESSAGES["ts"][lang].format(
                    errors="; ".join(err["message"] for err in parsed["errors"][:5])
                )
            )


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

    # comment is required for reject
    if action == "reject" and not comment:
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
    if action == "reject" and comment:
        update_fields["rejection_reason"] = comment  # Compatibility: keep the latest reason
        existing_history: list = parse_rejection_history(doc.get("rejection_history"))
        # assign a time-sortable rejection_id at creation so the AI
        # response can later be attached to this exact item (index/time alone is
        # unsafe). The four response fields start null — they are filled in when
        # the AI re-submits the rejected document through the inbox edit path
        # (see record_rejection_response below), not via any manual-input UI.
        item: dict[str, Any] = {
            "rejection_id": new_rejection_id(),
            "reason": comment,
            "rejected_at": now_iso(),
            "rejected_by": actor_user_id,
            "ai_response": None,
            "responded_at": None,
            "response_recorded_by": None,
            "response_revision_no": None,
        }
        if is_review_row_id(review_id):
            # 2.1.5: only a valid row id earns the key. A human rejection never
            # passes review_id, so it never grows a key it did not have; readers that do
            # not know it (the client, older rejection_history items) simply ignore it.
            item["review_id"] = review_id
        from flowgate.delivery.verify.repository import scenario_store
        scenario = scenario_store.scenario_of_anchor(doc)
        if scenario is not None:
            # a test card's scenario is reworked through its API, never a new revision: the rework is told by the
            # scenario's change number moving past this one (``review_loop_view.scenario_reworked``)
            item["scenario_change_seq"] = int(scenario["change_seq"])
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
    review_id = item.get("review_id")
    if is_review_row_id(review_id):
        try:
            from flowgate.workspace.document.repository import document_reviews as db_reviews
            row = db_reviews.get_by_id(int(str(review_id).strip()))
        except Exception:
            row = None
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


# ── Workflow result registration ──────────────────────────────────────────────

def _log_workflow_slot_conflict(
    conflict: WorkflowSlotConflictError, *, actor_user_id: str
) -> None:
    """Record a refused slot write in workflow_events.

    Takes either refusal — the slot is held by another document
    (:class:`WorkflowSlotConflictError`) or the document already holds another slot
    (class:`WorkflowDocumentAlreadyLinkedError`). Both land under the same
    ``workflow_slot_conflict`` event type; ``metadata.code`` tells them apart, so an
    operator reconstructing an incident sees one stream of refused writes rather than two.

    Best-effort on purpose: the caller is about to receive the conflict itself, so a
    failure to write the audit row must not replace it with a different error.
    """
    try:
        doc = db_docs.get_by_id(conflict.requested_doc_id) or {}
        project_id = doc.get("project_id")
        if not project_id:
            return
        log_event(
            event_type=EVT_WORKFLOW_SLOT_CONFLICT,
            project_id=project_id,
            actor_user_id=actor_user_id,
            group_id=doc.get("group_id"),
            document_id=doc.get("id"),
            metadata=conflict.error,
        )
    except Exception as exc:  # pragma: no cover - audit must never mask the conflict
        _log.warning(
            "[workflow] slot conflict audit event failed (item_id=%s, requested=%s): %s",
            conflict.item_id, conflict.requested_doc_id, exc,
        )


def register_workflow_result(
    *,
    item_id: int,
    registered_path: str,
    registered_doc_id: str,
    registered_at: str,
    actor_user_id: str,
) -> dict | None:
    """Register a workflow result — claim the slot, then INSERT into workflow_item_results.

    Set workflow_sequence_items.result_doc_id when registering a result doc.

    the occupancy invariant. A slot is claimable only when it
    is empty or already holds ``registered_doc_id``; a slot holding a *different*
    document raises :exc:`WorkflowSlotConflictError` and keeps what it has. Re-registering
    the same document stays allowed, because that is what every rejected-resubmit
    revision does to its own slot.

    the other half of the same invariant, now enforced by
    uq_wfseq_items_result_doc (migration 090): one document, one slot. Linking a document
    that already occupies a different slot raises
    :exc:`WorkflowDocumentAlreadyLinkedError` even when the target slot is empty. Both
    refusals leave the data and the ledger exactly as they were.

    Two details of the order matter and are not incidental:

    * The claim is a conditional UPDATE (``db.workflow_sequences.claim_item_result_doc_id``),
      not a read followed by a write. Two callers racing for the same empty slot are
      resolved by the database, so exactly one wins and the loser writes nothing at all.
    * The claim runs **before** the ledger INSERT. The old order wrote
      ``workflow_item_results`` first, so a registration that had no business happening
      still left a row that reads like a successful one — that ledger is precisely what
      had to untangle to date the eviction. Now a refused attempt leaves no
      ledger row, and the refusal itself is what gets recorded (as a
      ``workflow_slot_conflict`` event).

    .. deprecated:: T601
        The doc_review_status transition logic was removed from this function.
        Callers must perform doc_review_status transitions directly.
        T602 is expected to remove this function itself.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq

    # the document may already be some other slot's result. Migration 090
    # makes that a unique-index violation, which would surface as the driver's
    # IntegrityError — engine-specific, and a 500 on paths that already know how to
    # answer 409. Ask the reverse lookup first and refuse in the vocabulary the callers
    # speak. Re-registering into the slot it is already in is not this case and stays
    # allowed: that is what every rejected-resubmit revision does.
    linked = _db_wfseq.get_item_by_result_doc_id(registered_doc_id)
    if linked is not None and linked.get("id") != item_id:
        already = WorkflowDocumentAlreadyLinkedError(
            item_id=item_id,
            existing_item_id=linked.get("id"),
            requested_doc_id=registered_doc_id,
        )
        _log_workflow_slot_conflict(already, actor_user_id=actor_user_id)
        raise already

    # `item is None` means the row does not exist — there is no occupant to defend and
    # the conditional UPDATE was a no-op, so this keeps the pre-0457 behaviour of
    # recording the result rather than inventing a conflict against a missing slot.
    #
    # The lookup above is a check, not a lock, so a claim can still lose the same race the
    # CAS below resolves — the constraint is what actually decides it. Re-read rather than
    # inspect the driver's error: if the document ended up in a slot that is not this one,
    # this call is the loser and gets the same refusal it would have got a moment earlier.
    try:
        item = _db_wfseq.claim_item_result_doc_id(item_id, registered_doc_id)
    except Exception as claim_exc:
        raced = _db_wfseq.get_item_by_result_doc_id(registered_doc_id)
        if raced is None or raced.get("id") == item_id:
            raise
        already = WorkflowDocumentAlreadyLinkedError(
            item_id=item_id,
            existing_item_id=raced.get("id"),
            requested_doc_id=registered_doc_id,
        )
        _log_workflow_slot_conflict(already, actor_user_id=actor_user_id)
        raise already from claim_exc
    occupant = (item or {}).get("result_doc_id")
    if item is not None and occupant != registered_doc_id:
        conflict = WorkflowSlotConflictError(
            item_id=item_id,
            existing_doc_id=occupant,
            requested_doc_id=registered_doc_id,
        )
        _log_workflow_slot_conflict(conflict, actor_user_id=actor_user_id)
        raise conflict

    db_wir.insert_result(
        item_id=item_id,
        registered_path=registered_path,
        registered_doc_id=registered_doc_id,
        registered_at=registered_at,
    )

    return db_docs.get_by_id(registered_doc_id)

