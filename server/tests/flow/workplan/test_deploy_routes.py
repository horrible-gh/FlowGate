"""Work plan deploy routes: ``GET /api/v1/documents/{doc_id}/work-plan/deploy`` (flow read access) and
``POST .../deploy/preview`` / ``POST .../deploy`` (flow write access). Deploying a plan is retired: status says so and
the two POSTs answer 410 ``work_plan_retired`` after they have checked the request and the caller."""
import pytest

from testkit.seed import documents, flow_workplan


def deploy_path(plan, tail=""):
    return f"/api/v1/documents/{plan['doc_id']}/work-plan/deploy{tail}"


def test_status_says_the_plan_cannot_be_deployed_any_more(client, plan):
    response = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan/deploy")

    assert response.status_code == 200, response.text
    status = response.json()
    assert status["ok"] is True and status["doc_id"] == plan["doc_id"] and status["flow_id"] == plan["group_id"]
    assert status["deployable"] is False and status["reason"] == "work_plan_retired"
    assert status["modes"] == {"first": False, "add": False, "cleanup": False}
    assert (status["deployed_count"], status["target_count"], status["cards"]) == (0, 0, [])


def test_status_counts_the_cards_already_deployed_from_the_plan(client, flow, admin_user, plan):
    flow_workplan.link_card(flow, admin_user, plan)

    status = client.get(deploy_path(plan)).json()

    assert status["deployed_count"] == 1 and status["wp_node_key"] is None
    assert status["ownership"] == "graph"
    assert status["deployable"] is False and status["reason"] == "work_plan_retired"
    assert status["modes"] == {"first": False, "add": False, "cleanup": False}
    assert (status["target_count"], status["missing_count"], status["orphan_count"], status["mismatch_count"]) == (0, 0, 0, 0)
    assert status["cards"] == []


def test_status_is_open_to_a_viewer(api_client, viewer, plan):
    assert api_client(viewer).get(deploy_path(plan)).status_code == 200


def test_preview_answers_410(client, plan):
    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/deploy/preview",
                           json={"mode": "first", "wp_revision_no": 0})

    assert response.status_code == 410, response.text
    assert response.json()["code"] == "work_plan_retired" and response.json()["doc_id"] == plan["doc_id"]


def test_execution_answers_410(client, plan):
    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/deploy", json={"mode": "first"})

    assert response.status_code == 410, response.text
    assert response.json()["code"] == "work_plan_retired" and response.json()["doc_id"] == plan["doc_id"]


@pytest.mark.parametrize("tail", ["/preview", ""], ids=["preview", "execute"])
def test_deploy_names_each_field_it_does_not_take(client, plan, tail):
    response = client.post(deploy_path(plan, tail), json={"bogus": 1, "wp_revision_no": -1})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_request"
    assert response.json()["errors"] == [{"field": "bogus", "reason": "unknown_field"},
                                         {"field": "wp_revision_no", "reason": "not_a_non_negative_integer"}]


@pytest.mark.parametrize("tail", ["/preview", ""], ids=["preview", "execute"])
def test_deploy_with_a_body_that_is_not_an_object_is_invalid(client, plan, tail):
    response = client.post(deploy_path(plan, tail), json=[1])

    assert response.status_code == 422
    assert response.json()["errors"] == [{"field": "body", "reason": "not_an_object"}]


def test_execution_names_the_other_fields_it_checks(client, plan):
    body = {"mode": "add", "plan_digest": 5, "remove_node_keys": "T#1", "draft_version": True}

    response = client.post(deploy_path(plan), json=body)

    assert response.status_code == 422, response.text
    assert {(e["field"], e["reason"]) for e in response.json()["errors"]} == {
        ("plan_digest", "not_a_text"), ("remove_node_keys", "not_a_list_of_keys"),
        ("draft_version", "not_a_non_negative_integer")}


@pytest.mark.parametrize("tail", ["/preview", ""], ids=["preview", "execute"])
def test_deploy_refuses_a_viewer_who_may_not_write_the_flow(api_client, viewer, plan, tail):
    response = api_client(viewer).post(deploy_path(plan, tail), json={"mode": "first", "wp_revision_no": 0})

    assert response.status_code == 403
    assert response.json()["code"] == "flow_access_denied" and response.json()["required"] == "write"


@pytest.mark.parametrize("method,tail", [("get", ""), ("post", "/preview"), ("post", "")])
def test_deploy_refuses_an_anonymous_caller(api_client, plan, method, tail):
    response = getattr(api_client(), method)(deploy_path(plan, tail), **({"json": {}} if method == "post" else {}))

    assert response.status_code == 401


@pytest.mark.parametrize("method,tail", [("get", ""), ("post", "/preview"), ("post", "")])
def test_deploy_refuses_a_user_without_a_role(api_client, outsider, plan, method, tail):
    response = getattr(api_client(outsider), method)(deploy_path(plan, tail),
                                                      **({"json": {}} if method == "post" else {}))

    assert response.status_code == 403


def test_deploy_of_an_unknown_document_is_404(client, flow):
    assert client.get(f"/api/v1/documents/{flow['group_id']}.9999-WP/work-plan/deploy").status_code == 404


def test_deploy_of_a_document_that_is_not_a_work_plan_is_422(client, flow, admin_user):
    root = documents.create_document(flow, admin_user, type_code="R")

    response = client.get(f"/api/v1/documents/{root['doc_id']}/work-plan/deploy")

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "not_a_work_plan"

