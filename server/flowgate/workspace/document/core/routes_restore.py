"""Workflow restore route and the source restore of its TR commits.

Moved out of ``routes.py`` unchanged; ``routes.py`` re-exports every name.
"""
from __future__ import annotations

from typing import Any
from fastapi import Depends, HTTPException, Request
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.document.core.routes_common import _graph_contact
from flowgate.account.identity.rbac.access import require_target_permission as require_permission
from flowgate.workspace.document.core.routes_workflow import _content_fingerprint, _group_workflow_root_doc

from flowgate.workspace.document.core.routes_common import (
    _reject_if_group_disposed, _reject_if_group_ai_running, _reject_if_revert_pending, router, _log,
)
from flowgate.workspace.document.core.routes_models import _RestoreBody


# K11 — the forward restore's audit trail, a SEPARATE event for the same reason
# `workflow_rework_service.EVT_TR_COMMIT_CANCEL` is one: the restore's own event row is
# written inside the transaction, before git has run, and backfilling a committed audit row
# is the history edit this whole group refuses to do.
EVT_TR_COMMIT_REAPPLY = "workflow_restore_tr_commit_reapply"


def _attach_tr_commit_restore(
    payload: dict, project_id: str, group_id: str, restored: list[str], actor_user_id: str
) -> None:
    """Put the restored steps' source back and hang the outcome on the response.

    Whole key or no key — the rule ``_rearm_git`` already applies to ``tr_commit_cancel``.
    A half-filled object would have the screen announce that the source came back from a
    call that never ran, and "the restore is final either way" (D0005 K8) only stays true
    if the response never overstates what git did.
    """
    from flowgate.delivery.report.commit import commit as _tr_commit
    from flowgate.flow.workflow.pipeline import event_logger as _event_logger

    try:
        result = _tr_commit.restore_for_return(group_id, restored)
    except Exception:
        _log.warning("tr commit reapply failed for %s", group_id, exc_info=True)
        return
    payload["tr_commit_restore"] = result

    if not actor_user_id:
        return
    if not (result.get("blocked_reason") or result.get("reapplied") or result.get("skipped")):
        # A restore of a group that never had a canceled commit writes nothing: an audit
        # row saying "nothing happened" on every restore buries the ones that mean something.
        return
    try:
        _event_logger.log_event(
            event_type=EVT_TR_COMMIT_REAPPLY,
            project_id=project_id,
            actor_user_id=actor_user_id,
            group_id=group_id,
            metadata=dict(result),
        )
    except Exception:  # pragma: no cover - audit stays best-effort
        _log.warning("tr commit reapply audit failed for %s", group_id, exc_info=True)


