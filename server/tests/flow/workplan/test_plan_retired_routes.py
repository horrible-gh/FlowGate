"""Retired work plan routes: ``POST /api/v1/documents/work-plan`` and ``POST /api/v1/documents/{doc_id}/work-plan/apply``
(``/apply/preview``) answer 410 ``work_plan_retired`` to a person who may use them (user JWT, document permissions)."""
import pytest

APPLY = {"instruction_mode": "auto_approved", "change_workflow": False, "workflow_tag": "x", "wp_revision_no": 0}


def retired_requests(plan):
    """``(label, path, body)`` of every retired route, aimed at ``plan``."""
    doc = plan["doc_id"]
    return [
        ("create", "/api/v1/documents/work-plan", {"parent_doc_id": plan["target_id"]}),
        ("apply", f"/api/v1/documents/{doc}/work-plan/apply", APPLY),
        ("preview", f"/api/v1/documents/{doc}/work-plan/apply/preview", {}),
    ]


def test_create_route_answers_410(client, plan):
    response = client.post("/api/v1/documents/work-plan", json={"parent_doc_id": plan["target_id"]})

    assert response.status_code == 410, response.text
    assert response.json() == {"ok": False, "code": "work_plan_retired", "message": response.json()["message"]}


def test_apply_route_answers_410(client, plan):
    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/apply", json=APPLY)

    assert response.status_code == 410, response.text
    assert response.json()["code"] == "work_plan_retired" and response.json()["ok"] is False


def test_apply_preview_route_answers_410(client, plan):
    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/apply/preview", json={})

    assert response.status_code == 410, response.text
    assert response.json()["code"] == "work_plan_retired" and response.json()["ok"] is False


@pytest.mark.parametrize("which", [0, 1, 2], ids=["create", "apply", "preview"])
def test_retired_route_refuses_an_anonymous_caller(api_client, plan, which):
    _label, path, body = retired_requests(plan)[which]

    response = api_client().post(path, json=body)

    assert response.status_code == 401


@pytest.mark.parametrize("which", [0, 1, 2], ids=["create", "apply", "preview"])
def test_retired_route_refuses_a_user_without_a_role(api_client, outsider, plan, which):
    _label, path, body = retired_requests(plan)[which]

    response = api_client(outsider).post(path, json=body)

    assert response.status_code == 403


@pytest.mark.parametrize("path_of,body", [
    (lambda plan: "/api/v1/documents/work-plan", {}),
    (lambda plan: f"/api/v1/documents/{plan['doc_id']}/work-plan/apply", {}),
    (lambda plan: f"/api/v1/documents/{plan['doc_id']}/work-plan/apply/preview", {"instruction_mode": 7}),
], ids=["create", "apply", "preview"])
def test_retired_route_refuses_a_malformed_body(client, plan, path_of, body):
    response = client.post(path_of(plan), json=body)

    assert response.status_code == 422, response.text
