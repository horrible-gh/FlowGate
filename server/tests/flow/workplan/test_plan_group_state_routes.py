"""Work plan writes in a Flow that cannot be changed: a disposed Flow and an archived Flow refuse a save, a restore and an
attachment upload with 409 and leave the stored body and revision as they were; reading stays open."""
import copy

import pytest

from testkit.seed import flow_workplan

DISPOSED = "Modification not allowed: the group has been disposed."
ARCHIVED = {"code": "flow_archived", "message": "Restore the archived Flow before making changes."}


def noted(plan):
    body = copy.deepcopy(flow_workplan.read_body(plan))
    flow_workplan.step(body, "T#1")["note"] = "Use the staging data."
    return body


def saved_once(client, plan):
    """Save ``plan`` once (revision 1; revision 0 is kept as a restore point)."""
    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": noted(plan)})
    assert response.status_code == 200, response.text


def lock(how, flow, admin_user):
    """Put the Flow in the state ``how`` (``disposed`` or ``archived``); returns the refusal the writes get."""
    if how == "disposed":
        flow_workplan.dispose_flow(flow)
        return DISPOSED
    flow_workplan.archive_flow(flow, admin_user)
    return ARCHIVED


@pytest.mark.parametrize("how", ["disposed", "archived"])
def test_save_in_a_flow_that_cannot_be_changed_is_409_and_stores_nothing(client, flow, admin_user, plan, how):
    before = flow_workplan.read_body(plan)
    refusal = lock(how, flow, admin_user)

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": noted(plan)})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == refusal
    assert flow_workplan.read_body(plan) == before
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 0


@pytest.mark.parametrize("how", ["disposed", "archived"])
def test_restore_in_a_flow_that_cannot_be_changed_is_409_and_keeps_the_body(client, flow, admin_user, plan, how):
    saved_once(client, plan)
    refusal = lock(how, flow, admin_user)

    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/revisions/0/restore", json={"base_revision_no": 1})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == refusal
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["note"] == "Use the staging data."
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 1


@pytest.mark.parametrize("how", ["disposed", "archived"])
def test_upload_in_a_flow_that_cannot_be_changed_is_409(client, flow, admin_user, plan, how):
    refusal = lock(how, flow, admin_user)

    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/pre-instruction-attachments",
                           files={"file": ("notes.txt", b"hello", "text/plain")}, data={"step_key": "T#1"})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == refusal


def test_a_disposed_flow_still_lets_its_plan_be_read(client, flow, plan):
    flow_workplan.dispose_flow(flow)

    read = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan")
    journal = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan/applications")
    candidates = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/sequence-candidates", json={"mode": "append"})

    assert (read.status_code, journal.status_code, candidates.status_code) == (200, 200, 200)
    assert read.json()["body"] == flow_workplan.read_body(plan)
