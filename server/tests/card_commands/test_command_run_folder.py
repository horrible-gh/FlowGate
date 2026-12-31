"""The run folder of a command card run: its commands' temp folder is in it and it goes when the list ends."""
import pytest

from flowgate.card_commands import runner
from flowgate.infra.process import command_queue
from testkit import wait
from testkit.seed import card_commands, delivery_gate


@pytest.fixture
def tmp_root(flow, worktree):
    return delivery_gate.work_folder(flow) / "runtime"


@pytest.mark.parametrize("exit_code, status", [(0, "succeeded"), (3, "failed")])
def test_an_ended_run_used_its_own_temp_folder_and_left_nothing(client, flow_id, card, worktree, tmp_root,
                                                                command_controller, put_commands, finished_run,
                                                                exit_code, status):
    script = delivery_gate.write_temp_script(worktree)
    put_commands([{"command": f"python {script} {exit_code}"}])

    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")
    run = finished_run(card)

    assert run["status"] == status, run
    assert delivery_gate.reported_temp_dirs(worktree) == {
        str(tmp_root / f"card-{run['command_run_id']}" / "tmp")}
    assert list(tmp_root.iterdir()) == []


def test_a_run_stopped_at_its_time_limit_leaves_nothing(client, flow_id, card, worktree, tmp_root, command_controller,
                                                        put_commands, finished_run):
    card_commands.write_script(worktree, "hold.py")
    put_commands([{"command": "python hold.py", "timeout_seconds": 1}])

    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert finished_run(card)["results"][0]["status"] == "timed_out"
    assert list(tmp_root.iterdir()) == []


def test_a_run_without_a_worktree_makes_no_folder(client, flow, flow_id, card, command_controller, put_commands,
                                                  finished_run, storage_root):
    put_commands([{"command": "python ok.py"}])

    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert finished_run(card)["results"][0]["output_tail"].startswith("worktree_unavailable")
    assert not list(storage_root.rglob("work/runtime"))


def test_a_cancelled_command_leaves_nothing(client, flow_id, card, worktree, tmp_root, command_controller, put_commands,
                                            finished_run):
    card_commands.write_script(worktree, "hold.py")
    put_commands([{"command": "python hold.py", "timeout_seconds": 60}])
    started = client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs").json()["run"]
    folder = tmp_root / f"card-{started['command_run_id']}"
    wait.until((folder / "tmp").is_dir, timeout=30, message="the command did not start")

    command_queue.cancel_source(runner.source_ref(started["command_run_id"]))

    assert finished_run(card)["status"] == "failed"
    assert list(tmp_root.iterdir()) == []