@router.post("/workflow/restore")
@require_permission("project.document.update")
def restore_workflow(
    body: _RestoreBody,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict:
    """Reverse time-machine restore: re-approve unchanged rollback steps."""
    from flowgate.workspace.document.repository import documents as _db_docs
    from flowgate.flow.workflow.repository import workflow_return_points as _db_rp
    from flowgate.infra.db.connection import get_store
    from flowgate.flow.workflow.pipeline import event_logger as _event_logger

    doc = _db_docs.get_by_id(body.doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {body.doc_id}")
    graph_refusal = _graph_contact.time_machine_refusal(doc, request)
    if graph_refusal is not None:
        return graph_refusal
    group_id = doc.get("group_id")
    project_id = doc.get("project_id")
    if not project_id or not group_id:
        raise HTTPException(status_code=400, detail="Document has no project/group")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    _reject_if_revert_pending(doc)

    with get_store().transaction():
        rp = _db_rp.get_by_group(group_id)
        root_doc = _group_workflow_root_doc(doc)
        root_status = (root_doc or doc).get("doc_review_status") or "wf_in_progress"
        if rp is None:
            return {
                "ok": True,
                "restored": [],
                "stopped_at": None,
                "stopped_doc_id": None,
                "reached_front": False,
                "root_status": root_status,
                "return_point_cleared": False,
            }

        front_seq = int(rp["front_seq"])
        current_min = _db_rp.current_pending_min_seq(rp["id"])
        lower_bound = current_min if current_min is not None else front_seq
        destination = body.destination_seq if body.destination_seq is not None else front_seq
        destination = max(lower_bound, min(int(destination), front_seq))

        restored: list[str] = []
        stopped_at: int | None = None
        stopped_doc_id: str | None = None
        for candidate in _db_rp.list_candidates(rp["id"], destination):
            fingerprint = _content_fingerprint(candidate)
            if fingerprint is None or fingerprint != candidate.get("fingerprint"):
                stopped_at = int(candidate.get("seq") or 0)
                stopped_doc_id = candidate.get("doc_id")
                break
            restore_status = candidate.get("prev_status") or "approved"
            _db_docs.update(candidate["doc_id"], {"doc_review_status": restore_status})
            restored.append(candidate["doc_id"])

        reached_front = stopped_at is None and destination == front_seq
        return_point_cleared = False
        if reached_front:
            # Finalize (restore the root's pre-rewind status, clear the return point) ONLY when the
            # restore actually reconstructed the approved baseline. If any snapshot doc is still
            # pending_review — a pre-existing polluted return point whose prev_status was itself
            # pending — keep the return point and leave the root untouched rather than finalizing over
            # a pending step and laundering the pollution on the next rewind.
            still_pending = _db_rp.current_pending_min_seq(rp["id"])
            if still_pending is None:
                # Honest re-declaration: walk the root back to whatever it held before the rewind.
                # A genuinely-completed workflow becomes wf_done again; a workflow rewound mid-flight
                # is restored to wf_in_progress instead of being falsely declared done (0158). Legacy
                # return points predating root_prev_status default to wf_done (their old behaviour).
                target_root_status = rp.get("root_prev_status") or "wf_done"
                if root_doc is not None and root_doc.get("doc_review_status") != target_root_status:
                    _db_docs.update(root_doc["doc_id"], {"doc_review_status": target_root_status})
                    root_doc = _db_docs.get_by_id(root_doc["doc_id"])
                _db_rp.delete(rp["id"])
                return_point_cleared = True

        final_root = root_doc or _group_workflow_root_doc(doc) or doc
        root_status = final_root.get("doc_review_status") or root_status
        try:
            _event_logger.log_event(
                event_type="reverse_time_machine",
                project_id=project_id,
                actor_user_id=current_user["user_id"],
                group_id=group_id,
                document_id=final_root.get("id"),
                metadata={
                    "restored": restored,
                    "stopped_at": stopped_at,
                    "destination_seq": destination,
                    "front_seq": front_seq,
                    "return_point_cleared": return_point_cleared,
                },
            )
        except Exception as exc:  # pragma: no cover - best-effort event trail
            _log.warning("[workflow restore] event logging failed: %s", exc, exc_info=True)

        payload: dict[str, Any] = {
            "ok": True,
            "restored": restored,
            "stopped_at": stopped_at,
            "stopped_doc_id": stopped_doc_id,
            "reached_front": reached_front,
            "root_status": root_status,
            "return_point_cleared": return_point_cleared,
        }

    # K11 — the source half, and deliberately OUTSIDE the transaction above.
    # git is slow and takes the project lock; the rewind direction already learned to split
    # (`reopen_to_target` closes its transaction, then calls `_rearm_git`) and this is the
    # same shape read the other way. Only the steps this call actually brought forward are
    # in scope, and every existing key above keeps its name and meaning — a restore that
    # predates this feature reads identically.
    if restored:
        _attach_tr_commit_restore(
            payload, project_id, group_id, restored, current_user["user_id"],
        )
    from flowgate.delivery.report.tr2.service import notify_group_history_changed
    notify_group_history_changed(group_id)
    return payload
