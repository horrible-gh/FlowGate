"""Setups of the flow/workplan sequence and suggestion contract tests: the decided order of a plan's Flow, a started row
of a plan, and the sequence-candidates request.

    from testkit.seed import flow_workplan_sequence
    flow_workplan_sequence.decided_order(client, plan)     # the plan's root decided with one instruction step
"""
import json

from testkit.seed import flow_workflow, workspace_project


def candidates(client, plan: dict, mode: str):
    """The sequence-candidates response of ``plan`` for ``mode``."""
    return client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/sequence-candidates", json={"mode": mode})


def decided_order(client, plan: dict, types=("T",)):
    """Decide the workflow of the plan's root with ``types``; the decided rows become the root's sequence."""
    decided = flow_workflow.decide(client, {"doc_id": plan["target_id"]}, types)
    assert decided.status_code == 201, decided.text
    return decided


def join_decided_order(client, plan: dict, types) -> None:
    """Decide the workflow with ``types`` and make the plan the result of its first step, so the plan is a member of
    that order."""
    root = {"doc_id": plan["target_id"]}
    decided = flow_workflow.decide(client, root, types)
    assert decided.status_code == 201, decided.text
    workspace_project.record_step_result(root, 0, plan)


def edit_sequence(client, plan: dict, items: list, **extra):
    """Replace the sequence of the plan's root with ``items``."""
    return client.patch("/api/v1/workflow/sequence", json={"doc_id": plan["target_id"], "items": items, **extra})


def set_step_provider(plan: dict, key: str, provider_id: str) -> None:
    """Write ``provider_id`` into the stored body of ``plan`` on the step ``key``. The body is written directly, the
    way a save leaves it; reads validate it without the provider scope check."""
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    path = wp.plan_path_for_doc(documents.get_by_id(plan["doc_id"]))
    body = json.loads(path.read_text(encoding="utf-8"))
    next(step for step in body["steps"] if step["key"] == key)["provider_id"] = provider_id
    path.write_text(wp.dumps(body), encoding="utf-8")


def start_poured_row(client, flow: dict, admin_user: dict, plan: dict, card_id: str) -> None:
    """Replace the sequence with one T row of ``plan`` that serves ``card_id`` and start it: a result document fills
    the row, so the row is protected."""
    row = {"type": "T", "label": "Build", "source_doc_id": plan["doc_id"],
           "source_wp_card_id": card_id, "source_revision_no": 0}
    assert edit_sequence(client, plan, [row]).status_code == 200
    stray = flow_workflow.filed_document(flow, admin_user, type_code="T")
    assert client.post(f"/api/v1/documents/{stray['doc_id']}/workflow/recover", json={}).status_code == 200
