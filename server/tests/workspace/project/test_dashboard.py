"""Project dashboard, the notification feed and the AI overview of a project."""
from datetime import datetime

import pytest

from flowgate.account.identity.users import admin as user_admin
from flowgate.flow.workflow.pipeline import prompt_copy
from testkit import seed
from testkit.seed import ai_invoke as invoke_seed
from testkit.seed import workspace_project as workflows


def summary_of(client, project_id, **params):
    response = client.get(f"/api/v1/projects/{project_id}/dashboard/summary", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_dashboard_summary_lists_the_activity_and_the_active_workflow_of_the_project(client, admin_user, flow):
    requirement = seed.documents.create_document(flow, admin_user, type_code="R", title="Dashboard requirement")
    workflows.mark_workflow_in_progress(requirement)
    workflows.add_workflow_sequence(requirement, steps=("D", "T"))

    response = client.get(f"/api/v1/projects/{flow['project_id']}/dashboard/summary")

    body = response.json()
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert body["ok"] is True and body["project_id"] == flow["project_id"] and body["degraded_sections"] == []
    created = [item for item in body["recent_activities"]["items"] if item["activity_type"] == "document_created"]
    assert [item["document"]["doc_id"] for item in created] == [requirement["doc_id"]]
    assert created[0]["document"]["type_code"] == "R" and created[0]["document"]["title"] == "Dashboard requirement"
    assert created[0]["group"] == {"group_id": flow["group_id"], "title": flow["title"]}
    assert created[0]["navigation"] == {"kind": "document", "doc_id": requirement["doc_id"],
                                        "group_id": flow["group_id"]}
    assert body["recent_activities"]["total"] == len(body["recent_activities"]["items"]) >= 1
    active = body["active_workflows"]
    assert active["total"] == 1 and active["skipped"] == 0 and active["has_more"] is False
    assert active["items"][0]["group_id"] == flow["group_id"]
    assert active["items"][0]["requirement"] == {"doc_id": requirement["doc_id"], "title": "Dashboard requirement"}
    assert active["items"][0]["stage"] == {"state": "pending", "type_code": "D", "head_doc_id": None,
                                           "head_doc_title": None, "head_doc_review_status": None}
    assert active["items"][0]["progress"] == {"completed_steps": 0, "total_steps": 2, "percent": 0}
    assert active["items"][0]["navigation"]["doc_id"] == requirement["doc_id"]
    assert body["work_states"]["in_progress"] == 1


def test_dashboard_summary_counts_a_document_copied_in_both_ways_once(client, admin_user, flow):
    both, prompt_only, untouched = [seed.documents.create_document(flow, admin_user, type_code="N", title=title)
                                    for title in ("Both", "Prompt only", "Untouched")]
    before = summary_of(client, flow["project_id"])["work_states"]["copied"]

    copied = client.post("/api/v1/documents/mention-copy", json={"doc_id": both["doc_id"], "mention_kind": "first"})
    for document in (both, prompt_only):
        prompt_copy.build_prompt(doc_id=document["doc_id"], actor_user_id=admin_user["user_id"])

    assert copied.status_code == 200
    assert (before, summary_of(client, flow["project_id"])["work_states"]["copied"]) == (0, 2)


def stage_of_the_only_workflow(client, flow):
    items = summary_of(client, flow["project_id"])["active_workflows"]["items"]
    assert len(items) == 1
    return items[0]


def test_dashboard_summary_shows_a_finished_head_step_as_done(client, admin_user, flow):
    requirement = seed.documents.create_document(flow, admin_user, type_code="R", title="Done requirement")
    workflows.mark_workflow_in_progress(requirement)
    workflows.add_workflow_sequence(requirement, steps=("D", "T"))
    design = seed.documents.create_document(flow, admin_user, type_code="D", title="Finished design")
    workflows.record_step_result(requirement, 0, design)
    workflows.set_review_status(design, "wf_done")

    item = stage_of_the_only_workflow(client, flow)

    assert item["stage"] == {"state": "done", "type_code": "D", "head_doc_id": design["doc_id"],
                             "head_doc_title": "Finished design", "head_doc_review_status": "wf_done"}
    assert item["navigation"] == {"kind": "document", "doc_id": design["doc_id"], "group_id": flow["group_id"]}


def test_dashboard_summary_counts_approved_steps_in_the_progress(client, admin_user, flow):
    requirement = seed.documents.create_document(flow, admin_user, type_code="R")
    workflows.mark_workflow_in_progress(requirement)
    workflows.add_workflow_sequence(requirement, steps=("D", "T"))
    design = seed.documents.create_document(flow, admin_user, type_code="D")
    instruction = seed.documents.create_document(flow, admin_user, type_code="T", title="Running instruction")
    workflows.record_step_result(requirement, 0, design)
    workflows.set_review_status(design, "approved")
    workflows.record_step_result(requirement, 1, instruction)
    workflows.set_review_status(instruction, "wf_in_progress")

    item = stage_of_the_only_workflow(client, flow)

    assert item["progress"] == {"completed_steps": 1, "total_steps": 2, "percent": 50}
    assert item["stage"]["state"] == "in_progress" and item["stage"]["type_code"] == "T"
    assert item["stage"]["head_doc_id"] == instruction["doc_id"]


def test_dashboard_summary_reports_a_fully_approved_sequence_at_one_hundred_percent(client, admin_user, flow):
    requirement = seed.documents.create_document(flow, admin_user, type_code="R")
    workflows.mark_workflow_in_progress(requirement)
    workflows.add_workflow_sequence(requirement, steps=("D", "T"))
    for step, type_code in enumerate(("D", "T")):
        result = seed.documents.create_document(flow, admin_user, type_code=type_code)
        workflows.record_step_result(requirement, step, result)
        workflows.set_review_status(result, "approved")

    item = stage_of_the_only_workflow(client, flow)

    assert item["progress"] == {"completed_steps": 2, "total_steps": 2, "percent": 100}
    assert item["stage"] == {"state": "pending", "type_code": "AC", "head_doc_id": None,
                             "head_doc_title": None, "head_doc_review_status": None}
    assert item["navigation"] == {"kind": "document", "doc_id": requirement["doc_id"], "group_id": flow["group_id"]}


def test_dashboard_summary_activity_limit_pages_the_activity(client, admin_user, flow):
    for number in range(3):
        seed.documents.create_document(flow, admin_user, type_code="T", title=f"Instruction {number}")

    body = summary_of(client, flow["project_id"], activity_limit="2")

    assert body["recent_activities"]["limit"] == 2 and len(body["recent_activities"]["items"]) == 2
    assert body["recent_activities"]["total"] >= 3 and body["recent_activities"]["has_more"] is True


def test_dashboard_summary_leaves_out_a_workflow_whose_flow_was_discarded(client, admin_user, flow):
    requirement = seed.documents.create_document(flow, admin_user, type_code="R")
    workflows.mark_workflow_in_progress(requirement)
    workflows.add_workflow_sequence(requirement)
    assert summary_of(client, flow["project_id"])["active_workflows"]["total"] == 1

    seed.documents.create_document(flow, admin_user, type_code="DC", title="Flow discard")

    active = summary_of(client, flow["project_id"])["active_workflows"]
    assert active["total"] == 0 and active["items"] == []


def test_dashboard_summary_skips_a_malformed_workflow_and_keeps_the_healthy_one_and_the_activity(
        client, admin_user, project, flow):
    orphan = seed.documents.create_document(flow, admin_user, type_code="R", title="Orphan requirement")
    workflows.mark_workflow_in_progress(orphan)
    healthy_flow = seed.flows.create_flow(project)
    healthy = seed.documents.create_document(healthy_flow, admin_user, type_code="R", title="Healthy requirement")
    workflows.mark_workflow_in_progress(healthy)
    workflows.add_workflow_sequence(healthy, steps=("T",))

    body = summary_of(client, project["project_id"])

    assert body["active_workflows"]["total"] == 1 and body["active_workflows"]["skipped"] == 1
    assert [item["group_id"] for item in body["active_workflows"]["items"]] == [healthy_flow["group_id"]]
    assert {item["document"]["doc_id"] for item in body["recent_activities"]["items"]
            if item["activity_type"] == "document_created"} == {orphan["doc_id"], healthy["doc_id"]}


@pytest.mark.parametrize("params", [
    {"activity_limit": "0"},
    {"activity_limit": "51"},
    {"workflow_limit": "0"},
    {"workflow_limit": "many"},
])
def test_dashboard_summary_with_an_out_of_range_limit_is_refused(client, project, params):
    response = client.get(f"/api/v1/projects/{project['project_id']}/dashboard/summary", params=params)

    assert response.status_code == 400
    assert response.json()["ok"] is False and response.json()["http_status"] == 400


@pytest.mark.parametrize("project_id, status", [("ghost-project", 404), ("__SYSTEM__", 404), ("BAD ID", 404)])
def test_dashboard_summary_of_an_unusable_project_is_refused(client, project_id, status):
    response = client.get(f"/api/v1/projects/{project_id}/dashboard/summary")

    assert response.status_code == status


def test_dashboard_summary_is_refused_without_read_permission(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.get(f"/api/v1/projects/{project['project_id']}/dashboard/summary")

    assert response.status_code == 403


def test_dashboard_summary_without_credentials_is_refused(api_client, project):
    guest_client = api_client()

    response = guest_client.get(f"/api/v1/projects/{project['project_id']}/dashboard/summary")

    assert response.status_code == 401


def test_notification_feed_counts_unread_activity_and_seen_clears_it(client, admin_user, flow):
    document = seed.documents.create_document(flow, admin_user, type_code="T")
    pid = flow["project_id"]

    before = client.get(f"/api/v1/projects/{pid}/notifications")
    seen = client.post(f"/api/v1/projects/{pid}/notifications/seen")
    after = client.get(f"/api/v1/projects/{pid}/notifications")

    assert before.status_code == 200 and before.headers["cache-control"] == "no-store"
    assert before.json()["unread_count"] == 1 and before.json()["last_seen_at"] is None
    assert before.json()["badge_count"] == 1 + before.json()["open_questions"]["total"]
    assert before.json()["degraded_sections"] == []
    assert [item["document"]["doc_id"] for item in before.json()["recent_activities"]["items"]] == [document["doc_id"]]
    assert seen.status_code == 200
    assert seen.json()["ok"] is True and seen.json()["project_id"] == pid and seen.json()["unread_count"] == 0
    assert seen.json()["last_seen_at"]
    assert after.status_code == 200 and after.json()["unread_count"] == 0
    assert datetime.fromisoformat(after.json()["last_seen_at"]) == datetime.fromisoformat(seen.json()["last_seen_at"])
    assert len(after.json()["recent_activities"]["items"]) == 1


@pytest.mark.parametrize("limit", ["0", "51", "many"])
def test_notification_feed_with_an_out_of_range_limit_is_refused(client, project, limit):
    response = client.get(f"/api/v1/projects/{project['project_id']}/notifications", params={"limit": limit})

    assert response.status_code == 400


def test_notification_routes_of_a_missing_project_are_not_found(client):
    feed = client.get("/api/v1/projects/ghost-project/notifications")
    seen = client.post("/api/v1/projects/ghost-project/notifications/seen")

    assert [feed.status_code, seen.status_code] == [404, 404]


def test_notification_routes_are_refused_without_read_permission(api_client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]

    feed = outsider_client.get(f"/api/v1/projects/{pid}/notifications")
    seen = outsider_client.post(f"/api/v1/projects/{pid}/notifications/seen")

    assert [feed.status_code, seen.status_code] == [403, 403]


def test_notification_routes_without_credentials_are_refused(api_client, project):
    guest_client = api_client()
    pid = project["project_id"]

    feed = guest_client.get(f"/api/v1/projects/{pid}/notifications")
    seen = guest_client.post(f"/api/v1/projects/{pid}/notifications/seen")

    assert [feed.status_code, seen.status_code] == [401, 401]


@pytest.fixture
def other_project(admin_user):
    return seed.projects.create_project(admin_user)


def finished_run_in(project, author, started_by, **fields):
    """A finished run of ``started_by`` on a new document of ``project``."""
    document = seed.documents.create_document(seed.flows.create_flow(project), author, type_code="T",
                                              title=f"Work of {project['project_id']}")
    return invoke_seed.finished_run(document, started_by, **fields)


def test_account_notifications_list_the_callers_finished_runs_of_every_project(client, admin_user, project,
                                                                               other_project):
    older = finished_run_in(project, admin_user, admin_user, finished_at="2026-12-01T01:00:00+00:00")
    newer = finished_run_in(other_project, admin_user, admin_user, finished_at="2026-12-02T01:00:00+00:00")

    response = client.get("/api/v1/notifications")
    first = client.get("/api/v1/notifications", params={"limit": "1"}).json()["ai_invoke_runs"]

    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"ok", "generated_at", "ai_invoke_runs", "degraded_sections"}
    assert body["ok"] is True and body["degraded_sections"] == []
    page = body["ai_invoke_runs"]
    assert (page["limit"], page["total"], page["has_more"]) == (50, 2, False)
    assert [(item["run_id"], item["project_id"], item["project_name"]) for item in page["items"]] == [
        (newer["run_id"], other_project["project_id"], other_project["project_name"]),
        (older["run_id"], project["project_id"], project["project_name"])]
    assert page["items"][1]["doc_title"] == f"Work of {project['project_id']}"
    assert page["items"][1]["succeeded"] is True
    assert [item["run_id"] for item in first["items"]] == [newer["run_id"]]
    assert (first["limit"], first["total"], first["has_more"]) == (1, 2, True)


def test_account_notifications_leave_out_the_runs_of_others_even_for_an_administrator(api_client, client, admin_user,
                                                                                      project):
    worker = seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])
    run = finished_run_in(project, admin_user, worker)

    admin = client.get("/api/v1/notifications").json()["ai_invoke_runs"]
    own = api_client(worker).get("/api/v1/notifications").json()["ai_invoke_runs"]

    assert (admin["total"], admin["items"]) == (0, [])
    assert own["total"] == 1 and [item["run_id"] for item in own["items"]] == [run["run_id"]]


