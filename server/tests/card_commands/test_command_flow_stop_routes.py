"""Stopping a run of a Flow while its command card runs a command."""
from flowgate.card_commands import engine
from flowgate.infra.process import command_runs as queue_rows
from testkit import wait
from testkit.fakes.card_commands_flow import (HOLD, card_row, run_statuses, command_runs, stop, status_of)
from testkit.fakes.card_commands_flow import holding  # noqa: F401 -- fixture
from testkit.seed import card_commands, flow_graph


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
