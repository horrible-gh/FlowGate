"""Work plan revision restore: ``POST /api/v1/documents/{doc_id}/work-plan/revisions/{revision_no}/restore``
(user JWT, ``project.document.update``)."""
import copy
import os

import pytest

from testkit.seed import documents, flow_workflow_locks, flow_workplan


@pytest.fixture
def saved_once(client, plan):
    """``plan`` after one save that put a note on its first T step (revision 1; revision 0 is kept as a restore point)."""
    body = copy.deepcopy(flow_workplan.read_body(plan))
    flow_workplan.step(body, "T#1")["note"] = "Use the staging data."
    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": body})
    assert response.status_code == 200, response.text
    return plan


def test_restore_brings_back_an_earlier_body_as_a_new_revision(client, saved_once):
    response = client.post(f"/api/v1/documents/{saved_once['doc_id']}/work-plan/revisions/0/restore", json={"base_revision_no": 1})

    assert response.status_code == 200, response.text
    view = response.json()
    assert view["revision_no"] == 2
    assert flow_workplan.step(view["body"], "T#1")["note"] is None
    assert flow_workplan.step(flow_workplan.read_body(saved_once), "T#1")["note"] is None


def test_restore_with_a_stale_base_revision_is_a_conflict(client, saved_once):
    response = client.post(f"/api/v1/documents/{saved_once['doc_id']}/work-plan/revisions/0/restore", json={"base_revision_no": 0})

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "wp_revision_conflict" and response.json()["current_revision_no"] == 1


def test_restore_of_a_revision_that_was_never_kept_is_404(client, saved_once):
    response = client.post(f"/api/v1/documents/{saved_once['doc_id']}/work-plan/revisions/99/restore", json={"base_revision_no": 1})

    assert response.status_code == 404, response.text


def test_restore_without_a_base_revision_is_an_input_error(client, saved_once):
    assert client.post(f"/api/v1/documents/{saved_once['doc_id']}/work-plan/revisions/0/restore", json={}).status_code == 422


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_restore_refuses_who_may_not_update(api_client, outsider, viewer, saved_once, who, status):
    caller = {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]

    response = caller.post(f"/api/v1/documents/{saved_once['doc_id']}/work-plan/revisions/0/restore", json={"base_revision_no": 1})

    assert response.status_code == status
    assert flow_workplan.step(flow_workplan.read_body(saved_once), "T#1")["note"] == "Use the staging data."


def test_restore_of_a_revision_whose_kept_file_is_not_a_plan_is_not_restorable(client, plan, storage_root):
    before = {path for path in storage_root.rglob("*") if path.is_file()}
    body = copy.deepcopy(flow_workplan.read_body(plan))
    flow_workplan.step(body, "T#1")["note"] = "Use the staging data."
    saved = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": body})
    assert saved.status_code == 200, saved.text
    kept = [path for path in storage_root.rglob("*")
            if path.is_file() and path not in before and '"steps"' in path.read_text(encoding="utf-8", errors="ignore")]
    assert kept, "the save kept no copy of revision 0"
    for path in kept:
        path.write_text("not json", encoding="utf-8")

    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/revisions/0/restore", json={"base_revision_no": 1})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_revision_not_restorable" and response.json()["reason"] == "not_json"
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["note"] == "Use the staging data."
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 1


def test_restore_of_a_plan_that_can_no_longer_be_edited_is_422_and_keeps_its_body(client, saved_once):
    flow_workplan.set_status(saved_once, "cancelled")

    response = client.post(f"/api/v1/documents/{saved_once['doc_id']}/work-plan/revisions/0/restore", json={"base_revision_no": 1})

    assert response.status_code == 422, response.text
    assert "status" in response.json()["detail"]
    assert flow_workplan.step(flow_workplan.read_body(saved_once), "T#1")["note"] == "Use the staging data."


