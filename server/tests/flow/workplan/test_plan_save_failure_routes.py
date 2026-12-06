"""Work plan save that cannot finish: ``PUT /api/v1/documents/{doc_id}/work-plan`` answers 500 when the store cannot keep
the previous revision, answers 423 while an AI run holds the Flow, and refuses a changed instruction choice when the Graph
run facts cannot be judged or read.
Every refusal leaves the stored body, the revision and the kept recovery rows as they were."""
import copy

from testkit.seed import flow_workflow_locks, flow_workplan


def edited(plan, note="Use the staging data."):
    """The stored body of ``plan`` with ``note`` on its first T step."""
    body = copy.deepcopy(flow_workplan.read_body(plan))
    flow_workplan.step(body, "T#1")["note"] = note
    return body


def codes_of(response):
    return [e["code"] for e in response.json()["errors"]]


def saved_with_card_ids(client, plan):
    """Save ``plan`` once (its cards carry ids from then on). Returns the stored body at revision 1."""
    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan)})
    assert response.status_code == 200, response.text
    return response.json()["body"]


def revision_of(client, plan):
    return client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"]


def test_save_whose_revision_folder_is_blocked_is_refused_by_the_write_gate_and_stores_nothing(client, plan):
    before = flow_workplan.read_body(plan)
    blocker = flow_workplan.block_revision_folder(plan)

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan)})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "card_document_edit_required"
    assert flow_workplan.read_body(plan) == before
    assert revision_of(client, plan) == 0 and flow_workplan.revision_rows(plan, 0) == []
    blocker.unlink()
    again = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan)})
    assert again.status_code == 200 and again.json()["revision_no"] == 1


def test_save_whose_kept_revision_has_lost_its_file_is_500_with_the_snapshot_error(client, plan):
    before = flow_workplan.read_body(plan)
    flow_workplan.add_revision_row(plan, 0, "documents/none/revisions/gone.r0.json")

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan)})

    assert response.status_code == 500, response.text
    assert response.json()["detail"] == "revision snapshot path is missing or outside storage"
    assert flow_workplan.read_body(plan) == before
    assert revision_of(client, plan) == 0 and len(flow_workplan.revision_rows(plan, 0)) == 1


def test_save_of_a_revision_with_two_kept_rows_is_500_and_names_the_ambiguity(client, plan):
    before = flow_workplan.read_body(plan)
    for name in ("first", "second"):
        flow_workplan.add_revision_row(plan, 0, f"documents/none/revisions/{name}.r0.json")

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan)})

    assert response.status_code == 500, response.text
    assert response.json()["detail"] == f"multiple recovery sources for {plan['doc_id']} revision 0"
    assert flow_workplan.read_body(plan) == before
    assert revision_of(client, plan) == 0 and len(flow_workplan.revision_rows(plan, 0)) == 2


def test_save_changing_the_instruction_choice_of_a_card_whose_run_facts_cannot_be_judged_is_refused(client, plan, unjudged_cards):
    stored = saved_with_card_ids(client, plan)
    unjudged_cards.add(flow_workplan.step(stored, "T#1")["card_id"])
    changed = copy.deepcopy(stored)
    flow_workplan.step(changed, "T#1")["instruction_mode"] = "omit"

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 1, "body": changed})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_validation_failed" and codes_of(response) == ["instruction_mode_started"]
    assert response.json()["errors"][0]["key"] == "T#1"
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1").get("instruction_mode") is None
    assert revision_of(client, plan) == 1


def test_save_changing_an_instruction_choice_while_the_run_facts_cannot_be_read_keeps_the_choice(client, plan, unreadable_card_starts):
    stored = saved_with_card_ids(client, plan)
    changed = copy.deepcopy(stored)
    flow_workplan.step(changed, "T#1")["instruction_mode"] = "omit"

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 1, "body": changed})

    assert response.status_code == 422, response.text
    assert codes_of(response) == ["instruction_mode_started"] and response.json()["errors"][0]["key"] == "T#1"
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1").get("instruction_mode") is None
    assert revision_of(client, plan) == 1


def test_save_that_changes_no_instruction_choice_does_not_ask_the_run_facts(client, plan, unreadable_card_starts):
    stored = saved_with_card_ids(client, plan)
    renoted = copy.deepcopy(stored)
    flow_workplan.step(renoted, "T#2")["note"] = "Second pass."

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 1, "body": renoted})

    assert response.status_code == 200, response.text
    assert response.json()["revision_no"] == 2
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#2")["note"] == "Second pass."


def test_save_while_an_ai_run_holds_the_flow_is_423_and_stores_nothing(client, flow, plan):
    before = flow_workplan.read_body(plan)
    flow_workflow_locks.hold_flow(flow)

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan)})

    assert response.status_code == 423, response.text
    assert "GROUP_AI_RUN_LOCKED" in response.text
    assert flow_workplan.read_body(plan) == before
    assert revision_of(client, plan) == 0 and flow_workplan.revision_rows(plan, 0) == []
    assert client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release").status_code == 200
    again = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan)})
    assert again.status_code == 200, again.text
    assert again.json()["revision_no"] == 1
