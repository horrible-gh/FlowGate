"""Scenario: Stop ends the AI process of a running card and idles the run; Resume runs the card again to its end."""
from testkit import wait

ROOT = {"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "R"}
WORK = {"client_key": "tmp_t", "node_type": "document", "doc_type": "T", "label": "Work"}


def test_stop_ends_the_ai_process_and_resume_runs_the_card_again(graph_run, ai_card, fake_cli, e2e_runtime, until_status,
                                                                 node_status, start_run, failure_report):
    client, world, keys = graph_run([ROOT, WORK], [("tmp_r", "tmp_t")])
    flow_id, card = world["flow"]["group_id"], keys["tmp_t"]
    ai_card(client, world, card)
    hold = e2e_runtime / "release.flag"
    fake_cli.steps([{"kind": "card_result", "body": "Held.\n", "hold_until": str(hold)},
                    {"kind": "card_result", "body": "Done.\n", "files": {"feature.txt": "feature\n"}}])
    run_id = start_run(client, flow_id)
    try:
        wait.until(lambda: fake_cli.started >= 1, timeout=25, message="the CLI was not started")
    except AssertionError as error:
        raise failure_report(client, flow_id, error) from None

    stopped = client.post(f"/api/v1/runs/{run_id}/stop", json_body={})

    assert stopped.status_code == 200, stopped.text
    assert (stopped.json()["run"]["status"], stopped.json()["run"]["idle_reason"]) == ("idle", "stopped"), stopped.text
    assert node_status(client, flow_id, card) == "pending"
    assert fake_cli.invocations() == []        # the held process was killed before it could register anything

    resumed = client.post(f"/api/v1/runs/{run_id}/resume", json_body={})

    assert resumed.status_code == 200, resumed.text
    try:
        until_status(client, flow_id, card, "done")
    except AssertionError as error:
        raise failure_report(client, flow_id, error) from None
    assert fake_cli.started == 2
    assert [call["step"]["body"] for call in fake_cli.invocations()] == ["Done.\n"]

