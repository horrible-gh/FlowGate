"""Work plan suggestion limits: ``POST /api/v1/documents/{doc_id}/work-plan/suggest`` with no scope leaves out the locked
steps, and a proposed quantity is capped at the count maximum. The proposal is never saved."""
from testkit.seed import flow_workplan, flow_workplan_sequence as seq


def suggest(client, plan: dict, body: dict):
    return client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/suggest", json=body)


def test_suggest_without_a_scope_leaves_out_the_locked_result_step(client, flow, admin_user):
    plan = flow_workplan.create_plan(flow, admin_user, counts={"TS": 1})
    provider = flow_workplan.assign_type_provider(plan, admin_user, "TS")

    response = suggest(client, plan, {})

    assert response.status_code == 200, response.text
    assert response.json()["basis"] == "not_specified"
    assert [(s["key"], s["provider_id"]) for s in response.json()["suggested"]["steps"]] == [("TS#1", provider["id"])]
    assert flow_workplan.step(flow_workplan.read_body(plan), "TSR#1")["locked"] is True


def test_suggest_with_a_quantity_above_the_count_maximum_proposes_the_maximum(client, plan):
    seq.join_decided_order(client, plan, ("T",) * 21)
    scope = {"quantity_type_codes": ["T"], "step_keys": [], "provider_ids": []}

    response = suggest(client, plan, {"scope": scope})

    assert response.status_code == 200, response.text
    assert response.json()["suggested"]["quantities"] == {"T": 20}
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 0
