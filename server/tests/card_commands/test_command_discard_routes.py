"""Discarding a command card ends the commands the Flow's run started on it, wherever they are, and no others."""
import threading

import pytest

from flowgate.card_commands import runner, service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.infra.process import command_queue, command_runs as queue_rows
from testkit import wait
from testkit.seed import card_commands, flow_graph, flow_graph_work

HOLD = {"command": "python hold.py", "on_failure": "continue"}
WRITE = {"command": "python write.py"}
OK = {"command": "python ok.py"}


@pytest.fixture
def started(client, flow, flow_id, admin_user, worktree):
    """``started(items, next_items)``: the revision ``R -> card -> next`` with these commands, and its run started."""
    def start(items, next_items=()):
        keys = card_commands.command_revision(flow, admin_user)
        for name in ("hold.py", "write.py", "ok.py"):
            card_commands.write_script(worktree, name)
        for key, commands in ((keys["card"], items), (keys["next"], list(next_items))):
            saved = client.put(f"/api/v1/flows/{flow_id}/nodes/{key}/commands", json={"commands": commands})
            assert saved.status_code == 200, saved.text
        response = client.post(f"/api/v1/flows/{flow_id}/runs", json={"revision_no": None})
        assert response.status_code == 201, response.text
        return keys, response.json()["run"]["run_id"]

    yield start
    card_commands.release_scripts(worktree)


@pytest.fixture
def discard(client, flow_id):
    def write(node_key, method="post"):
        response = getattr(client, method)(f"/api/v1/flows/{flow_id}/nodes/{node_key}/discard")
        assert response.status_code == 200, response.text
        assert response.json()["changed"] is True
    return write


@pytest.fixture
def runs_of(client, flow_id):
    def read(node_key):
        response = client.get(f"/api/v1/flows/{flow_id}/nodes/{node_key}/command-runs")
        assert response.status_code == 200, response.text
        return response.json()["runs"]
    return read


def running_request(runs_of, node_key):
    return wait.until(lambda: next((card_commands.running_request(run) for run in runs_of(node_key)), None),
                      timeout=30, message="the command did not start")


def ended(run):
    return run["status"], [entry["status"] for entry in run["results"]]


def test_discard_ends_the_running_command_and_the_flow_goes_on_without_the_card(client, worktree, command_controller,
                                                                                started, discard, runs_of,
                                                                                finished_run, flow, flow_id):
    keys, run_id = started([HOLD, WRITE], [OK])
    request = running_request(runs_of, keys["card"])

    discard(keys["card"])

    assert ended(finished_run(keys["card"])) == ("interrupted", ["failed", "skipped"])
    assert card_commands.request_of(request["run_id"])["status"] == "cancelled"
    assert not (worktree / "written.txt").exists()
    # A start left over from the card's opening finds the discard and starts nothing.
    with pytest.raises(GraphApiError) as refused:
        service.start(flow_id, keys["card"], flow["project_id"], service.TRIGGER_FLOW, None, graph_run_id=run_id)
    assert refused.value.code == "card_discarded" and len(runs_of(keys["card"])) == 1
    # The discard opened the card below and started its commands by itself, once.
    assert finished_run(keys["next"])["status"] == "succeeded"
    wait.until(lambda: flow_graph.run_row(run_id)["idle_reason"] == "completed", timeout=30,
               message="the run did not end")
    assert [run["trigger"] for run in runs_of(keys["next"])] == ["flow"]
    # The commands the discard ended are no failure of the run's command.
    result = client.get(f"/api/v1/runs/{run_id}/command-result").json()["command_result"]
    assert {node["node_key"]: node["outcome"] for node in result["nodes"]} == {
        keys["card"]: "discarded", keys["next"]: "done"}, result["failures"]
    assert result["counts"] == {"done": 1, "failed": 0, "waiting": 0}
    assert (result["state"], result["failure"]) == ("completed", None)


def test_discard_cancels_a_command_that_still_waits_in_the_queue(started, discard, runs_of, finished_run, worktree):
    # No controller runs here, so the registered command waits until the discard.
    keys, _run_id = started([WRITE, WRITE])
    request, = wait.until(lambda: [row for run in runs_of(keys["card"])
                                   for row in queue_rows.by_source(runner.source_ref(run["command_run_id"]))],
                          timeout=30, message="the command was not registered")

    discard(keys["card"])

    assert card_commands.request_of(request["run_id"])["status"] == "cancelled"
    assert command_queue.dispatch_once() == 0
    assert ended(finished_run(keys["card"])) == ("interrupted", ["failed", "skipped"])
    assert not (worktree / "written.txt").exists()


def test_discard_right_before_a_command_starts_keeps_it_from_running(worktree, command_controller, command_start,
                                                                     started, discard, finished_run):
    # The queue's worker has looked for a cancel and found none; the discard commits before the start.
    reached = threading.Event()

    def until_it_is_asked_to_end(request_id):
        reached.set()
        wait.until(lambda: card_commands.request_of(request_id)["cancel_requested"], timeout=30,
                   message="the discard did not ask the command to end")

    command_start.after_stamp = until_it_is_asked_to_end
    keys, _run_id = started([WRITE, WRITE])
    assert reached.wait(30), "the command was not about to start"

    discard(keys["card"])

    assert ended(finished_run(keys["card"])) == ("interrupted", ["failed", "skipped"])
    assert not (worktree / "written.txt").exists()


