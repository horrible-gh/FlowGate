"""Work scope of a Flow for the flow/workflow tests: real worktrees, unreported changes, unverified work-base
floors, disposal and work plan cards.

    from testkit.seed import flow_workflow_scope as scope
    worktree = scope.start_worktree(project, git_flow, checkout)   # a real group worktree, floor verified
    scope.leave_change(worktree, "stray.txt")                      # an uncommitted file a worker left
    scope.report_changes(git_flow, user, ["stray.txt"])            # an approved TR that reports it
    scope.record_unverified(git_flow)                              # the floor can no longer be measured
    scope.dispose(flow)                                            # the product's disposal of the Flow
    plan = scope.create_plan(flow, user, root=decided)             # a work plan (N x1, T x2) under ``decided``
    scope.plan_cards(plan)                                         # its cards in plan order
    scope.corrupt_plan(plan)                                       # its stored file is no longer JSON

The work plan creation route is retired, so a plan is numbered and filed the way the plan routes read it:
canonical ``document.json`` under the Flow's storage, the root document as ``target_id``.
"""
from __future__ import annotations

from testkit.seed.flow_workflow import (dispose, leave_change, record_unverified, report_changes, start_worktree,
                                        stored_job)

__all__ = ["corrupt_plan", "create_plan", "dispose", "leave_change", "plan_cards", "record_unverified",
           "report_changes", "start_worktree", "stored_job"]

PLAN_COUNTS = {"N": 1, "T": 2}


def create_plan(flow: dict, owner: dict, *, root: dict | None = None, title: str = "Work plan") -> dict:
    """A draft WP document of ``flow`` (N x1, T x2, no provider) hanging from ``root`` (a new R when omitted)."""
    from flowgate.flow.card.documents import repository
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.core import service
    from flowgate.workspace.project.numbering import service as numbering
    from testkit.seed import documents

    flow_id, project_id = flow["group_id"], flow["project_id"]
    module = flow.get("module") or "none"
    root = root or documents.create_document(flow, owner, type_code="R", title="Root requirement")
    code = numbering.reserve_document(group_id=flow_id, doc_type="WP", module=module)
    path = paths.document_path(project_id=project_id, group_code=flow_id, doc_code=code, filename=wp.DOCUMENT_FILENAME,
                               module=module, branch=repository.project_branch(project_id))
    body = wp.validate(wp.initial_body(list(PLAN_COUNTS), [], project_id, quantities=PLAN_COUNTS), project_id=project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(wp.dumps(body), encoding="utf-8")
    return service.create_document({
        "doc_id": f"{flow_id}.{code}", "project_id": project_id, "module": module, "group_id": flow_id,
        "type_code": "WP", "seq": int(code.split("-", 1)[0]), "title": title, "status": "draft",
        "owner_id": owner["user_id"], "target_id": root["doc_id"],
        "file_path": paths.to_storage_relative(path, project_id),
    }, actor_user_id=owner["user_id"])


def plan_cards(plan: dict) -> list[dict]:
    """The cards of the work plan in plan order, as the sequence save reads them (``card_id``, ``key``, ``type``)."""
    from flowgate.flow.workplan.plan import card_order
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    row = documents.get_by_id(plan["doc_id"])
    body = wp.load_body(wp.plan_path_for_doc(row), project_id=row.get("project_id"), doc_id=row["doc_id"])
    return card_order.plan_cards(body)


def corrupt_plan(plan: dict) -> None:
    """Turn the plan's stored file into text that is not JSON."""
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    wp.plan_path_for_doc(documents.get_by_id(plan["doc_id"])).write_text("not json", encoding="utf-8")
