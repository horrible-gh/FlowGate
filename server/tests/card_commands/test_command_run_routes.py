from pathlib import Path

import pytest

from testkit.seed import card_commands, interaction_chat

OK = {"command": "python ok.py"}
FAIL = {"command": "python fail.py"}


def error_of(response) -> dict:
    body = response.json()
    assert body.get("ok") is False, body
    return body["error"]


def test_history_of_card_that_never_ran_is_empty(client, flow_id, card):
    response = client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 200, response.text
    assert response.json()["runs"] == []


def test_history_without_login_is_unauthorized(anonymous_client, flow_id, card):
    response = anonymous_client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 401, response.text
    assert response.json() == {"detail": "Not authenticated"}


def test_history_with_worker_token_is_refused(worker_client, flow_id, card):
    response = worker_client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 403, response.text
    assert error_of(response)["code"] == "token_kind_not_allowed"


def test_history_without_project_role_is_denied(outsider_client, flow_id, card):
    response = outsider_client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 403, response.text
    assert response.json() == {"detail": "Forbidden"}


def test_history_of_card_that_is_not_a_command_card_is_conflict(client, plain):
    other_flow, other_card = plain

    response = client.get(f"/api/v1/flows/{other_flow}/nodes/{other_card}/command-runs")

    assert response.status_code == 409, response.text
    assert error_of(response)["code"] == "node_not_command_card"


def test_history_of_unknown_card_is_not_found(client, flow_id, card):
    response = client.get(f"/api/v1/flows/{flow_id}/nodes/node_missing/command-runs")

    assert response.status_code == 404, response.text
    assert error_of(response)["code"] == "node_not_found"


def test_run_without_login_is_unauthorized(anonymous_client, flow_id, card):
    response = anonymous_client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 401, response.text
    assert response.json() == {"detail": "Not authenticated"}


def test_run_with_worker_token_is_refused(worker_client, flow_id, card):
    response = worker_client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 403, response.text
    assert error_of(response)["code"] == "token_kind_not_allowed"


def test_run_as_viewer_is_denied_and_records_nothing(viewer_client, client, flow_id, card):
    response = viewer_client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 403, response.text
    assert error_of(response)["code"] == "flow_access_denied"
    assert client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs").json()["runs"] == []


def test_run_of_card_that_is_not_a_command_card_is_conflict(client, plain):
    other_flow, other_card = plain

    response = client.post(f"/api/v1/flows/{other_flow}/nodes/{other_card}/command-runs")

    assert response.status_code == 409, response.text
    assert error_of(response)["code"] == "node_not_command_card"


def test_run_of_unknown_card_is_not_found(client, flow_id, card):
    response = client.post(f"/api/v1/flows/{flow_id}/nodes/node_missing/command-runs")

    assert response.status_code == 404, response.text
    assert error_of(response)["code"] == "node_not_found"


def test_run_without_command_tables_is_unavailable(no_command_tables, client, flow_id, card):
    response = client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 409, response.text
    assert error_of(response)["code"] == "command_cards_unavailable"


def test_run_of_disposed_flow_is_refused(client, flow, flow_id, card):
    interaction_chat.dispose_flow(flow)

    response = client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 409, response.text
    assert error_of(response)["code"] == "flow_disposed"


def test_run_without_commands_succeeds_with_nothing_to_do(client, flow_id, card, worktree, command_controller,
                                                          finished_run):
    response = client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 202, response.text
    assert response.json()["run"]["total"] == 0
    run = finished_run(card)
    assert (run["status"], run["total"], run["succeeded"], run["stopped_at"]) == ("succeeded", 0, 0, None)


def test_run_succeeds_and_records_every_command(client, flow_id, card, worktree, command_controller, put_commands,
                                                finished_run):
    card_commands.write_script(worktree, "ok.py")
    put_commands([OK, OK])

    response = client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 202, response.text
    started = response.json()["run"]
    assert (started["run_no"], started["trigger"], started["total"]) == (1, "manual", 2)
    run = finished_run(card)
    assert (run["status"], run["succeeded"], run["stopped_at"]) == ("succeeded", 2, None)
    assert [r["status"] for r in run["results"]] == ["succeeded", "succeeded"]
    assert run["results"][0]["exit_code"] == 0 and "ok" in run["results"][0]["output_tail"]
    assert run["finished_at"] and run["requested_by"]


def test_run_stops_at_the_first_failure_by_default(client, flow_id, card, worktree, command_controller, put_commands,
                                                   finished_run):
    for name in ("ok.py", "fail.py"):
        card_commands.write_script(worktree, name)
    put_commands([OK, FAIL, OK])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    run = finished_run(card)

    assert (run["status"], run["succeeded"], run["stopped_at"]) == ("failed", 1, 2)
    assert [r["status"] for r in run["results"]] == ["succeeded", "failed", "skipped"]
    assert run["results"][1]["exit_code"] == 3 and "bad" in run["results"][1]["output_tail"]


