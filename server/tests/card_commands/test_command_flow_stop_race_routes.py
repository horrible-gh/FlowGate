"""A Stop of a run that meets a command which ends, waits or is about to start."""
import threading
import time

from flowgate.card_commands import runner, service
from flowgate.flow.graph.engine.run import command_node_service
from flowgate.flow.graph.run import stop as run_stop
from flowgate.infra.db import dialect
from flowgate.infra.db.connection import get_store
from flowgate.infra.process import command_queue, command_runs as queue_rows
from testkit import wait
from testkit.fakes.card_commands_flow import (WRITE, started_flow, run_statuses, command_runs, stop, status_of)
from testkit.fakes.card_commands_flow import holding  # noqa: F401 -- fixture
from testkit.seed import card_commands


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
