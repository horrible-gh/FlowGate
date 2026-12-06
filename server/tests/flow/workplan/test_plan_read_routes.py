"""Work plan read routes: ``GET /api/v1/documents/{doc_id}/work-plan`` and ``.../work-plan/applications``
(user JWT, ``project.document.read``)."""
import copy

import pytest

from testkit.seed import documents, flow_workplan


def test_read_shows_the_stored_plan_with_its_derived_views(client, plan):
    response = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan")

    assert response.status_code == 200, response.text
    view = response.json()
    assert view["doc_id"] == plan["doc_id"] and view["doc_type"] == "WP"
    assert view["revision_no"] == 0 and view["editable"] is True and view["edit_locked_reason"] is None
    assert view["parent_doc_id"] == plan["target_id"]
    assert view["body"] == flow_workplan.read_body(plan)
    assert [s["key"] for s in view["body"]["steps"]] == ["N#1", "NR#1", "T#1", "TR#1", "T#2", "TR#2"]
    assert view["totals"]["steps"] == 6
    assert view["unassigned_step_count"] == 6
    assert view["last_application"] is None


def test_read_marks_a_plan_of_a_finished_workflow_as_locked_by_final_approval(client, flow, admin_user):
    plan = flow_workplan.create_plan(flow, admin_user, doc_review_status="wf_done")

    view = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()

    assert view["editable"] is False
    assert view["edit_locked_reason"] == "final_approved"


def test_read_marks_a_cancelled_plan_as_locked_by_status(client, flow, admin_user):
    plan = flow_workplan.create_plan(flow, admin_user, status="cancelled")

    view = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()

    assert view["editable"] is False
    assert view["edit_locked_reason"] == "status"


def test_read_of_a_plan_whose_file_is_not_json_is_a_409_with_the_raw_text(client, plan, storage_root):
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents as repository

    wp.plan_path_for_doc(repository.get_by_id(plan["doc_id"])).write_text("not json", encoding="utf-8")

    response = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan")

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "wp_unreadable"
    assert response.json()["reason"] == "not_json"
    assert response.json()["raw"] == "not json"


def test_read_refuses_an_anonymous_caller(api_client, plan):
    assert api_client().get(f"/api/v1/documents/{plan['doc_id']}/work-plan").status_code == 401


def test_read_refuses_a_user_without_a_role(api_client, outsider, plan):
    assert api_client(outsider).get(f"/api/v1/documents/{plan['doc_id']}/work-plan").status_code == 403


def test_read_is_open_to_a_viewer(api_client, viewer, plan):
    assert api_client(viewer).get(f"/api/v1/documents/{plan['doc_id']}/work-plan").status_code == 200


def test_read_of_an_unknown_document_is_404(client, flow):
    assert client.get(f"/api/v1/documents/{flow['group_id']}.9999-WP/work-plan").status_code == 404


def test_read_of_a_document_that_is_not_a_work_plan_is_422(client, flow, admin_user):
    root = documents.create_document(flow, admin_user, type_code="R")

    assert client.get(f"/api/v1/documents/{root['doc_id']}/work-plan").status_code == 422


def test_applications_of_a_plan_never_applied_are_empty(client, plan):
    response = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan/applications")

    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "total": 0, "items": [], "broken_lines": 0}


@pytest.mark.parametrize("who", ["anonymous", "outsider"])
def test_applications_refuse_who_may_not_read(api_client, outsider, plan, who):
    caller = api_client() if who == "anonymous" else api_client(outsider)

    response = caller.get(f"/api/v1/documents/{plan['doc_id']}/work-plan/applications")

    assert response.status_code == (401 if who == "anonymous" else 403)


def test_applications_of_an_unknown_document_is_404(client, flow):
    assert client.get(f"/api/v1/documents/{flow['group_id']}.9999-WP/work-plan/applications").status_code == 404


def test_applications_with_a_limit_that_is_not_a_number_is_422(client, plan):
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan/applications?limit=many").status_code == 422


# ── applications with a history ──

def applications(client, plan, query=""):
    return client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan/applications{query}")


def test_applications_of_a_plan_applied_before_list_the_newest_first(client, plan):
    for revision in (0, 1, 2):
        flow_workplan.record_application(plan, wp_revision_no=revision, workflow_changed=revision == 2)

    response = applications(client, plan)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["total"] == 3 and body["broken_lines"] == 0
    assert [row["wp_revision_no"] for row in body["items"]] == [2, 1, 0]
    assert body["items"][0]["workflow_changed"] is True and body["items"][1]["workflow_changed"] is False
    assert {"applied_at", "applied_by", "instruction_mode"} <= set(body["items"][0])


