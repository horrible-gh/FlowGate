import json
import threading
import time

import pytest

from flowgate.card_commands import engine, runner, service
from flowgate.flow.graph.engine.run import command_node_service
from flowgate.flow.graph.run import stop as run_stop
from flowgate.infra.db import dialect
from flowgate.infra.db.connection import get_store
from flowgate.infra.process import command_queue, command_runs as queue_rows
from testkit import wait
from testkit.seed import card_commands, flow_graph

OK = {"command": "python ok.py"}
FAIL = {"command": "python fail.py"}
HOLD = {"command": "python hold.py", "on_failure": "continue"}
WRITE = {"command": "python write.py"}


def started_flow(client, flow, flow_id, admin_user, worktree, items):
    """The Flow's revision ``R -> command card`` with the card's commands registered, and its run started."""
    keys = card_commands.command_revision(flow, admin_user)
    for name in ("ok.py", "fail.py", "hold.py", "write.py"):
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


def run_statuses(client, flow_id, node_key):
    return [run["status"] for run in command_runs(client, flow_id, node_key)]


def command_runs(client, flow_id, node_key):
    response = client.get(f"/api/v1/flows/{flow_id}/nodes/{node_key}/command-runs")
    assert response.status_code == 200, response.text
    return response.json()["runs"]


def stop(client, run_id):
    response = client.post(f"/api/v1/runs/{run_id}/stop", json={})
    assert response.status_code == 200, response.text
    return response.json()


def status_of(run_id):
    row = flow_graph.run_row(run_id)
    return row["status"], row["idle_reason"]


@pytest.fixture
def holding(client, flow, flow_id, admin_user, worktree, command_controller):
    """A run whose command card runs ``hold.py`` (a failure goes on with the next command), ``write.py`` after it.
    Returns ``(node keys, run id, the queue request of hold.py)``."""
    keys, run_id = started_flow(client, flow, flow_id, admin_user, worktree, [HOLD, WRITE])
    request = wait.until(lambda: next((card_commands.running_request(run)
                                       for run in command_runs(client, flow_id, keys["card"])), None),
                         timeout=30, message="the command did not start")
    yield keys, run_id, request
    card_commands.release_scripts(worktree)


def test_stop_ends_the_running_command_and_starts_nothing_after_it(client, flow, flow_id, worktree, holding):
    keys, run_id, request = holding

    answer = stop(client, run_id)

    assert (answer["run"]["status"], answer["unconfirmed_command_run_ids"]) == ("idle", []), answer
    assert card_commands.request_of(request["run_id"])["status"] == "cancelled"
    run, = command_runs(client, flow_id, keys["card"])
    assert (run["status"], [entry["status"] for entry in run["results"]]) == ("interrupted", ["failed", "skipped"]), run
    assert not (worktree / "written.txt").exists()
    assert command_runs(client, flow_id, keys["next"]) == []
    assert flow_graph.run_status_changes(run_id)[-2:] == [
        ("running", "stopping", "user_stop"), ("stopping", "idle", "user_stop")]

    # Neither a start left over from the opening nor a command row still marked running takes the run up again.
    engine.start_from_run({"flow_id": flow_id, "node_key": keys["card"], "run_id": run_id,
                           "project_id": flow["project_id"]})
    assert len(command_runs(client, flow_id, keys["card"])) == 1
    card_commands.left_running(flow, keys["next"], graph_run_id=run_id)
    assert card_row(client, flow_id, keys)["status"] == "pending"
    assert status_of(run_id) == ("idle", "stopped")


def test_next_command_after_a_stop_runs_the_card_again_and_goes_on(client, flow_id, worktree, holding):
    keys, run_id, _request = holding
    stop(client, run_id)
    card_commands.release_scripts(worktree)

    again = client.post(f"/api/v1/flows/{flow_id}/runs", json={"revision_no": None})

    assert again.status_code in (200, 201), again.text
    assert again.json()["run"]["run_id"] == run_id
    wait.until(lambda: status_of(run_id) == ("idle", "completed"), timeout=60, message="the run did not go on")
    assert [run["status"] for run in command_runs(client, flow_id, keys["card"])] == ["succeeded", "interrupted"]
    assert (worktree / "written.txt").exists()


