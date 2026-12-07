"""TR Self-check: refusals and reads of the TR-bound, draft, group and re-verification routes."""
import pytest

from testkit import seed
from testkit.seed import delivery_report

START = {"program": "python", "args": ["--version"]}


def code_of(response):
    return response.json()["error"]["code"]


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    assert anonymous_client.get("/api/v1/documents/d/self-check/runs").status_code == 401
    assert anonymous_client.post("/api/v1/documents/d/self-check/runs", json=START).status_code == 401
    assert anonymous_client.get("/api/v1/documents/d/self-check/runs/r1").status_code == 401
    assert anonymous_client.post("/api/v1/documents/d/self-check/runs/r1/cancel").status_code == 401
    assert anonymous_client.get("/api/v1/self-check/draft/runs").status_code == 401
    assert anonymous_client.post("/api/v1/self-check/draft/runs", json=START).status_code == 401
    assert anonymous_client.get("/api/v1/self-check/draft/runs/r1").status_code == 401
    assert anonymous_client.post("/api/v1/self-check/draft/runs/r1/cancel").status_code == 401
    assert anonymous_client.get("/api/v1/self-check/group/runs").status_code == 401
    assert anonymous_client.get("/api/v1/self-check/group/runs/r1").status_code == 401
    assert anonymous_client.post("/api/v1/self-check/recovery/runs/r1/reverify").status_code == 401


def test_a_report_without_runs_lists_none(client, tr):
    response = client.get(f"/api/v1/documents/{tr['doc_id']}/self-check/runs")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "runs": []}


@pytest.mark.parametrize("limit", [0, 101])
def test_a_list_limit_outside_the_range_is_a_validation_error(client, tr, limit):
    response = client.get(f"/api/v1/documents/{tr['doc_id']}/self-check/runs?limit={limit}")

    assert response.status_code == 422


def test_a_report_that_is_not_there_is_unavailable(client, flow, admin_user):
    note = seed.documents.create_document(flow, admin_user, type_code="N")

    missing = client.get("/api/v1/documents/flowgate.none.0001.0001-TR/self-check/runs")
    wrong_type = client.get(f"/api/v1/documents/{note['doc_id']}/self-check/runs")

    assert missing.status_code == 404
    assert wrong_type.status_code == 404


def test_an_unknown_run_is_not_found(client, tr):
    read = client.get(f"/api/v1/documents/{tr['doc_id']}/self-check/runs/missing")
    cancel = client.post(f"/api/v1/documents/{tr['doc_id']}/self-check/runs/missing/cancel")

    assert read.status_code == 404 and code_of(read) == "selfcheck_run_not_found"
    assert cancel.status_code == 404 and code_of(cancel) == "selfcheck_run_not_found"


def test_an_empty_baseline_run_id_is_a_validation_error(client, tr):
    assert client.get(f"/api/v1/documents/{tr['doc_id']}/self-check/runs/missing?baseline_run_id=").status_code == 422


@pytest.mark.parametrize("body, code", [
    ({"program": "python", "bogus": 1}, "selfcheck_invalid_request"),
    ({"args": ["--version"]}, "selfcheck_invalid_program"),
    ({"program": "bin/python"}, "selfcheck_invalid_program"),
    ({"program": "python", "timeout_seconds": 0}, "selfcheck_invalid_timeout"),
    ({"program": "python", "args": "--version"}, "selfcheck_invalid_args"),
    ({"program": "python", "args": ["--version", "&&", "ls"]}, "selfcheck_shell_operator"),
    ({"program": "python", "args": ["-c", "print(1)"]}, "selfcheck_inline_execution"),
    ({"program": "python", "parallel_share": 0}, "selfcheck_invalid_share"),
    ({"program": "python", "parallel_share": 65}, "selfcheck_invalid_share"),
    ({"program": "python", "parallel_share": "2"}, "selfcheck_invalid_share"),
])
def test_a_start_request_that_does_not_validate_is_refused(client, tr, body, code):
    response = client.post(f"/api/v1/documents/{tr['doc_id']}/self-check/runs", json=body)

    assert response.status_code == 422
    assert code_of(response) == code


def test_a_start_without_a_managed_worktree_is_refused(client, tr):
    response = client.post(f"/api/v1/documents/{tr['doc_id']}/self-check/runs", json=START)

    assert response.status_code == 409
    assert code_of(response) == "selfcheck_worktree_unavailable"


def test_a_start_in_a_project_with_self_check_off_is_refused(client, project, tr):
    delivery_report.disable_self_check(project)

    response = client.post(f"/api/v1/documents/{tr['doc_id']}/self-check/runs", json=START)

    assert response.status_code == 403
    assert code_of(response) == "selfcheck_disabled"


def test_a_start_body_that_is_not_an_object_is_a_validation_error(client, tr):
    assert client.post(f"/api/v1/documents/{tr['doc_id']}/self-check/runs", json=["python"]).status_code == 422


