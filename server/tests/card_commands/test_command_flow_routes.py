import json

from testkit import wait
from testkit.seed import card_commands

OK = {"command": "python ok.py"}
FAIL = {"command": "python fail.py"}


def started_flow(client, flow, flow_id, admin_user, worktree, items):
    """The Flow's revision ``R -> command card`` with the card's commands registered, and its run started."""
    keys = card_commands.command_revision(flow, admin_user)
    for name in ("ok.py", "fail.py"):
        card_commands.write_script(worktree, name)
    saved = client.put(f"/api/v1/flows/{flow_id}/nodes/{keys['card']}/commands", json={"commands": items})
    assert saved.status_code == 200, saved.text
    started = client.post(f"/api/v1/flows/{flow_id}/runs", json={"revision_no": None})
    assert started.status_code == 201, started.text
    return keys, started.json()["run"]["run_id"]


def card_row(client, flow_id, keys):
    """The card's row of the Flow's current run, or None once no run is current."""
    response = client.get(f"/api/v1/flows/{flow_id}/runs/current")
    assert response.status_code == 200, response.text
    run = response.json().get("run")
    return None if run is None else next(row for row in run["node_runs"] if row["node_key"] == keys["card"])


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
