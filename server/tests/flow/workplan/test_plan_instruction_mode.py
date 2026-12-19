"""The instruction choice of a card (``instruction_mode``): which steps carry it and what an omitted instruction does to
the counts."""
import pytest


def wp():
    from flowgate.flow.workplan.plan import service

    return service


def step(card, role="instruction", mode="absent", kind="T", **extra):
    out = {"key": card, "card_id": card, "type": kind if role == "instruction" else kind + "R", "pair_role": role}
    if mode != "absent" and mode is not None:
        out["instruction_mode"] = mode
    return {**out, **extra}


def test_the_choice_belongs_to_n_t_instructions_and_design_steps_only():
    def design(kind, card="c", mode="absent"):
        return step(card, "single", mode, kind, key=f"{kind}#1", type=kind)

    def pair(kind, role):
        return {"key": f"{kind}#1", "card_id": "c", "type": kind, "pair_role": role}

    allowed = [design(kind) for kind in ("D", "P", "L", "DB")] + [pair("N", "instruction"), pair("T", "instruction")]
    refused = [design("DS"), pair("TS", "instruction"), pair("T2", "instruction"), pair("TR", "result"), pair("D", "instruction")]

    assert all(wp().instruction_mode_allowed(s) for s in allowed)
    assert not any(wp().instruction_mode_allowed(s) for s in refused)
    assert not wp().instruction_omitted(design("D", mode="omit"))
    assert wp().totals({"steps": [design("D", mode="omit")]})["steps"] == 1


def test_an_omitted_instruction_is_left_out_of_the_step_count_the_unassigned_count_and_the_assignment_summary():
    omitted = step("a", mode="omit", provider_id="aip_opus", locked=False)
    kept = step("b", mode="use", provider_id="aip_opus", locked=False)
    unassigned = step("c", provider_id=None, locked=False)
    unassigned_omitted = step("d", mode="omit", provider_id=None, locked=False)
    body = {"steps": [omitted, kept, unassigned, unassigned_omitted], "quantities": {}, "provider_candidates": []}

    assert wp().instruction_omitted(omitted) and not wp().instruction_omitted(kept)
    assert wp().totals(body)["steps"] == 2
    assert wp().unassigned_step_count(body) == 1
    assert wp().assignment_summary(body) == [{"provider_id": "aip_opus", "display_name": "aip_opus", "step_count": 1}]