def test_account_notifications_leave_out_a_project_the_caller_may_no_longer_read(api_client, admin_user, project,
                                                                                 other_project):
    worker = seed.users.create_user(project_roles=[
        {"project_id": row["project_id"], "role_id": "role_worker"} for row in (project, other_project)])
    kept = finished_run_in(project, admin_user, worker)
    finished_run_in(other_project, admin_user, worker)
    worker_client = api_client(worker)
    before = worker_client.get("/api/v1/notifications").json()["ai_invoke_runs"]

    user_admin.revoke_project_role(worker["user_id"], other_project["project_id"])
    after = worker_client.get("/api/v1/notifications")

    assert before["total"] == 2
    page = after.json()["ai_invoke_runs"]
    assert after.status_code == 200 and page["total"] == 1
    assert [item["run_id"] for item in page["items"]] == [kept["run_id"]]
    assert other_project["project_id"] not in {item["project_id"] for item in page["items"]}


def test_account_notifications_without_credentials_are_refused(api_client):
    response = api_client().get("/api/v1/notifications")

    assert response.status_code == 401


@pytest.mark.parametrize("limit", ["0", "51", "many"])
def test_account_notifications_with_an_out_of_range_limit_are_refused(client, limit):
    response = client.get("/api/v1/notifications", params={"limit": limit})

    assert response.status_code == 400
    assert response.json()["ok"] is False


