"""Self-check of a TR(new) worker before its report exists: the owner starts, reads, lists and cancels its runs."""
import pytest

from testkit.seed import delivery_report

START = {"program": "python", "args": ["--version"], "timeout_seconds": 30}
DRAFT = "/api/v1/self-check/draft/runs"


def code_of(response):
    return response.json()["error"]["code"]


@pytest.fixture
def owner(api_client, draft_token, worktree_root):
    """A client signed in with the draft owner's bearer, on a Flow with a managed worktree."""
    return api_client(token=draft_token)


@pytest.fixture
def queued(owner):
    """The run the owner started."""
    response = owner.post(DRAFT, json=START)
    assert response.status_code == 202, response.json()
    return response.json()


def test_the_owner_starts_a_run_that_waits_in_the_queue(owner):
    response = owner.post(DRAFT, json=START)

    assert response.status_code == 202, response.json()
    body = response.json()
    assert body["ok"] is True and body["self_check_run_id"] and body["status"] == "queued"
    assert body["program"] == "python" and body["args"] == ["--version"] and body["timeout_seconds"] == 30
    assert body["queue"]["position"] == 1


def test_the_owner_lists_and_reads_its_run(owner, queued):
    run_id = queued["self_check_run_id"]

    listed = owner.get(DRAFT)
    read = owner.get(f"{DRAFT}/{run_id}")
    compared = owner.get(f"{DRAFT}/{run_id}?baseline_run_id={run_id}")

    assert [run["self_check_run_id"] for run in listed.json()["runs"]] == [run_id]
    assert read.status_code == 200 and read.json()["self_check_run_id"] == run_id and read.json()["status"] == "queued"
    assert compared.status_code == 200 and compared.json()["baseline_comparison"]["baseline_run_id"] == run_id


def test_the_owner_cancels_a_waiting_run_and_a_repeat_changes_nothing(owner, queued):
    run_id = queued["self_check_run_id"]

    first = owner.post(f"{DRAFT}/{run_id}/cancel")
    again = owner.post(f"{DRAFT}/{run_id}/cancel")

    assert first.status_code == 200
    assert first.json()["status"] == "cancelled"
    assert first.json()["cancel"] == {"accepted": True, "stopped": True, "state": "stopped", "reason": None}
    assert again.status_code == 200
    assert again.json()["status"] == "cancelled" and again.json()["cancel"]["state"] == "not_active"
    assert owner.get(f"{DRAFT}/{run_id}").json()["status"] == "cancelled"


def test_a_new_request_replaces_the_one_still_waiting(owner, queued):
    second = owner.post(DRAFT, json=START)

    assert second.status_code == 202
    assert owner.get(f"{DRAFT}/{queued['self_check_run_id']}").json()["status"] == "cancelled"
    assert owner.get(f"{DRAFT}/{second.json()['self_check_run_id']}").json()["status"] == "queued"


def test_the_group_of_the_owner_sees_the_waiting_run(owner, queued):
    run_id = queued["self_check_run_id"]

    listed = owner.get("/api/v1/self-check/group/runs")
    read = owner.get(f"/api/v1/self-check/group/runs/{run_id}")

    assert [run["self_check_run_id"] for run in listed.json()["runs"]] == [run_id]
    assert read.status_code == 200 and read.json()["self_check_run_id"] == run_id


def test_a_console_user_lists_reads_and_cancels_the_draft_run(client, flow, queued):
    run_id = queued["self_check_run_id"]

    listed = client.get(f"{DRAFT}?group_id={flow['group_id']}")
    read = client.get(f"{DRAFT}/{run_id}")
    cancelled = client.post(f"{DRAFT}/{run_id}/cancel")

    assert [run["self_check_run_id"] for run in listed.json()["runs"]] == [run_id]
    assert read.status_code == 200 and read.json()["self_check_run_id"] == run_id
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"


def test_a_user_without_a_project_role_cannot_read_or_cancel_a_draft_run(outsider_client, queued):
    run_id = queued["self_check_run_id"]

    assert outsider_client.get(f"{DRAFT}/{run_id}").status_code == 403
    assert outsider_client.post(f"{DRAFT}/{run_id}/cancel").status_code == 403


def test_a_run_of_another_owner_is_not_found_to_a_token(api_client, owner, queued, flow, admin_user):
    stranger = api_client(token=delivery_report.draft_owner(flow, admin_user)["raw_token"])

    assert stranger.get(f"{DRAFT}/{queued['self_check_run_id']}").status_code == 404
    assert stranger.post(f"{DRAFT}/{queued['self_check_run_id']}/cancel").status_code == 404
    assert stranger.get(DRAFT).json() == {"ok": True, "runs": []}


@pytest.mark.parametrize("body, code", [
    ({"program": "python", "bogus": 1}, "selfcheck_invalid_request"),
    ({"args": ["--version"]}, "selfcheck_invalid_program"),
    ({"program": "python", "timeout_seconds": 0}, "selfcheck_invalid_timeout"),
    ({"program": "python", "args": ["--version", "&&", "ls"]}, "selfcheck_shell_operator"),
    ({"program": "python", "args": ["-c", "print(1)"]}, "selfcheck_inline_execution"),
    ({"program": "python", "parallel_share": 0}, "selfcheck_invalid_share"),
    ({"program": "python", "parallel_share": 65}, "selfcheck_invalid_share"),
])
def test_a_draft_request_that_does_not_validate_is_refused(api_client, draft_token, body, code):
    response = api_client(token=draft_token).post(DRAFT, json=body)

    assert response.status_code == 422
    assert code_of(response) == code


@pytest.mark.parametrize("limit", [0, 101])
def test_a_draft_list_limit_outside_the_range_is_a_validation_error(owner, limit):
    assert owner.get(f"{DRAFT}?limit={limit}").status_code == 422


@pytest.mark.parametrize("who", ["owner", "client"])
def test_an_empty_baseline_run_id_on_a_draft_read_is_a_validation_error(request, queued, who):
    reader_client = request.getfixturevalue(who)

    response = reader_client.get(f"{DRAFT}/{queued['self_check_run_id']}?baseline_run_id=")

    assert response.status_code == 422


def test_a_draft_request_over_the_allowance_is_refused_and_queues_nothing(owner, queued):
    delivery_report.spend_quota(queued["self_check_run_id"])

    response = owner.post(DRAFT, json=START)

    assert response.status_code == 409
    assert code_of(response) == "selfcheck_quota_exhausted"
    assert [run["self_check_run_id"] for run in owner.get(DRAFT).json()["runs"]] == [queued["self_check_run_id"]]
    assert owner.get(f"{DRAFT}/{queued['self_check_run_id']}").json()["status"] == "queued"


def test_a_draft_request_without_a_managed_worktree_is_refused(api_client, draft_token):
    response = api_client(token=draft_token).post(DRAFT, json=START)

    assert response.status_code == 409
    assert code_of(response) == "selfcheck_worktree_unavailable"


def test_a_draft_request_in_a_project_with_self_check_off_is_refused(api_client, draft_token, project):
    delivery_report.disable_self_check(project)

    response = api_client(token=draft_token).post(DRAFT, json=START)

    assert response.status_code == 403
    assert code_of(response) == "selfcheck_disabled"
