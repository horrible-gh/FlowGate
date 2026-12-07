"""Scenario: an AI card writes source and its report, the review AI passes it, and the confirmed gate merges and pushes it."""
from testkit import git

ROOT = {"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "R"}
WORK = {"client_key": "tmp_t", "node_type": "document", "doc_type": "T", "label": "Work"}
GATE = {"client_key": "tmp_g", "node_type": "gate", "label": "Gate"}


def test_reviewed_card_result_is_merged_and_pushed_at_the_gate(graph_run, ai_card, fake_cli, gate_settings, confirm_gate,
                                                               until_status, start_run, failure_report):
    client, world, keys = graph_run([ROOT, WORK, GATE], [("tmp_r", "tmp_t"), ("tmp_t", "tmp_g")])
    flow_id, card, gate = world["flow"]["group_id"], keys["tmp_t"], keys["tmp_g"]
    ai_card(client, world, card, review_count=1)
    gate_settings(client, flow_id, gate, merge_mode="merge", merge_target="origin", push=True)
    fake_cli.steps([{"kind": "card_result", "body": "Added the feature file.\n", "files": {"feature.txt": "feature\n"}},
                    {"kind": "review", "verdict": "pass", "comment": "Looks right."}])

    run_id = start_run(client, flow_id)
    try:
        until_status(client, flow_id, gate, "open")
    except AssertionError as error:
        raise failure_report(client, flow_id, error) from None
    decision = confirm_gate(client, run_id, gate, "e2e-confirm-1")

    assert decision["status"] == "succeeded", decision
    calls = fake_cli.invocations()
    assert [call["step"]["kind"] for call in calls] == ["card_result", "review"], calls
    assert all(call["status"] in (200, 201) and call["exit_code"] == 0 for call in calls), calls
    assert git.run(["show", "main:feature.txt"], world["remote"].bare) == "feature"
