"""Display-only Flow archive/restore (v02test.0002 T-c). Never operates on Git or documents."""
from __future__ import annotations

from flowgate.delivery.gate.decisions.publish import cleanup
from flowgate.delivery.gate.decisions import repository as decisions
from flowgate.workspace.document.repository import documents
from flowgate.workspace.project.repository import groups
from flowgate.workspace.document.core.roots.live import is_live_root
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.canvas import canvas_events, canvas as canvas_service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard, with_read_snapshot


def archive_eligibility(flow_id: str) -> dict:
    run = run_store.current_run(flow_id)
    if run is None:
        # A Flow with historical runs is not a legacy Flow.
        completed = False
        if not run_store.list_runs(flow_id, 1, 0)[1]:
            roots = documents.get_documents_by_group_id(flow_id)
            completed = any(is_live_root(doc) and doc.get("doc_review_status") == "wf_done" for doc in roots)
        reason = cleanup.activity_blocker(flow_id, None)
    else:
        rows = decisions.decisions_of_run(flow_id, run["run_id"])
        completed = bool(run_store.completed(run) and any(row["status"] == decisions.SUCCEEDED for row in rows))
        if any(row["status"] in decisions.RESERVING for row in rows):
            return {"eligible": False, "reason": "gate_job_unfinished", "completed": completed}
        reason = cleanup.activity_blocker(flow_id, run["run_id"])
        if reason is None and run["status"] == run_store.RUNNING:
            reason = "work_unfinished"
    return {"eligible": reason is None, "reason": reason, "completed": completed}


def _view(group: dict) -> dict:
    archived = group.get("archived_at") is not None
    eligibility = archive_eligibility(group["group_id"])
    if archived:
        eligibility.update(eligible=False, reason="already_archived")
    return {"archived": archived, "archived_at": group.get("archived_at"),
            "archived_by": group.get("archived_by"), **eligibility}


def read(flow_id: str, actor: str, authorize) -> dict:
    def body():
        group = canvas_service.load_flow(flow_id)
        authorize(actor, group, "read")
        return _view(group)
    return with_read_snapshot(body)


def change(flow_id: str, actor: str, archived: bool, authorize) -> dict:
    # Check access before taking a guard, then again against the row read under it.
    authorize(actor, canvas_service.load_flow(flow_id), "write")

    def body():
        group = canvas_service.load_flow(flow_id)
        authorize(actor, group, "write")
        if (group.get("archived_at") is not None) == archived:
            return _view(group)
        if archived:
            eligibility = archive_eligibility(flow_id)
            if not eligibility["eligible"]:
                raise GraphApiError(409, eligibility["reason"], {"flow_id": flow_id})
        if groups.set_archive(flow_id, archived, actor):
            canvas_events.publish_archive_changed(project_id=group["project_id"], flow_id=flow_id,
                                                  archived=archived, actor_user_id=actor)
        return _view(canvas_service.load_flow(flow_id))

    return with_flow_guard(flow_id, body)