@pytest.mark.parametrize("cancelled", [False, True], ids=["discarded", "discard_cancelled"])
def test_command_not_registered_yet_when_the_card_is_discarded_is_never_run(worktree, command_controller, started,
                                                                            discard, runs_of, finished_run, project,
                                                                            flow, flow_id, cancelled):
    # The discard comes after the runner's look before the command and before the command is on the queue.
    keys, run_id = started([HOLD])
    running_request(runs_of, keys["card"])
    left = card_commands.left_running(flow, keys["next"], graph_run_id=run_id)
    items = [{"command": "python write.py", "cwd": ".", "timeout_seconds": 30, "on_failure": "continue"}] * 2
    results = runner.blank_results(items)

    def progress(current, _succeeded):
        if current[0]["status"] == "running":
            discard(keys["next"])
            if cancelled:
                discard(keys["next"], "delete")

    answer = runner.run(items, results, worktree, progress, project_id=project["project_id"], group_id=flow_id,
                        run_id="late_discard", stopped=lambda: service.to_end(left),
                        register=service.registering(flow_id, run_id, lambda: service.to_end(left)))

    assert answer == ("interrupted", 0, None), results
    assert [(entry["status"], entry["started_at"]) for entry in results] == [("skipped", None)] * 2
    assert service.close_run(left, "succeeded", left["results"], 2, None) == "interrupted"
    assert not (worktree / "written.txt").exists()
    card_commands.release_scripts(worktree)
    assert finished_run(keys["card"])["status"] == "succeeded"


def test_discard_cancelled_before_the_server_that_runs_the_list_looks_ends_the_whole_list(worktree, command_controller,
                                                                                          started, discard, runs_of,
                                                                                          finished_run, project, flow,
                                                                                          flow_id):
    # The list goes on without this server's own bookkeeping (as on another server): it has only the database to read,
    # and there the discard is gone again before it looks. The cancelled command would let the next one run.
    keys, run_id = started([HOLD])
    running_request(runs_of, keys["card"])
    left = card_commands.left_running(flow, keys["next"], graph_run_id=run_id)
    items = [{"command": f"python {name}", "cwd": ".", "timeout_seconds": 60, "on_failure": "continue"}
             for name in ("hold.py", "write.py")]
    results = runner.blank_results(items)
    register = service.registering(flow_id, run_id, lambda: service.to_end(left))

    def discarded_once_registered(enqueue):
        request = register(enqueue)
        discard(keys["next"])
        discard(keys["next"], "delete")
        return request

    answer = runner.run(items, results, worktree, lambda _results, _succeeded: None,
                        source=runner.source_ref(left["command_run_id"]), project_id=project["project_id"],
                        group_id=flow_id, run_id="other_server", stopped=lambda: service.to_end(left),
                        register=discarded_once_registered)

    assert answer == ("interrupted", 0, None), results
    assert [entry["status"] for entry in results] == ["failed", "skipped"]
    assert not (worktree / "written.txt").exists()
    going_on, = runs_of(keys["next"])
    assert (going_on["status"], going_on["stopped_at"]) == ("running", None)
    assert service.close_run(left, "partial", results, 0, None) == "interrupted"
    closed, = runs_of(keys["next"])
    assert (closed["stopped_at"], *ended(closed)) == (None, "interrupted", ["failed", "skipped"])


def test_discard_leaves_another_cards_commands_and_the_ones_a_person_started_alone(client, worktree,
                                                                                   command_controller, started,
                                                                                   discard, runs_of, finished_run,
                                                                                   flow_id):
    keys, _run_id = started([HOLD], [HOLD])
    of_the_flow = running_request(runs_of, keys["card"])
    assert client.post(f"/api/v1/flows/{flow_id}/nodes/{keys['next']}/command-runs").status_code == 202
    of_a_person = running_request(runs_of, keys["next"])

    discard(keys["next"])

    for request in (of_the_flow, of_a_person):
        assert not card_commands.request_of(request["run_id"])["cancel_requested"]
    card_commands.release_scripts(worktree)
    assert finished_run(keys["next"])["status"] == "succeeded"
    assert finished_run(keys["card"])["status"] == "succeeded"


def test_discarding_a_subflow_ends_the_commands_of_the_cards_inside_it_only(flow, admin_user, discard, tmp_path):
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x end"])
    waiting = {alias: card_commands.queue_request(
        card_commands.left_running(flow, work.keys[alias], graph_run_id=work.run_id)["command_run_id"], tmp_path)
        for alias in ("x", "b")}

    discard(work.keys["s"])

    now = {alias: card_commands.request_of(request["run_id"])["status"] for alias, request in waiting.items()}
    assert now == {"x": "cancelled", "b": waiting["b"]["status"]}


def test_discard_that_is_cancelled_at_once_still_ends_the_command_list(worktree, command_controller, started, discard,
                                                                      runs_of, finished_run):
    keys, _run_id = started([HOLD, WRITE])
    running_request(runs_of, keys["card"])

    discard(keys["card"])
    discard(keys["card"], "delete")

    assert ended(finished_run(keys["card"])) == ("interrupted", ["failed", "skipped"])
    assert not (worktree / "written.txt").exists()
