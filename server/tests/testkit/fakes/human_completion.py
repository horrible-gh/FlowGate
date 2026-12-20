"""The stand-ins of the human completion tests: a one-stage test card whose scenario a person approves."""
import pytest

from flowgate.flow.card.completion import human

NODE = {"node_key": "gn_test", "node_type": "document", "doc_type": "TS"}
DOC = {"doc_id": "f.g.0001-TS", "type_code": "TS", "revision_no": 0}
USER = {"decision_id": "dec_1", "actor_kind": "user", "actor_id": "u1", "action": "approve", "valid": True}


@pytest.fixture
def world(monkeypatch):
    state = {"status": "review", "instruction": None, "decision": USER, "checked": []}
    monkeypatch.setattr(human, "_document", lambda flow_id, node, slot: DOC if slot == "scenario" else None)
    monkeypatch.setattr(human.decision_repository, "valid_approval",
                        lambda flow_id, key, slot, doc: state["decision"] if doc else None)
    monkeypatch.setattr(human.outputs, "instruction_type", lambda flow_id, node: state["instruction"])
    monkeypatch.setattr(human.legacy, "active_run", lambda flow_id: {"run_id": "run_1"})
    monkeypatch.setattr(human.legacy, "node_run", lambda run_id, key: {"node_key": key, "status": state["status"]})
    monkeypatch.setattr(human.gates, "require_body", lambda doc: state["checked"].append("body"))
    monkeypatch.setattr(human.gates, "require_gates", lambda doc: state["checked"].append("gates"))
    return state