def test_stop_leaves_the_commands_a_person_started_alone(client, flow_id, worktree, holding, finished_run):
    keys, run_id, _request = holding
    saved = client.put(f"/api/v1/flows/{flow_id}/nodes/{keys['next']}/commands", json={"commands": [HOLD]})
    assert saved.status_code == 200, saved.text
    assert client.post(f"/api/v1/flows/{flow_id}/nodes/{keys['next']}/command-runs").status_code == 202

    stop(client, run_id)

    assert command_runs(client, flow_id, keys["next"])[0]["status"] == "running"
    card_commands.release_scripts(worktree)
    assert finished_run(keys["next"])["status"] == "succeeded"
    assert status_of(run_id) == ("idle", "stopped")


def test_stop_waits_for_a_command_run_whose_end_is_not_confirmed(client, flow, flow_id, holding):
    keys, run_id, _request = holding
    left = card_commands.left_running(flow, keys["next"], graph_run_id=run_id)

    answer = stop(client, run_id)

    assert (answer["run"]["status"], answer["unconfirmed_command_run_ids"]) == ("stopping", [left["command_run_id"]])
    assert flow_graph.run_status_changes(run_id)[-1] == ("stopping", "stopping", "stop_pending")
    assert engine.recover() == 1
    assert status_of(run_id) == ("idle", "stopped")


def test_stop_handled_by_another_server_ends_the_running_command_within_its_wait(client, flow_id, worktree, holding):
    # The cancel is already on the row when the Stop looks, so the Stop signals no worker of this server: as with a
    # worker on another server, only the row tells it.
    keys, run_id, request = holding
    assert queue_rows.request_cancel(request["run_id"])

    answer = stop(client, run_id)

    assert (answer["run"]["status"], answer["unconfirmed_command_run_ids"]) == ("idle", []), answer
    assert card_commands.request_of(request["run_id"])["status"] == "cancelled"
    assert run_statuses(client, flow_id, keys["card"]) == ["interrupted"]
    assert not (worktree / "written.txt").exists()


def test_last_command_that_ends_by_itself_after_the_stop_began_leaves_the_run_interrupted(project, flow_id, worktree,
                                                                                          command_controller):
    # The stop begins while the only command runs (its file is there) and the command still ends with exit code 0.
    card_commands.write_script(worktree, "write.py")
    items = [{"command": "python write.py", "cwd": ".", "timeout_seconds": 30, "on_failure": "stop"}]
    results = runner.blank_results(items)

    ended = runner.run(items, results, worktree, lambda _results, _succeeded: None, project_id=project["project_id"],
                       group_id=flow_id, run_id="last_command", stopped=(worktree / "written.txt").exists)

    assert ended == ("interrupted", 1, None), results
    assert (results[0]["status"], results[0]["exit_code"]) == ("succeeded", 0)


def test_command_run_that_succeeds_after_the_stop_is_closed_as_interrupted(client, flow, flow_id, holding):
    # The stop begins between the runner's last look and the end of the record; a person's run keeps its own end.
    keys, run_id, _request = holding
    stop(client, run_id)
    for graph_run_id, expected in ((run_id, "interrupted"), (None, "succeeded")):
        left = card_commands.left_running(flow, keys["next"], graph_run_id=graph_run_id)
        assert service.close_run(left, "succeeded", left["results"], 2, None) == expected
        assert run_statuses(client, flow_id, keys["next"])[0] == expected
    assert status_of(run_id) == ("idle", "stopped")


