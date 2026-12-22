"""Workflow group creation and group state transitions."""
from __future__ import annotations

import logging
from typing import Any

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.infra.db.connection import now_iso
from flowgate.flow.workflow.pipeline.errors import PermissionError, TransitionError
from flowgate.flow.workflow.pipeline.event_logger import log_group_approved, log_state_changed
from flowgate.flow.workflow.pipeline.transition_rules import check_permission, get_group_rule

# Records keep the logger name of the service module this code came from.
_log = logging.getLogger("flowgate.flow.workflow.pipeline.service")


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
