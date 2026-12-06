"""Work plan sequence candidates: ``POST /api/v1/documents/{doc_id}/work-plan/sequence-candidates``
(user JWT, ``project.document.read``); the dialog branches on the ``error`` code of a refusal."""
import pytest

from testkit.seed import documents, flow_workflow


@pytest.mark.parametrize("mode", ["append", "replace_after"])
def test_candidates_of_a_plan_with_no_sequence_open_with_the_plan_rows(client, plan, mode):
    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/sequence-candidates", json={"mode": mode})

    assert response.status_code == 200, response.text
    view = response.json()
    assert view["wp_doc_id"] == plan["doc_id"] and view["mode"] == mode
    assert view["wp_revision_no"] == 0 and view["workflow_doc_id"] == plan["target_id"]
    assert view["blockers"] == [] and view["acknowledgement_required"] == []
    assert view["plan_step_count"] > 0 and len(view["rows"]) >= view["plan_step_count"]


def test_candidates_with_a_mode_that_is_not_known_list_the_allowed_ones(client, plan):
    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/sequence-candidates", json={"mode": "prepend"})

    assert response.status_code == 422, response.text
    assert response.json() == {"error": "invalid_mode", "allowed": ["append", "replace_after"], "received": "prepend"}


def test_candidates_without_a_mode_is_an_input_error(client, plan):
    assert client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/sequence-candidates", json={}).status_code == 422


def test_candidates_of_an_unknown_document_is_404(client, flow):
    doc_id = f"{flow['group_id']}.9999-WP"

    response = client.post(f"/api/v1/documents/{doc_id}/work-plan/sequence-candidates", json={"mode": "append"})

    assert response.status_code == 404


def test_candidates_of_a_document_that_is_not_a_work_plan_are_422_not_a_work_plan(client, flow, admin_user):
    root = documents.create_document(flow, admin_user, type_code="R")

    response = client.post(f"/api/v1/documents/{root['doc_id']}/work-plan/sequence-candidates", json={"mode": "append"})

    assert response.status_code == 422
    assert response.json() == {"error": "not_a_work_plan", "doc_id": root["doc_id"]}


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403)])
def test_candidates_refuse_who_may_not_read(api_client, outsider, plan, who, status):
    caller = api_client() if who == "anonymous" else api_client(outsider)

    assert caller.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/sequence-candidates", json={"mode": "append"}).status_code == status



def test_candidates_of_a_plan_whose_file_is_not_json_are_a_409_wp_unreadable(client, unreadable):
    response = client.post(f"/api/v1/documents/{unreadable['doc_id']}/work-plan/sequence-candidates", json={"mode": "append"})

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "wp_unreadable" and response.json()["reason"] == "not_json"


# ── a plan of a workflow whose order is already decided ──

def candidates(client, plan, mode):
    return client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/sequence-candidates", json={"mode": mode})


def decided_order(client, plan):
    """Decide the workflow of the plan's root with one instruction step T; returns the types of its stored rows."""
    decided = flow_workflow.decide(client, {"doc_id": plan["target_id"]}, ("T",))
    assert decided.status_code == 201, decided.text
    return stored_types(client, plan)


def stored_types(client, plan):
    rows = client.get(f"/api/v1/workflow/{plan['target_id']}/sequence").json()["sequence"]
    return [row["type"] for row in rows]


def test_candidates_of_append_keep_the_decided_rows_first_and_pour_the_plan_after_them(client, plan):
    existing = decided_order(client, plan)
    assert existing == ["T", "TR"]

    response = candidates(client, plan, "append")

    assert response.status_code == 200, response.text
    view = response.json()
    assert view["workflow_doc_id"] == plan["target_id"] and view["blockers"] == []
    change = view["row_count_change"]
    assert (change["before"], change["deleted"]) == (2, 0)
    assert change["after"] == len(view["rows"]) == 2 + change["added"] and change["added"] >= view["plan_step_count"] > 0
    assert [row["type"] for row in view["rows"][:2]] == existing
    assert [row["poured"] for row in view["rows"]] == [False, False] + [True] * change["added"]
    assert [row["origin"] for row in view["rows"][:2]] == ["manual", "auto"]
    assert all(row["status"] == "pending" for row in view["rows"][:2])
    notices = {notice["code"]: notice for notice in view["notifications"]}
    assert notices["type_overlap"]["types"] == ["T"] and notices["foreign_rows_before"]["count"] == 2


def test_candidates_of_replace_after_drop_the_decided_rows_that_follow_the_plan(client, plan):
    existing = decided_order(client, plan)

    response = candidates(client, plan, "replace_after")

    assert response.status_code == 200, response.text
    view = response.json()
    change = view["row_count_change"]
    assert (change["before"], change["deleted"]) == (len(existing), len(existing))
    assert change["after"] == change["added"] == len(view["rows"]) and all(row["poured"] for row in view["rows"])
    codes = {notice["code"] for notice in view["notifications"]}
    assert not codes & {"type_overlap", "foreign_rows_before", "notes_discarded"}
    assert view["blockers"] == [] and view["acknowledgement_required"] == []


def test_candidates_only_read_the_decided_order(client, plan):
    existing = decided_order(client, plan)
    before = client.get(f"/api/v1/workflow/{plan['target_id']}/sequence").json()

    assert candidates(client, plan, "replace_after").status_code == 200
    assert candidates(client, plan, "append").status_code == 200

    assert stored_types(client, plan) == existing
    assert client.get(f"/api/v1/workflow/{plan['target_id']}/sequence").json() == before


def test_candidates_are_open_to_a_viewer(api_client, viewer, plan):
    assert candidates(api_client(viewer), plan, "append").status_code == 200