def test_a_user_without_a_project_role_is_refused(outsider_client, tr):
    base = f"/api/v1/documents/{tr['doc_id']}/self-check/runs"

    for response in (outsider_client.get(base), outsider_client.post(base, json=START),
                     outsider_client.get(base + "/r1"), outsider_client.post(base + "/r1/cancel")):
        assert response.status_code == 403


def test_a_token_of_the_report_reads_its_runs(api_client, worker_token, tr):
    response = api_client(token=worker_token(tr, "edit")).get(f"/api/v1/documents/{tr['doc_id']}/self-check/runs")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "runs": []}


def test_a_review_token_reads_but_does_not_start_or_cancel(api_client, worker_token, tr):
    client = api_client(token=worker_token(tr, "review"))
    base = f"/api/v1/documents/{tr['doc_id']}/self-check/runs"

    assert client.get(base).status_code == 200
    started = client.post(base, json=START)
    cancelled = client.post(base + "/r1/cancel")
    assert started.status_code == 403 and code_of(started) == "forbidden"
    assert cancelled.status_code == 403 and code_of(cancelled) == "forbidden"


def test_a_token_of_another_report_is_refused(api_client, worker_token, flow, admin_user, tr):
    other = delivery_report.create_tr(flow, admin_user, title="Other")

    response = api_client(token=worker_token(other, "edit")).get(f"/api/v1/documents/{tr['doc_id']}/self-check/runs")

    assert response.status_code == 403 and code_of(response) == "forbidden"


def test_group_runs_of_a_flow_without_runs_are_empty(client, flow):
    assert client.get(f"/api/v1/self-check/group/runs?group_id={flow['group_id']}").json() == {"ok": True, "runs": []}
    assert client.get(f"/api/v1/self-check/draft/runs?group_id={flow['group_id']}").json() == {"ok": True, "runs": []}


def test_group_and_draft_lists_need_the_group_for_a_user(client):
    group = client.get("/api/v1/self-check/group/runs")
    draft = client.get("/api/v1/self-check/draft/runs")

    assert group.status_code == 422 and code_of(group) == "selfcheck_invalid_request"
    assert draft.status_code == 422 and code_of(draft) == "selfcheck_invalid_request"


def test_group_and_draft_lists_of_an_unknown_group_are_not_found(client):
    group = client.get("/api/v1/self-check/group/runs?group_id=proj.none.9999")
    draft = client.get("/api/v1/self-check/draft/runs?group_id=proj.none.9999")

    assert group.status_code == 404
    assert draft.status_code == 404


def test_group_and_draft_lists_are_refused_to_a_user_without_a_project_role(outsider_client, flow):
    group = outsider_client.get(f"/api/v1/self-check/group/runs?group_id={flow['group_id']}")
    draft = outsider_client.get(f"/api/v1/self-check/draft/runs?group_id={flow['group_id']}")

    assert group.status_code == 403
    assert draft.status_code == 403


def test_a_token_of_the_group_lists_the_open_runs_of_its_group(api_client, worker_token, tr):
    response = api_client(token=worker_token(tr, "edit")).get("/api/v1/self-check/group/runs")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "runs": []}


def test_a_run_of_another_group_is_not_found_to_a_group_token(api_client, worker_token, project, admin_user, tr):
    elsewhere = seed.flows.create_flow(project)
    other_tr = delivery_report.create_tr(elsewhere, admin_user, title="Elsewhere")
    run = delivery_report.tr_run(elsewhere, other_tr, "running")

    response = api_client(token=worker_token(tr, "edit")).get(f"/api/v1/self-check/group/runs/{run['self_check_run_id']}")

    assert response.status_code == 404
    assert code_of(response) == "selfcheck_run_not_found"


def test_an_unknown_group_or_draft_run_is_not_found(client):
    group = client.get("/api/v1/self-check/group/runs/missing")
    read = client.get("/api/v1/self-check/draft/runs/missing")
    cancel = client.post("/api/v1/self-check/draft/runs/missing/cancel")

    assert group.status_code == 404
    assert read.status_code == 404
    assert cancel.status_code == 404


def test_a_console_user_cannot_start_a_draft_run(client):
    response = client.post("/api/v1/self-check/draft/runs", json=START)

    assert response.status_code == 403
    assert code_of(response) == "forbidden"


def test_a_token_that_is_not_a_new_report_owner_cannot_use_the_draft_routes(api_client, worker_token, tr):
    client = api_client(token=worker_token(tr, "edit"))

    for response in (client.get("/api/v1/self-check/draft/runs"), client.post("/api/v1/self-check/draft/runs", json=START),
                     client.get("/api/v1/self-check/draft/runs/r1"), client.post("/api/v1/self-check/draft/runs/r1/cancel")):
        assert response.status_code in (403, 404)


def test_reverify_of_an_unknown_run_is_not_found(client):
    response = client.post("/api/v1/self-check/recovery/runs/missing/reverify")

    assert response.status_code == 404


def test_reverify_is_not_open_to_a_worker_token(api_client, worker_token, tr):
    response = api_client(token=worker_token(tr, "edit")).post("/api/v1/self-check/recovery/runs/missing/reverify")

    assert response.status_code in (403, 404)