def test_command_not_registered_yet_when_the_stop_begins_is_never_run(client, project, flow_id, worktree, holding):
    # The Stop begins after the runner's look before the command and before the command is on the queue.
    _keys, run_id, _request = holding
    items = [{"command": "python write.py", "cwd": ".", "timeout_seconds": 30, "on_failure": "continue"}] * 2
    results = runner.blank_results(items)

    def progress(current, _succeeded):
        if current[0]["status"] == "running":
            stop(client, run_id)

    ended = runner.run(items, results, worktree, progress, project_id=project["project_id"], group_id=flow_id,
                       run_id="late_stop", stopped=lambda: command_node_service.stopped(run_id),
                       register=service.registering(flow_id, run_id))

    assert ended == ("interrupted", 0, None), results
    assert [(entry["status"], entry["started_at"]) for entry in results] == [("skipped", None)] * 2
    assert not (worktree / "written.txt").exists()


def test_stop_cancels_a_command_that_still_waits_in_the_queue(client, flow, flow_id, admin_user, worktree):
    # No controller runs here, so the registered command waits until the Stop.
    keys, run_id = started_flow(client, flow, flow_id, admin_user, worktree, [WRITE, WRITE])
    request, = wait.until(lambda: [row for run in command_runs(client, flow_id, keys["card"])
                                   for row in queue_rows.by_source(runner.source_ref(run["command_run_id"]))],
                          timeout=30, message="the command was not registered")

    answer = stop(client, run_id)

    assert (answer["run"]["status"], answer["unconfirmed_command_run_ids"]) == ("idle", []), answer
    assert card_commands.request_of(request["run_id"])["status"] == "cancelled"
    assert command_queue.dispatch_once() == 0
    assert run_statuses(client, flow_id, keys["card"]) == ["interrupted"]
    assert not (worktree / "written.txt").exists()


def test_stop_that_begins_right_before_a_command_starts_keeps_it_from_running(client, flow, flow_id, admin_user,
                                                                               worktree, command_controller,
                                                                               command_start):
    # The queue's worker has looked for a cancel and found none; the Stop's first transaction commits before the start.
    reached = threading.Event()

    def until_the_stop_began(request_id):
        reached.set()
        wait.until(lambda: card_commands.request_of(request_id)["cancel_requested"], timeout=30,
                   message="the stop did not ask the command to end")

    command_start.after_stamp = until_the_stop_began
    keys, run_id = started_flow(client, flow, flow_id, admin_user, worktree, [WRITE, WRITE])
    assert reached.wait(30), "the command was not about to start"

    answer = stop(client, run_id)

    assert (answer["run"]["status"], answer["unconfirmed_command_run_ids"]) == ("idle", []), answer
    run, = command_runs(client, flow_id, keys["card"])
    assert (run["status"], [entry["status"] for entry in run["results"]]) == ("interrupted", ["failed", "skipped"]), run
    assert not (worktree / "written.txt").exists()


def test_command_run_whose_end_cannot_take_the_lock_of_a_beginning_stop_is_interrupted(client, flow, flow_id,
                                                                                       admin_user, worktree, caplog):
    # The Stop's first transaction stays open until the end of the record was refused the lock once (SQLite: after
    # 15 s; the other databases go on waiting for it).
    keys, run_id = started_flow(client, flow, flow_id, admin_user, worktree, [WRITE])
    left = card_commands.left_running(flow, keys["next"], graph_run_id=run_id)
    ended = []
    closing = threading.Thread(target=lambda: ended.append(service.close_run(left, "succeeded", left["results"], 2,
                                                                             None)), daemon=True)

    def refused():
        return "not locked, asked for again" in caplog.text

    def hold():
        closing.start()
        deadline = time.monotonic() + 20
        wait.until(lambda: refused() or time.monotonic() > deadline, timeout=30)

    run_stop.stop_run(flow, run_id, None, admin_user["user_id"], recheck=hold)
    closing.join(timeout=30)

    assert refused() == (get_store().dialect == dialect.SQLITE)
    assert ended == ["interrupted"]
    assert run_statuses(client, flow_id, keys["next"]) == ["interrupted"]
    assert status_of(run_id) == ("idle", "stopped")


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
