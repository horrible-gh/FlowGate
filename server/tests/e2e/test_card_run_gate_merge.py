"""Scenario: a command card commits work on the Flow's branch, and the confirmed gate merges and pushes it to the remote."""
from testkit import git
from testkit.seed import e2e

ROOT = {"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "R"}
CARD = {"client_key": "tmp_c", "node_type": "exec", "doc_type": None, "label": "Deliver"}
GATE = {"client_key": "tmp_g", "node_type": "gate", "label": "Gate"}


def test_card_result_is_merged_and_pushed_when_the_gate_is_confirmed(graph_run, gate_settings, confirm_gate,
                                                                      until_status):
    client, world, keys = graph_run(
        [ROOT, CARD, GATE], [("tmp_r", "tmp_c"), ("tmp_c", "tmp_g")],
        commands={"tmp_c": [{"command": e2e.script_command("deliver.py")}]}, scripts=("deliver.py",))
    flow_id, gate = world["flow"]["group_id"], keys["tmp_g"]
    gate_settings(client, flow_id, gate, merge_mode="merge", merge_target="origin", push=True)

    started = client.post(f"/api/v1/flows/{flow_id}/runs", json_body={"revision_no": None})
    assert started.status_code == 201, started.text
    until_status(client, flow_id, gate, "open")
    decision = confirm_gate(client, started.json()["run"]["run_id"], gate, "e2e-confirm-1")

    assert decision["status"] == "succeeded", decision
    assert git.run(["show", "main:feature.txt"], world["remote"].bare) == "feature"
