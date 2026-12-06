"""System > Command execution [force end]: one listed request ends now.

The test client does not run the application's start-up, so the command queue controller is not running: a
registered command stays queued and nothing is ever started. The one running request below is made by claiming
a queued row the way the controller does (``command_runs.claim``, a direct repository call: the controller is the
only other way to get a running row); no process exists for it.
"""
import pytest

from testkit import seed

NEVER_RUNS = ["flowgate-test-never-runs"]


def waiting_ids(client, line):
    status = client.get("/api/v1/system/command-limits/status").json()
    return [item["request_id"] for entry in status["lines"] if entry["line"] == line for item in entry["queue"]["waiting"]]


def queue_request(tmp_path, line="test"):
    from flowgate.infra.process import command_queue

    return command_queue.enqueue(line, NEVER_RUNS, tmp_path)["run_id"]


def row_of(run_id):
    from flowgate.infra.process import command_queue

    return command_queue.wait(run_id, timeout_sec=0)


def test_a_waiting_request_is_ended_and_leaves_the_waiting_list(client, tmp_path):
    request_id = queue_request(tmp_path)
    assert request_id in waiting_ids(client, "test")

    response = client.post(f"/api/v1/system/command-limits/queue/test/{request_id}/force-end")

    assert response.status_code == 200 and response.json() == {"ended": True}
    assert request_id not in waiting_ids(client, "test")
    ended = row_of(request_id)
    assert (ended["status"], ended["error_code"], ended["cancel_requested"]) == ("cancelled", "command_force_ended", True)


def test_ending_one_request_leaves_the_other_waiting_requests_alone(client, tmp_path):
    ended_id, same_line, other_line = queue_request(tmp_path), queue_request(tmp_path), queue_request(tmp_path, "card")

    response = client.post(f"/api/v1/system/command-limits/queue/test/{ended_id}/force-end")

    assert response.status_code == 200
    assert same_line in waiting_ids(client, "test") and other_line in waiting_ids(client, "card")
    assert row_of(same_line)["status"] == "queued" and row_of(other_line)["status"] == "queued"


def test_ending_an_already_ended_request_answers_ended_and_changes_nothing(client, tmp_path):
    request_id = queue_request(tmp_path)
    client.post(f"/api/v1/system/command-limits/queue/test/{request_id}/force-end")
    first = row_of(request_id)

    again = client.post(f"/api/v1/system/command-limits/queue/test/{request_id}/force-end")

    assert again.status_code == 200 and again.json() == {"ended": True}
    assert row_of(request_id) == first


def test_a_cancelled_request_keeps_its_cancel_reason_when_it_is_force_ended(client, tmp_path):
    from flowgate.infra.process import command_queue

    request_id = queue_request(tmp_path)
    command_queue.cancel(request_id)

    response = client.post(f"/api/v1/system/command-limits/queue/test/{request_id}/force-end")

    assert response.status_code == 200 and response.json() == {"ended": True}
    ended = row_of(request_id)
    assert (ended["status"], ended["error_code"]) == ("cancelled", "command_cancelled")


def test_a_request_of_a_line_that_does_not_exist_is_not_found(client):
    response = client.post("/api/v1/system/command-limits/queue/nowhere/req-1/force-end")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "command_line_not_found"}


@pytest.mark.parametrize("line", ["selfcheck", "ai", "card", "test"])
def test_an_unknown_request_is_not_found_on_every_line(client, line):
    response = client.post(f"/api/v1/system/command-limits/queue/{line}/req-unknown/force-end")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "command_request_not_found"}


@pytest.mark.parametrize("role_id", ["role_worker", "role_manager", "role_viewer"])
def test_a_user_without_the_system_right_cannot_end_a_request(client, api_client, tmp_path, role_id):
    outsider = api_client(seed.users.create_user(role_id=role_id))
    request_id = queue_request(tmp_path)

    response = outsider.post(f"/api/v1/system/command-limits/queue/test/{request_id}/force-end")

    assert response.status_code == 403
    assert request_id in waiting_ids(client, "test") and row_of(request_id)["status"] == "queued"


def test_ending_a_request_requires_signing_in(client, anon_client, api_client, tmp_path):
    request_id = queue_request(tmp_path)

    assert anon_client.post(f"/api/v1/system/command-limits/queue/test/{request_id}/force-end").status_code == 401
    garbage = api_client(token="not-a-token")
    assert garbage.post(f"/api/v1/system/command-limits/queue/test/{request_id}/force-end").status_code == 401
    assert request_id in waiting_ids(client, "test") and row_of(request_id)["status"] == "queued"


def test_a_running_request_is_ended_and_gives_its_line_room_and_ram_back(client, tmp_path):
    from flowgate.infra.process import command_runs

    request_id = queue_request(tmp_path)
    assert command_runs.claim(request_id, "other-instance#abc", command_runs.stamp(-3600), 1024)
    running = client.get("/api/v1/system/command-limits/status").json()
    entry = next(line for line in running["lines"] if line["line"] == "test")
    assert (entry["running"], running["budget"]["reserved_mb"]) == (1, 1024)
    assert [item["request_id"] for item in entry["queue"]["running"]] == [request_id]

    response = client.post(f"/api/v1/system/command-limits/queue/test/{request_id}/force-end")

    assert response.status_code == 200 and response.json() == {"ended": True}
    after = client.get("/api/v1/system/command-limits/status").json()
    entry = next(line for line in after["lines"] if line["line"] == "test")
    assert (entry["running"], after["budget"]["reserved_mb"], entry["queue"]["running"]) == (0, 0, [])
    ended = row_of(request_id)
    assert (ended["status"], ended["error_code"], ended["ram_mb"]) == ("cancelled", "command_force_ended", 0)
    assert ended["lease_owner"].startswith(command_runs.FORCE_ENDED_PREFIX)
