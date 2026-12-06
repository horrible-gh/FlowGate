"""Re-verification of a protected Self-check run, and the run state table seen through its public routes."""
import pytest

from testkit.seed import delivery_report


def reverify(client, run):
    return client.post(f"/api/v1/self-check/recovery/runs/{run['self_check_run_id']}/reverify")


def run_url(tr, run):
    return f"/api/v1/documents/{tr['doc_id']}/self-check/runs/{run['self_check_run_id']}"


def test_a_protected_run_without_a_recorded_owner_stays_protected(client, flow, tr):
    run = delivery_report.tr_run(flow, tr, "recovery_incomplete")

    response = reverify(client, run)

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "selfcheck_ownership_unknown"
    assert error["details"]["reverify"]["released"] is False
    held = client.get(f"/api/v1/self-check/group/runs/{run['self_check_run_id']}")
    assert held.status_code == 200 and held.json()["status"] == "running"


@pytest.mark.parametrize("state", ["queued", "running", "completed", "failed", "cancelled"])
def test_a_run_that_is_not_protected_is_not_a_reverify_target(client, flow, tr, state):
    run = delivery_report.tr_run(flow, tr, state)

    response = reverify(client, run)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "selfcheck_reverify_not_applicable"


def test_a_user_without_the_update_permission_cannot_reverify(outsider_client, flow, tr):
    run = delivery_report.tr_run(flow, tr, "recovery_incomplete")

    assert reverify(outsider_client, run).status_code == 403


# Run state table. A cancel is allowed from every state; it only changes a run that has not started.
@pytest.mark.parametrize("state, cancel_state, final", [
    ("queued", "stopped", "cancelled"),
    ("cancelled", "not_active", "cancelled"),
    ("completed", "not_active", "completed"),
    ("failed", "not_active", "failed"),
])
def test_a_cancel_moves_a_run_to_its_next_state(client, flow, tr, state, cancel_state, final):
    run = delivery_report.tr_run(flow, tr, state)

    response = client.post(f"{run_url(tr, run)}/cancel")

    assert response.status_code == 200, response.json()
    assert response.json()["cancel"]["state"] == cancel_state
    assert client.get(run_url(tr, run)).json()["status"] == final


@pytest.mark.parametrize("state", ["queued", "running", "recovery_incomplete"])
def test_a_group_with_an_open_run_lists_it_as_the_holder(client, flow, tr, state):
    run = delivery_report.tr_run(flow, tr, state)

    listed = client.get(f"/api/v1/self-check/group/runs?group_id={flow['group_id']}")

    assert [item["self_check_run_id"] for item in listed.json()["runs"]] == [run["self_check_run_id"]]


@pytest.mark.parametrize("state", ["completed", "failed", "cancelled"])
def test_an_ended_run_no_longer_holds_the_group(client, flow, tr, state):
    delivery_report.tr_run(flow, tr, state)

    listed = client.get(f"/api/v1/self-check/group/runs?group_id={flow['group_id']}")

    assert listed.json() == {"ok": True, "runs": []}


@pytest.mark.parametrize("owner, code, reason", [
    ("live", "selfcheck_owner_alive", "owner_alive"),
    ("self", "selfcheck_tree_unproven", "tree_unproven"),
])
def test_a_protected_run_stays_protected_while_its_owner_or_tree_is_not_proved(client, flow, tr, owner, code, reason):
    run = delivery_report.tr_run(flow, tr, "recovery_incomplete", owner=owner)

    response = reverify(client, run)

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == code and error["details"]["reverify"] == {"released": False, "reason": reason}
    held = client.get(f"/api/v1/self-check/group/runs/{run['self_check_run_id']}")
    assert held.json()["status"] == "running"


def test_a_protected_run_whose_owner_and_process_are_gone_is_released(client, flow, tr):
    run = delivery_report.tr_run(flow, tr, "recovery_incomplete", owner="dead")

    response = reverify(client, run)

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["reverify"] == {"released": True, "reason": None} and body["status"] == "failed"
    assert client.get(f"/api/v1/self-check/group/runs?group_id={flow['group_id']}").json() == {"ok": True, "runs": []}


def test_a_re_verification_that_loses_the_fence_to_another_writer_is_a_state_conflict(
        client, flow, tr, reverify_lost_race):
    run = delivery_report.tr_run(flow, tr, "recovery_incomplete", owner="dead")

    response = reverify(client, run)

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "selfcheck_state_conflict"
    assert error["details"]["reverify"] == {"released": False, "reason": "state_changed"}
    held = client.get(f"/api/v1/self-check/group/runs/{run['self_check_run_id']}").json()
    assert held["status"] == "running" and held["recovery_state"] == "recovering"


def test_a_cancel_of_a_started_run_with_an_unprovable_owner_is_unconfirmed(client, flow, tr):
    run = delivery_report.tr_run(flow, tr, "running")

    response = client.post(f"{run_url(tr, run)}/cancel")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "selfcheck_cancel_unconfirmed"
    assert client.get(run_url(tr, run)).json()["status"] == "running"


def test_a_cancel_of_a_started_run_whose_owner_is_gone_ends_it(client, flow, tr):
    run = delivery_report.tr_run(flow, tr, "running", owner="dead")

    response = client.post(f"{run_url(tr, run)}/cancel")

    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "cancelled" and response.json()["cancel"]["state"] == "stopped"
