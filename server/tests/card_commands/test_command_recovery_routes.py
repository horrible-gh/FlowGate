from flowgate.card_commands import engine, runner
from flowgate.infra.process import command_queue, command_runs

from testkit import wait
from testkit.seed import card_commands

OK = {"command": "python ok.py"}


def left_with_requests(flow, user, folder):
    """Four command cards each left running by a server that ended: two of them with a request a dead server had
    claimed, two with a request still waiting in the queue. Returns ``(card keys, requests)``."""
    keys = card_commands.command_cards(flow, user, 4)
    dead = card_commands.dead_server()
    left = [card_commands.left_running(flow, key) for key in keys]
    claimed = [card_commands.queue_request(run["command_run_id"], folder, owner=f"{dead}#claim") for run in left[:2]]
    waiting = [card_commands.queue_request(run["command_run_id"], folder) for run in left[2:]]
    assert [request["status"] for request in claimed] == ["running", "running"]
    return keys, claimed + waiting


def test_restart_ends_the_requests_of_a_dead_server_at_once_and_none_starts_again(flow, admin_user, tmp_path):
    _keys, requests = left_with_requests(flow, admin_user, tmp_path)

    assert engine.cancel_left_requests() == 4

    for request in requests:
        ended = card_commands.request_of(request["run_id"])
        assert ended["status"] in ("cancelled", "failed") and ended["requeue_count"] == 0, ended
    assert command_queue.dispatch_once() == 0
    assert command_queue.maintain()["requeued"] == 0


def test_recovery_after_the_requests_ended_closes_every_left_run_as_interrupted(client, flow, flow_id, admin_user,
                                                                               tmp_path):
    keys, _requests = left_with_requests(flow, admin_user, tmp_path)
    engine.cancel_left_requests()

    assert engine.recover() == 4

    for key in keys:
        run = client.get(f"/api/v1/flows/{flow_id}/nodes/{key}/command-runs").json()["runs"][0]
        assert run["status"] == "interrupted", run
        assert run["results"][0]["output_tail"] == runner.INTERRUPTED_TEXT


def test_the_queue_request_of_a_running_card_command_carries_the_run(client, flow_id, card, worktree, command_controller,
                                                                put_commands, finished_run):
    card_commands.write_script(worktree, "hold.py")
    put_commands([{"command": "python hold.py"}])
    started = client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs").json()["run"]
    source = runner.source_ref(started["command_run_id"])

    request = wait.until(lambda: next(iter(command_runs.by_source(source)), None), timeout=30,
                         message="the command was not queued")

    assert request["source_ref"] == f"card:{started['command_run_id']}"
    card_commands.release_scripts(worktree)
    assert finished_run(card)["status"] == "succeeded"


def test_a_card_command_whose_owner_went_away_is_worded_as_interrupted(client, flow_id, card, worktree,
                                                                       command_controller, lost_process_owner,
                                                                       put_commands, finished_run):
    card_commands.write_script(worktree, "ok.py")
    put_commands([OK, OK])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    run = finished_run(card)

    first, second = run["results"]
    assert (run["status"], first["status"], first["error_code"]) == ("failed", "failed", "command_interrupted"), run
    assert first["output_tail"] == runner.INTERRUPTED_TEXT
    assert second["status"] == "skipped"