def test_ai_overview_lists_its_three_sections(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/ai-overview")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"connections", "evaluation", "ai_groups", "errors"}
    assert body["errors"] == []
    connections = body["connections"]
    assert {"source", "total", "usable", "default_provider_id", "items"} <= set(connections)
    assert connections["total"] == len(connections["items"]) and 0 <= connections["usable"] <= connections["total"]
    assert all({"id", "name", "exec_type", "kind", "enabled", "usable"} <= set(item) for item in connections["items"])
    assert isinstance(body["evaluation"], dict)
    groups = body["ai_groups"]
    assert {"total", "attention", "items"} <= set(groups) and groups["total"] == len(groups["items"])
    assert 0 <= groups["attention"] <= groups["total"]


@pytest.mark.parametrize("section", ["evaluation", "ai_groups"])
def test_ai_overview_names_a_failed_section_and_still_serves_the_others(client, project, failing_ai_overview_section,
                                                                        section):
    failing_ai_overview_section(section)

    response = client.get(f"/api/v1/projects/{project['project_id']}/ai-overview")

    body = response.json()
    assert response.status_code == 200
    assert body["errors"] == [{"section": section, "code": "overview_section_failed"}]
    assert body[section] is None
    assert all(body[other] is not None for other in ("connections", "evaluation", "ai_groups") if other != section)


def test_ai_overview_of_a_missing_project_names_the_project_not_found_code(client):
    response = client.get("/api/v1/projects/ghost-project/ai-overview")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "project_not_found"


def test_ai_execution_policy_reports_the_default_ceiling_and_the_fixed_bounds(client, project):
    default = client.get("/api/v1/me/ai-preferences").json()["repeat_count_default"]

    response = client.get(f"/api/v1/projects/{project['project_id']}/ai-execution-policy")

    assert response.status_code == 200
    assert response.json() == {"repeat_count_max": default, "repeat_count_min": 1, "repeat_count_hard_max": 30}


def test_ai_execution_policy_applies_the_personal_ceiling_of_the_reader(client, project):
    saved = client.patch("/api/v1/me/ai-preferences", json={"repeat_count_max": 7})

    response = client.get(f"/api/v1/projects/{project['project_id']}/ai-execution-policy")

    assert saved.status_code == 200 and saved.json()["repeat_count_max_effective"] == 7
    assert response.json() == {"repeat_count_max": 7, "repeat_count_min": 1, "repeat_count_hard_max": 30}


def test_ai_routes_are_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]

    overview = outsider_client.get(f"/api/v1/projects/{pid}/ai-overview")
    policy = outsider_client.get(f"/api/v1/projects/{pid}/ai-execution-policy")

    assert [overview.status_code, policy.status_code] == [403, 403]