def test_restore_that_would_change_the_instruction_choice_of_a_card_that_ran_is_not_restorable(client, plan, started_cards):
    noted = copy.deepcopy(flow_workplan.read_body(plan))
    flow_workplan.step(noted, "T#1")["note"] = "Use the staging data."
    first = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": noted})
    stored = first.json()["body"]
    omitted = copy.deepcopy(stored)
    flow_workplan.step(omitted, "T#1")["instruction_mode"] = "omit"
    second = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 1, "body": omitted})
    assert (first.status_code, second.status_code) == (200, 200)
    started_cards.add(flow_workplan.step(stored, "T#1")["card_id"])

    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/revisions/1/restore", json={"base_revision_no": 2})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_revision_not_restorable" and response.json()["reason"] == "instruction_mode_started"
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["instruction_mode"] == "omit"
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 2


def restore(client, plan, revision_no=0, base=1):
    return client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/revisions/{revision_no}/restore", json={"base_revision_no": base})


def assert_kept(client, plan):
    """The plan still holds the body of the save (note on its first T step) at revision 1."""
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["note"] == "Use the staging data."
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 1


def test_restore_of_a_revision_kept_twice_is_not_restorable_as_ambiguous(client, saved_once):
    (row,) = flow_workplan.revision_rows(saved_once, 0)
    flow_workplan.add_revision_row(saved_once, 0, row["backup_path"])

    response = restore(client, saved_once)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_revision_not_restorable" and response.json()["reason"] == "revision_ambiguous"
    assert_kept(client, saved_once)
    assert len(flow_workplan.revision_rows(saved_once, 0)) == 2


def test_restore_while_the_current_revision_is_kept_twice_is_not_restorable_as_ambiguous(client, saved_once):
    (row,) = flow_workplan.revision_rows(saved_once, 0)
    for _ in range(2):
        flow_workplan.add_revision_row(saved_once, 1, row["backup_path"])

    response = restore(client, saved_once)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_revision_not_restorable" and response.json()["reason"] == "revision_ambiguous"
    assert response.json()["message"] == "The current work plan revision is ambiguous."
    assert_kept(client, saved_once)


def test_restore_of_a_revision_whose_kept_file_is_gone_is_not_restorable_as_unavailable(client, saved_once):
    flow_workplan.revision_backup_file(saved_once, 0).unlink()

    response = restore(client, saved_once)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_revision_not_restorable" and response.json()["reason"] == "backup_unavailable"
    assert_kept(client, saved_once)


def test_restore_of_a_kept_file_that_another_file_still_links_is_not_restorable_as_unavailable(client, saved_once):
    kept = flow_workplan.revision_backup_file(saved_once, 0)
    os.link(kept, kept.with_name("linked-copy.json"))

    response = restore(client, saved_once)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_revision_not_restorable" and response.json()["reason"] == "backup_unavailable"
    assert_kept(client, saved_once)


def test_restore_of_a_revision_with_no_recorded_file_is_not_restorable_as_missing(client, saved_once):
    flow_workplan.set_revision_backup_path(saved_once, 0, "")

    response = restore(client, saved_once)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_revision_not_restorable" and response.json()["reason"] == "backup_path_missing"
    assert_kept(client, saved_once)


def test_restore_of_a_document_that_is_not_a_work_plan_is_422(client, flow, admin_user):
    root = documents.create_document(flow, admin_user, type_code="R")

    response = client.post(f"/api/v1/documents/{root['doc_id']}/work-plan/revisions/0/restore", json={"base_revision_no": 0})

    assert response.status_code == 422, response.text


def test_restore_of_an_unknown_document_is_404(client, flow):
    response = client.post(f"/api/v1/documents/{flow['group_id']}.9999-WP/work-plan/revisions/0/restore", json={"base_revision_no": 0})

    assert response.status_code == 404, response.text


def test_restore_while_an_ai_run_holds_the_flow_is_423_and_keeps_the_body(client, flow, saved_once):
    flow_workflow_locks.hold_flow(flow)

    response = restore(client, saved_once)

    assert response.status_code == 423, response.text
    assert "GROUP_AI_RUN_LOCKED" in response.text
    assert_kept(client, saved_once)
    assert client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release").status_code == 200
    assert restore(client, saved_once).status_code == 200
