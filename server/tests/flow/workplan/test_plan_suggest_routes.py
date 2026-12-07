"""Work plan suggestion: ``POST /api/v1/documents/{doc_id}/work-plan/suggest`` (user JWT, ``project.document.read``);
the proposal is never saved."""
import pytest

from testkit.seed import documents, flow_workflow, flow_workplan, workspace_project


def test_suggest_without_a_scope_proposes_nothing_when_no_provider_is_set_for_a_type(client, plan):
    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json={})

    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "suggested": {"steps": []}, "basis": "not_specified"}


def test_suggest_with_a_scope_echoes_it(client, plan):
    scope = {"quantity_type_codes": ["N"], "step_keys": ["T#1"], "provider_ids": []}

    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json={"scope": scope})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["basis"] == "project_type_provider_map" and body["suggested"]["steps"] == []
    assert body["scope_echo"] == scope


def test_suggest_proposes_the_assigned_provider_without_saving_it(client, plan, admin_user):
    provider = flow_workplan.assign_type_provider(plan, admin_user, "T")
    before = flow_workplan.read_body(plan)
    scope = {"quantity_type_codes": ["T"], "step_keys": ["T#1"], "provider_ids": [provider["id"]]}

    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json={"scope": scope})

    assert response.status_code == 200, response.text
    proposed = response.json()["suggested"]["steps"]
    assert [(s["key"], s["provider_id"]) for s in proposed] == [("T#1", provider["id"])]
    assert flow_workplan.read_body(plan) == before
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["provider_id"] is None
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 0


def test_suggest_with_a_scope_naming_an_unknown_item_lists_it(client, plan):
    scope = {"quantity_type_codes": ["DB"], "step_keys": ["T#9"], "provider_ids": ["aip_missing"]}

    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json={"scope": scope})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_scope_invalid"
    assert response.json()["invalid"] == ["DB", "T#9", "aip_missing"]


def test_suggest_from_a_stale_revision_is_a_conflict(client, plan):
    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json={"base_revision_no": 3})

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "wp_revision_conflict" and response.json()["current_revision_no"] == 0


def test_suggest_with_a_scope_that_is_not_an_object_is_an_input_error(client, plan):
    assert client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json={"scope": ["T#1"]}).status_code == 422


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403)])
def test_suggest_refuses_who_may_not_read(api_client, outsider, plan, who, status):
    caller = api_client() if who == "anonymous" else api_client(outsider)

    assert caller.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json={}).status_code == status


def test_suggest_of_an_unknown_document_is_404(client, flow):
    assert client.post(f"/api/v1/documents/{flow['group_id']}.9999-WP/work-plan/suggest", json={}).status_code == 404


def test_suggest_of_a_document_that_is_not_a_work_plan_is_422(client, flow, admin_user):
    root = documents.create_document(flow, admin_user, type_code="R")

    assert client.post(f"/api/v1/documents/{root['doc_id']}/work-plan/suggest", json={}).status_code == 422



def test_suggest_for_a_plan_whose_file_is_not_json_is_a_409_wp_unreadable(client, unreadable):
    response = client.post(f"/api/v1/documents/{unreadable['doc_id']}/work-plan/suggest", json={})

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "wp_unreadable" and response.json()["reason"] == "not_json"


def join_decided_order(client, plan, types):
    """Decide the workflow of the plan's root with ``types`` and make the plan the result of its first step, so the plan
    is a member of that order (the suggestion reads the quantities from the order its document belongs to)."""
    root = {"doc_id": plan["target_id"]}
    decided = flow_workflow.decide(client, root, types)
    assert decided.status_code == 201, decided.text
    workspace_project.record_step_result(root, 0, plan)


def test_suggest_with_a_quantity_scope_proposes_the_counts_of_the_decided_order(client, plan):
    join_decided_order(client, plan, ("T", "T"))
    scope = {"quantity_type_codes": ["N", "T"], "step_keys": [], "provider_ids": []}

    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json={"scope": scope})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["suggested"]["quantities"] == {"T": 2}
    assert body["suggested"]["steps"] == [] and body["scope_echo"] == scope
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 0


def test_suggest_with_a_quantity_scope_of_a_plan_outside_any_order_proposes_no_quantity(client, plan):
    scope = {"quantity_type_codes": ["T"], "step_keys": [], "provider_ids": []}

    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json={"scope": scope})

    assert response.status_code == 200, response.text
    assert response.json()["suggested"]["quantities"] == {}


def test_suggest_with_a_scope_naming_a_locked_step_lists_it(client, flow, admin_user):
    plan = flow_workplan.create_plan(flow, admin_user, counts={"TS": 1})
    assert flow_workplan.step(flow_workplan.read_body(plan), "TSR#1")["locked"] is True
    scope = {"quantity_type_codes": [], "step_keys": ["TS#1", "TSR#1"], "provider_ids": []}

    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json={"scope": scope})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_scope_invalid" and response.json()["invalid"] == ["TSR#1"]
