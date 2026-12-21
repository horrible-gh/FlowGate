"""Scenario: after two AI cards finished, the time machine takes the Flow back to the first card; both are pending again."""
from testkit import git, wait

ROOT = {"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "R"}
WORK_A = {"client_key": "tmp_a", "node_type": "document", "doc_type": "T", "label": "Work A"}
WORK_B = {"client_key": "tmp_b", "node_type": "document", "doc_type": "T", "label": "Work B"}


def test_time_machine_takes_the_flow_back_to_an_earlier_card(graph_run, ai_card, fake_cli, until_status, start_run,
                                                              node_status, run_state, failure_report):
    client, world, keys = graph_run([ROOT, WORK_A, WORK_B], [("tmp_r", "tmp_a"), ("tmp_a", "tmp_b")])
    flow_id, first, second = world["flow"]["group_id"], keys["tmp_a"], keys["tmp_b"]
    ai_card(client, world, first)
    ai_card(client, world, second)
    fake_cli.steps([{"kind": "card_result", "body": "First.\n", "files": {"first.txt": "1\n"}},
                    {"kind": "card_result", "body": "Second.\n", "files": {"second.txt": "2\n"}}])
    run_id = start_run(client, flow_id)
    try:
        until_status(client, flow_id, second, "done", timeout=60)
    except AssertionError as error:
        raise failure_report(client, flow_id, error) from None
    wait.until(lambda: (run_state(client, flow_id) or {}).get("status") != "running", timeout=25,
               message="the run did not settle after its last card")
    assert "second.txt" in git.run(["ls-tree", "-r", "--name-only", "HEAD"], world["worktree"])

    rewound = client.post(f"/api/v1/runs/{run_id}/nodes/{first}/time-machine", json_body={})

    assert rewound.status_code == 200, rewound.text
    assert (node_status(client, flow_id, first), node_status(client, flow_id, second)) == ("pending", "pending")
    tree = git.run(["ls-tree", "-r", "--name-only", "HEAD"], world["worktree"])
    assert "first.txt" not in tree and "second.txt" not in tree