@pytest.mark.parametrize("query,expected", [("?limit=2", [2, 1]), ("?limit=0", [2]), ("?limit=-5", [2])])
def test_applications_limit_cuts_the_list_and_never_goes_below_one(client, plan, query, expected):
    for revision in (0, 1, 2):
        flow_workplan.record_application(plan, wp_revision_no=revision)

    response = applications(client, plan, query)

    assert response.status_code == 200, response.text
    assert response.json()["total"] == 3
    assert [row["wp_revision_no"] for row in response.json()["items"]] == expected


def test_applications_count_the_lines_of_the_journal_that_cannot_be_read(client, plan):
    flow_workplan.record_application(plan, wp_revision_no=0)
    flow_workplan.record_application(plan, wp_revision_no=1)
    with flow_workplan.application_journal(plan).open("a", encoding="utf-8") as journal:
        journal.write("not json\n[1, 2]\n\n")

    response = applications(client, plan)

    assert response.status_code == 200, response.text
    assert response.json()["total"] == 2 and response.json()["broken_lines"] == 2
    assert [row["wp_revision_no"] for row in response.json()["items"]] == [1, 0]


def test_applications_are_open_to_a_viewer(api_client, viewer, plan):
    flow_workplan.record_application(plan, wp_revision_no=0)

    response = applications(api_client(viewer), plan)

    assert response.status_code == 200 and response.json()["total"] == 1


def test_read_shows_the_last_application_of_a_plan_applied_before(client, plan):
    flow_workplan.record_application(plan, wp_revision_no=0)
    last = flow_workplan.record_application(plan, wp_revision_no=1, workflow_changed=True)

    view = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()

    assert view["last_application"] == last


# ── a plan that cannot be opened lists what can be restored ──

def saved_then_broken(client, plan):
    """Save ``plan`` once (revision 0 is kept), then turn its stored file into text that is not JSON."""
    body = copy.deepcopy(flow_workplan.read_body(plan))
    flow_workplan.step(body, "T#1")["note"] = "Use the staging data."
    saved = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": body})
    assert saved.status_code == 200, saved.text
    flow_workplan.break_plan_file(plan)


def spoil_kept_revision(plan, how):
    if how == "ambiguous":
        (row,) = flow_workplan.revision_rows(plan, 0)
        flow_workplan.add_revision_row(plan, 0, row["backup_path"])
    elif how == "gone":
        flow_workplan.revision_backup_file(plan, 0).unlink()
    elif how == "unrecorded":
        flow_workplan.set_revision_backup_path(plan, 0, "")


@pytest.mark.parametrize("how,restorable,reason", [
    ("intact", True, None), ("ambiguous", False, "revision_ambiguous"),
    ("gone", False, "backup_unavailable"), ("unrecorded", False, "backup_path_missing")])
def test_read_of_a_broken_plan_lists_one_restore_candidate_per_revision(client, plan, how, restorable, reason):
    saved_then_broken(client, plan)
    spoil_kept_revision(plan, how)

    response = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan")

    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == "wp_unreadable" and body["reason"] == "not_json" and body["revision_no"] == 1
    assert [(r["revision_no"], r["restorable"], r["restore_unavailable_reason"]) for r in body["revisions"]] == [
        (0, restorable, reason)]
    assert {"created_at", "created_by"} <= set(body["revisions"][0])


# ── cards that ran lock their instruction choice in the read view ──

def stored_card_ids(client, plan):
    """Save ``plan`` once so its cards carry ids; returns the stored body."""
    body = copy.deepcopy(flow_workplan.read_body(plan))
    flow_workplan.step(body, "T#1")["note"] = "Use the staging data."
    saved = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": body})
    assert saved.status_code == 200, saved.text
    return saved.json()["body"]


def started_flags(client, plan):
    view = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan")
    assert view.status_code == 200, view.text
    return {row["step_key"]: (row["card_id"], row["started"]) for row in view.json()["step_execution_status"]}


def test_read_marks_the_steps_of_a_card_that_ran_as_started(client, plan, started_cards):
    card = flow_workplan.step(stored_card_ids(client, plan), "T#1")["card_id"]
    started_cards.add(card)

    flags = started_flags(client, plan)

    assert flags["T#1"] == (card, True)
    assert flags["T#2"][1] is False and flags["N#1"][1] is False


def test_read_marks_a_card_whose_run_facts_cannot_be_judged_as_started(client, plan, unjudged_cards):
    card = flow_workplan.step(stored_card_ids(client, plan), "T#2")["card_id"]
    unjudged_cards.add(card)

    flags = started_flags(client, plan)

    assert flags["T#2"] == (card, True) and flags["T#1"][1] is False


def test_read_still_answers_when_the_run_facts_cannot_be_read(client, plan, unreadable_card_starts):
    body = copy.deepcopy(flow_workplan.read_body(plan))

    flags = started_flags(client, plan)

    assert set(flags) == {step["key"] for step in body["steps"]}
    assert not any(started for _card, started in flags.values())
