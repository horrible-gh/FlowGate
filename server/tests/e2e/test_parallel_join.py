"""Scenario: two AI cards run side by side on their own lines, a join card merges them and the gate publishes both results."""
from testkit import git, seed

ROOT = {"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "R"}
WORK_A = {"client_key": "tmp_a", "node_type": "document", "doc_type": "T", "label": "Work A"}
WORK_B = {"client_key": "tmp_b", "node_type": "document", "doc_type": "T", "label": "Work B"}
JOIN = {"client_key": "tmp_j", "node_type": "join", "doc_type": None, "label": "Join"}
GATE = {"client_key": "tmp_g", "node_type": "gate", "label": "Gate"}
EDGES = [("tmp_r", "tmp_a"), ("tmp_r", "tmp_b"), ("tmp_a", "tmp_j"), ("tmp_b", "tmp_j"), ("tmp_j", "tmp_g")]


def test_results_of_parallel_lines_are_joined_and_published_together(graph_run, ai_card, fake_cli, second_cli,
                                                                     gate_settings, confirm_gate, until_status,
                                                                     start_run, failure_report):
    provider_b = seed.providers.register_provider(cli_command=second_cli.command)
    client, world, keys = graph_run([ROOT, WORK_A, WORK_B, JOIN, GATE], EDGES)
    flow_id, gate = world["flow"]["group_id"], keys["tmp_g"]
    ai_card(client, world, keys["tmp_a"])
    ai_card(client, world, keys["tmp_b"], provider=provider_b["id"])
    gate_settings(client, flow_id, gate, merge_mode="merge", merge_target="origin", push=True)
    fake_cli.steps([{"kind": "card_result", "body": "Line A.\n", "files": {"line_a.txt": "a\n"}}])
    second_cli.steps([{"kind": "card_result", "body": "Line B.\n", "files": {"line_b.txt": "b\n"}}])

    run_id = start_run(client, flow_id)
    try:
        until_status(client, flow_id, gate, "open")
    except AssertionError as error:
        raise failure_report(client, flow_id, error) from None
    decision = confirm_gate(client, run_id, gate, "e2e-confirm-1")

    assert decision["status"] == "succeeded", decision
    assert len(fake_cli.invocations()) == 1 and len(second_cli.invocations()) == 1
    assert git.run(["show", "main:line_a.txt"], world["remote"].bare) == "a"
    assert git.run(["show", "main:line_b.txt"], world["remote"].bare) == "b"
