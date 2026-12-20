"""A person's approval of a one-stage test card's scenario completes the card (``completion.human.evidence``).

The scenario is the test card's result (no TSR is made), so it is the human-approved result once the node has run.
A two-stage card's scenario is its instruction, a scenario approved before the node ran is no result, and a
system decision is no person's approval."""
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


@pytest.mark.parametrize("status", ["review", "done"])
def test_scenario_approved_after_the_run_is_the_result(world, status):
    world["status"] = status
    found = human.evidence("f.g", NODE)
    assert found and found["doc"] is DOC and found["decision"] is USER
    assert world["checked"] == ["body"]          # judged on its body alone, as a TSR is


@pytest.mark.parametrize("status", ["pending", "open"])
def test_scenario_before_the_run_has_a_result_is_no_result(world, status):
    world["status"] = status
    assert human.evidence("f.g", NODE) is None


def test_two_stage_scenario_is_the_instruction(world):
    world["instruction"] = "TS"
    assert human.evidence("f.g", NODE) is None


def test_system_decision_is_no_persons_approval(world):
    world["decision"] = {**USER, "actor_kind": "system"}
    assert human.evidence("f.g", NODE) is None
