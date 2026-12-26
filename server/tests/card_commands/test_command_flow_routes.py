"""A run of a Flow goes through its command card: what the card's commands do to the card and the run."""
import json

import pytest

from testkit import wait
from testkit.fakes.card_commands_flow import (OK, FAIL, HOLD, started_flow, card_row, status_of)
from testkit.seed import card_commands


def test_running_the_commands_again_clears_the_failure_and_completes_the_card(client, flow, flow_id, admin_user,
                                                                             worktree, command_controller,
                                                                             finished_run):
    keys, _run_id = started_flow(client, flow, flow_id, admin_user, worktree, [FAIL])
    assert finished_run(keys["card"])["status"] == "failed"
    fixed = client.put(f"/api/v1/flows/{flow_id}/nodes/{keys['card']}/commands", json={"commands": [OK]})
    assert fixed.status_code == 200, fixed.text

    again = client.post(f"/api/v1/flows/{flow_id}/nodes/{keys['card']}/command-runs")

    assert again.status_code == 202, again.text
    run = wait.until(lambda: (lambda runs: runs[0] if runs and runs[0]["run_no"] == 2 and runs[0]["status"] != "running"
                              else None)(client.get(f"/api/v1/flows/{flow_id}/nodes/{keys['card']}/command-runs")
                                         .json()["runs"]), timeout=90, message="the second run did not end")
    assert run["status"] == "succeeded", run
    assert wait.until(lambda: (lambda row: row is None or row["status"] == "done")(card_row(client, flow_id, keys)),
                      timeout=30, message="the card was not completed by the second run")


def test_run_opens_the_command_card_and_its_commands_complete_it(client, flow, flow_id, admin_user, worktree,
                                                                 command_controller, finished_run):
    keys, run_id = started_flow(client, flow, flow_id, admin_user, worktree, [OK, OK])

    run = finished_run(keys["card"])

    assert (run["trigger"], run["graph_run_id"], run["status"]) == ("flow", run_id, "succeeded"), run
    done = wait.until(lambda: (lambda row: row is None or row["status"] == "done")(card_row(client, flow_id, keys)),
                      timeout=30, message="the card was not completed by its commands")
    assert done


def test_failed_commands_leave_the_card_open_marked_as_failed(client, flow, flow_id, admin_user, worktree,
                                                              command_controller, finished_run):
    keys, _run_id = started_flow(client, flow, flow_id, admin_user, worktree, [FAIL])

    run = finished_run(keys["card"])

    assert run["status"] == "failed", run
    row = wait.until(lambda: card_row(client, flow_id, keys), timeout=30, message="no current run")
    assert row["status"] == "open" and "command_failed" in json.dumps(row), row


@pytest.mark.parametrize("last, ends, reason, mark", [(OK, "succeeded", "completed", None),
                                                      (FAIL, "failed", "error", "command_failed")],
                         ids=["success", "failure"])
def test_run_that_opens_a_card_whose_commands_a_person_runs_waits_for_their_end(client, flow, flow_id, admin_user,
                                                                                worktree, command_controller,
                                                                                finished_run, last, ends, reason, mark):
    keys = card_commands.command_revision(flow, admin_user)
    for name in ("ok.py", "fail.py", "hold.py"):
        card_commands.write_script(worktree, name)
    path = f"/api/v1/flows/{flow_id}/nodes/{keys['card']}"
    assert client.put(f"{path}/commands", json={"commands": [HOLD, last]}).status_code == 200
    assert client.post(f"{path}/command-runs").status_code == 202

    started = client.post(f"/api/v1/flows/{flow_id}/runs", json={"revision_no": None})

    assert started.status_code == 201, started.text
    run_id, row = started.json()["run"]["run_id"], card_row(client, flow_id, keys)
    assert row["status"] == "open" and "command_failed" not in json.dumps(row), row
    assert status_of(run_id) == ("running", None)
    card_commands.release_scripts(worktree)
    run = finished_run(keys["card"])
    assert (run["run_no"], run["trigger"], run["status"]) == (1, "manual", ends), run
    wait.until(lambda: status_of(run_id) == ("idle", reason), timeout=30, message="the card was not settled")
    if mark:
        row = card_row(client, flow_id, keys)
        assert row["status"] == "open" and mark in json.dumps(row), row
