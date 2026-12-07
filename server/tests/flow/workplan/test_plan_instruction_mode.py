"""The instruction choice of a card (``instruction_mode``): which steps carry it, how a change is read against the earlier body,
and what an omitted instruction does to the counts."""
import pytest


def wp():
    from flowgate.flow.workplan.plan import service

    return service


def step(card, role="instruction", mode="absent", kind="T", **extra):
    out = {"key": card, "card_id": card, "type": kind if role == "instruction" else kind + "R", "pair_role": role}
    if mode != "absent" and mode is not None:
        out["instruction_mode"] = mode
    return {**out, **extra}


def test_mode_changes_compare_cards_and_count_no_field_as_use():
    previous = {"steps": [step("a"), step("a", "result"), step("b", mode="omit"), step("c", mode="use")]}
    plan = {"steps": [step("a", mode="use"), step("a", "result"), step("b", mode="use"), step("c"), step("new", mode="omit")]}

    changes = wp().instruction_mode_changes(previous, plan)

    assert [(i, s["card_id"]) for i, s in changes] == [(2, "b")]
    assert wp().instruction_mode_changes(None, plan) == []
    [error] = wp().instruction_mode_started_errors(changes, {"b"})
    assert (error["code"], error["loc"], error["params"]["value"]) == ("instruction_mode_started", "steps[2].instruction_mode", "b")
    assert wp().instruction_mode_started_errors(changes, {"a"}) == []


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
    previous = {"steps": [design("D", "d"), design("P", "p", "omit")]}
    current = {"steps": [design("D", "d", "omit"), design("P", "p", "omit")]}
    assert [(i, s["card_id"]) for i, s in wp().instruction_mode_changes(previous, current)] == [(0, "d")]


def test_a_choice_the_plan_made_for_a_card_and_then_dropped_is_written_back_as_use():
    previous = {"steps": [step("a", mode="omit"), step("b"), step("c", mode="use")]}
    plan = {"steps": [step("a", x_note=1), step("b"), {**step("c"), "instruction_mode": None}, step("n")]}

    out = wp().instruction_mode_defaults(previous, plan)

    assert [s.get("instruction_mode", "-") for s in out["steps"]] == ["use", "-", "use", "-"]
    assert list(out["steps"][0]) == ["key", "card_id", "type", "pair_role", "instruction_mode", "x_note"]
    assert "instruction_mode" not in plan["steps"][0]
    assert wp().instruction_mode_defaults({"steps": [step("a")]}, plan) is plan
    assert wp().instruction_mode_defaults(None, plan) is plan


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
