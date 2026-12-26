"""A Self-check request on a report whose Flow has a managed worktree: queued, listed, read and cancelled."""
import pytest

from flowgate.delivery.report.repository import tr_self_check_runs as runs
from testkit.fakes import infra_db
from testkit.seed import delivery_report

REQUEST = {"program": "python", "args": ["--version"], "timeout_seconds": 30}
LEASE_END = "2026-01-05T09:05:00+09:00"


def test_a_worker_that_repeats_a_write_in_one_second_keeps_its_run(store, flow, tr):
    delivery_report.tr_run(flow, tr, "queued")
    run = runs.claim_next_queued("inst-a", LEASE_END, None, (4, 0))
    run_id, claim = run["self_check_run_id"], run["queue_lease_owner"]

    with infra_db.mysql_rules(store):
        renewed = [runs.renew_lease(run_id, claim, LEASE_END) for _repeat in range(2)]
        recorded = [runs.record_spawn_ownership(run_id, target_pid=11, claim=claim) for _repeat in range(2)]
        others = (runs.renew_lease(run_id, "inst-a/other", LEASE_END),
                  runs.record_spawn_ownership(run_id, target_pid=12, claim="inst-a/other"))

    assert (renewed, recorded, others) == ([True, True], [True, True], (False, False))
    stored = runs.get_run(run_id)
    assert (stored["target_pid"], stored["supervisor_pid"], stored["queue_lease_until"]) == (11, None, LEASE_END)


@pytest.fixture
def queued(client, worktree_tr):
    """The run the administrator's request created."""
    response = client.post(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs", json=REQUEST)
    assert response.status_code == 202, response.json()
    return response.json()


def test_a_request_with_a_managed_worktree_is_queued_for_the_report(client, worktree_tr):
    response = client.post(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs", json=REQUEST)

    assert response.status_code == 202, response.json()
    body = response.json()
    assert body["ok"] is True and body["self_check_run_id"] and body["status"] == "queued"
    assert body["tr_doc_id"] == worktree_tr["doc_id"] and body["program"] == "python"
    assert body["args"] == ["--version"] and body["timeout_seconds"] == 30


def test_the_run_is_listed_and_read_under_its_report(client, worktree_tr, queued):
    listed = client.get(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs")
    read = client.get(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs/{queued['self_check_run_id']}")

    assert listed.status_code == 200
    assert [run["self_check_run_id"] for run in listed.json()["runs"]] == [queued["self_check_run_id"]]
    assert read.status_code == 200 and read.json()["self_check_run_id"] == queued["self_check_run_id"]


def test_a_baseline_run_id_adds_the_reuse_judgement_to_the_read(client, worktree_tr, queued):
    run_id = queued["self_check_run_id"]

    response = client.get(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs/{run_id}?baseline_run_id={run_id}")

    assert response.status_code == 200
    assert response.json()["baseline_comparison"]["baseline_run_id"] == run_id


def test_the_run_is_read_by_the_group_of_its_report(client, worktree_tr, queued):
    response = client.get(f"/api/v1/self-check/group/runs/{queued['self_check_run_id']}")

    assert response.status_code == 200
    assert response.json()["self_check_run_id"] == queued["self_check_run_id"]


def test_the_cancel_of_the_run_says_whether_it_stopped(client, worktree_tr, queued):
    response = client.post(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs/{queued['self_check_run_id']}/cancel")

    assert response.status_code == 200
    body = response.json()
    assert body["self_check_run_id"] == queued["self_check_run_id"]
    assert set(body["cancel"]) == {"accepted", "stopped", "state", "reason"}


@pytest.mark.parametrize("body, code", [
    ({"program": "python", "args": ["--version"], "cwd": "../outside"}, "selfcheck_invalid_cwd"),
    ({"program": "python", "args": ["--version"], "cwd": "missing-folder"}, "selfcheck_invalid_cwd"),
    ({"program": "no_such_program_for_the_test"}, "selfcheck_executable_not_found"),
    ({"program": "git", "args": ["status"]}, "selfcheck_program_denied"),
])
def test_a_command_the_worktree_cannot_run_is_refused_and_nothing_is_queued(client, worktree_tr, body, code):
    response = client.post(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == code
    assert client.get(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs").json()["runs"] == []


def test_a_request_over_the_allowance_is_refused_and_the_waiting_run_stays(client, worktree_tr, queued):
    delivery_report.spend_quota(queued["self_check_run_id"])

    response = client.post(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs", json=REQUEST)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "selfcheck_quota_exhausted"
    listed = client.get(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs").json()["runs"]
    assert [(run["self_check_run_id"], run["status"]) for run in listed] == [(queued["self_check_run_id"], "queued")]


def test_a_request_that_the_policy_refuses_is_not_queued(client, worktree_tr):
    response = client.post(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs",
                           json={"program": "python", "args": ["-c", "print(1)"]})

    assert response.status_code == 422
    assert client.get(f"/api/v1/documents/{worktree_tr['doc_id']}/self-check/runs").json()["runs"] == []