def test_run_continues_after_a_failure_when_asked_and_ends_partial(client, flow_id, card, worktree,
                                                                    command_controller, put_commands, finished_run):
    for name in ("ok.py", "fail.py"):
        card_commands.write_script(worktree, name)
    put_commands([{**FAIL, "on_failure": "continue"}, OK])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    run = finished_run(card)

    assert (run["status"], run["succeeded"], run["stopped_at"]) == ("partial", 1, None)
    assert [r["status"] for r in run["results"]] == ["failed", "succeeded"]


def test_run_marks_a_missing_program_as_failed(client, flow_id, card, worktree, command_controller, put_commands,
                                               finished_run):
    put_commands([{"command": "no_such_program_xyz --flag"}])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    run = finished_run(card)

    assert (run["status"], run["stopped_at"]) == ("failed", 1)
    assert run["results"][0]["output_tail"].startswith("program_not_found")


def test_run_marks_a_missing_folder_as_failed(client, flow_id, card, worktree, command_controller, put_commands,
                                              finished_run):
    put_commands([{"command": "python ok.py", "cwd": "no_such_folder"}])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    run = finished_run(card)

    assert (run["status"], run["results"][0]["status"], run["results"][0]["exit_code"]) == ("failed", "failed", None)


def test_run_marks_a_command_over_its_time_limit_as_timed_out(client, flow_id, card, worktree, command_controller,
                                                              put_commands, finished_run):
    card_commands.write_script(worktree, "hold.py")
    put_commands([{"command": "python hold.py", "timeout_seconds": 1}])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    run = finished_run(card)

    assert (run["status"], run["results"][0]["status"]) == ("failed", "timed_out")


def test_run_masks_secret_looking_values_in_the_output(client, flow_id, card, worktree, command_controller,
                                                       put_commands, finished_run):
    card_commands.write_script(worktree, "secret.py")
    put_commands([{"command": "python secret.py"}])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    run = finished_run(card)

    output = run["results"][0]["output_tail"]
    assert "abc123secret" not in output and "token=" in output


def test_run_keeps_the_end_of_a_long_output_and_says_it_was_cut(client, flow_id, card, worktree, command_controller,
                                                                put_commands, finished_run):
    for name in ("ok.py", "long.py"):
        card_commands.write_script(worktree, name)
    put_commands([OK, {"command": "python long.py"}])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    short, long = finished_run(card)["results"]

    assert short["output_truncated"] is False
    assert long["output_truncated"] is True
    assert len(long["output_tail"]) == 4000
    assert "first line" not in long["output_tail"] and long["output_tail"].rstrip().endswith("last line")


def test_run_hands_shell_words_to_the_program_as_plain_arguments(client, flow_id, card, worktree, command_controller,
                                                                 put_commands, finished_run):
    card_commands.write_script(worktree, "argv.py")
    put_commands([{"command": "python argv.py a && b $(c) > out.txt"}])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    run = finished_run(card)

    assert (run["status"], run["results"][0]["status"]) == ("succeeded", "succeeded")
    assert "['a', '&&', 'b', '$(c)', '>', 'out.txt']" in run["results"][0]["output_tail"]
    assert not (Path(worktree) / "out.txt").exists()


def test_run_starts_while_one_is_going_on_is_conflict_and_the_list_is_locked(client, flow_id, card, worktree,
                                                                             command_controller, put_commands,
                                                                             finished_run):
    card_commands.write_script(worktree, "hold.py")
    put_commands([{"command": "python hold.py"}])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    second = client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")
    changed = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": [OK]})
    read = client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands")
    card_commands.release_scripts(worktree)
    run = finished_run(card)

    assert second.status_code == 409, second.text
    assert error_of(second)["code"] == "commands_running"
    assert changed.status_code == 409, changed.text
    assert error_of(changed)["code"] == "commands_running"
    assert read.json()["running"] is True
    assert run["status"] == "succeeded"


def test_runs_are_numbered_and_listed_newest_first(client, flow_id, card, worktree, command_controller, put_commands,
                                                   finished_run):
    card_commands.write_script(worktree, "ok.py")
    put_commands([OK])
    for _ in range(2):
        client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")
        finished_run(card)

    response = client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    assert response.status_code == 200, response.text
    assert [run["run_no"] for run in response.json()["runs"]] == [2, 1]


def test_read_after_a_run_shows_its_summary(client, flow_id, card, worktree, command_controller, put_commands,
                                            finished_run):
    card_commands.write_script(worktree, "ok.py")
    put_commands([OK])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")
    finished_run(card)

    response = client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands")

    assert response.status_code == 200, response.text
    last = response.json()["last_run"]
    assert (last["status"], last["run_no"], last["total"], last["current"]) == ("succeeded", 1, 1, None)
    assert response.json()["running"] is False


def test_run_in_a_project_without_a_source_folder_fails_on_its_first_command(client, flow_id, card, put_commands,
                                                                             command_controller, finished_run):
    put_commands([OK])
    client.post(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")

    run = finished_run(card)

    assert (run["status"], run["results"][0]["status"]) == ("failed", "failed")
