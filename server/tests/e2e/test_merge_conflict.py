"""Scenario: the remote moved on with a conflicting change; the gate's merge is parked for review and nothing is overwritten."""
from testkit import git
from testkit.seed import delivery_gate, e2e

ROOT = {"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "R"}
CARD = {"client_key": "tmp_c", "node_type": "exec", "doc_type": None, "label": "Deliver"}
GATE = {"client_key": "tmp_g", "node_type": "gate", "label": "Gate"}


def test_conflicting_remote_change_parks_the_gate_decision_and_keeps_the_remote(graph_run, gate_settings, confirm_gate,
                                                                                until_status):
    client, world, keys = graph_run(
        [ROOT, CARD, GATE], [("tmp_r", "tmp_c"), ("tmp_c", "tmp_g")],
        commands={"tmp_c": [{"command": e2e.script_command("deliver.py")}]}, scripts=("deliver.py",))
    flow_id, gate = world["flow"]["group_id"], keys["tmp_g"]
    gate_settings(client, flow_id, gate, merge_mode="merge", merge_target="origin", push=True)
    started = client.post(f"/api/v1/flows/{flow_id}/runs", json_body={"revision_no": None})
    assert started.status_code == 201, started.text
    until_status(client, flow_id, gate, "open")
    theirs = delivery_gate.remote_commit(world["remote"], "main", "feature.txt", "remote side\n")

    decision = confirm_gate(client, started.json()["run"]["run_id"], gate, "e2e-confirm-1")

    assert decision["status"] == "recovery_required", decision
    assert git.run(["rev-parse", "refs/heads/main"], world["remote"].bare) == theirs
    assert git.run(["show", "main:feature.txt"], world["remote"].bare) == "remote side"
