"""Card structure and card identity of a work plan body in ``validate`` and ``load_body``: a mixed order is a plan, a broken card is
not, and every step carries a ``card_id`` that survives renumbering."""
import copy
import json

import pytest


@pytest.fixture(autouse=True)
def bound_store(store):
    """The database the service functions read the type registry and the AI settings from."""


def wp():
    from flowgate.flow.workplan.plan import service

    return service


def make_body(counts, order=None, *, card_ids=True):
    """A canonical body for ``counts``; ``order`` lists the keys of the cards (instruction or single steps) in plan order."""
    service = wp()
    quantities = {code: {"unit": service.WORK_PLAN_TYPE_UNITS[code], "count": count} for code, count in counts.items()}
    steps = service.expand_steps(list(counts), quantities)
    if order is not None:
        by_key = {step["key"]: step for step in steps}
        steps = [by_key[k] for key in order for k in ((key, by_key[key]["pair_key"]) if by_key[key]["pair_role"] == "instruction"
                                                      else (key,))]
    if not card_ids:
        for step in steps:
            step.pop("card_id", None)
    return {"wp_version": 2, "binding": "advisory", "counted_types": list(counts), "quantities": quantities,
            "provider_candidates": [], "defaults": {"provider_id": None, "note": ""}, "steps": steps}


def codes_of(body):
    with pytest.raises(wp().WorkPlanValidationError) as raised:
        wp().validate(body)
    return [error["code"] for error in raised.value.errors]


def test_a_mixed_order_is_a_valid_plan_and_keeps_its_order():
    body = make_body({"N": 1, "T": 2}, order=["T#1", "N#1", "T#2"])

    validated = wp().validate(body)

    assert [step["key"] for step in validated["steps"]] == ["T#1", "TR#1", "N#1", "NR#1", "T#2", "TR#2"]


def test_a_legacy_fixed_order_body_reads_the_card_id_as_the_key():
    validated = wp().validate(make_body({"D": 1, "T": 2, "TS": 1}, card_ids=False))

    assert [(s["key"], s["card_id"]) for s in validated["steps"]] == [
        ("D#1", "D#1"), ("T#1", "T#1"), ("TR#1", "T#1"), ("T#2", "T#2"), ("TR#2", "T#2"), ("TS#1", "TS#1"), ("TSR#1", "TS#1")]
    assert list(validated["steps"][0])[:2] == ["key", "card_id"]


def test_a_set_split_by_another_card_is_refused():
    body = make_body({"N": 1, "T": 1})
    steps = {s["key"]: s for s in body["steps"]}
    body["steps"] = [steps["T#1"], steps["N#1"], steps["NR#1"], steps["TR#1"]]

    assert "pair_not_adjacent" in codes_of(body)


def test_a_result_before_its_instruction_is_refused():
    body = make_body({"T": 1})
    body["steps"] = list(reversed(body["steps"]))

    assert "pair_not_adjacent" in codes_of(body)


def test_ordinals_inside_one_type_must_run_in_order():
    assert "ordinal_order_invalid" in codes_of(make_body({"T": 2}, order=["T#2", "T#1"]))


def test_fewer_steps_than_the_quantity_keeps_its_own_code():
    body = make_body({"D": 2})
    body["steps"] = body["steps"][:1]

    assert codes_of(body) == ["steps_quantity_mismatch"]


def test_cards_that_overtake_each_other_are_renumbered_but_keep_their_card_ids():
    body = make_body({"T": 2})
    a_instruction, a_result, b_instruction, b_result = copy.deepcopy(body["steps"])
    for step, key, pair, ordinal in ((b_instruction, "T#1", "TR#1", 1), (b_result, "TR#1", "T#1", 1),
                                     (a_instruction, "T#2", "TR#2", 2), (a_result, "TR#2", "T#2", 2)):
        step.update(key=key, pair_key=pair, ordinal=ordinal)
    body["steps"] = [b_instruction, b_result, a_instruction, a_result]

    validated = wp().validate(body)

    assert [(s["key"], s["card_id"]) for s in validated["steps"]] == [
        ("T#1", "T#2"), ("TR#1", "T#2"), ("T#2", "T#1"), ("TR#2", "T#1")]


@pytest.mark.parametrize("bad", ["", "retired:r0:T#1", "x" * 65, "has space", 7])
def test_a_card_id_that_breaks_the_format_is_refused(bad):
    body = make_body({"D": 1})
    body["steps"][0]["card_id"] = bad

    assert "card_id_invalid" in codes_of(body)


def test_two_cards_cannot_share_a_card_id():
    body = make_body({"D": 2})
    body["steps"][1]["card_id"] = body["steps"][0]["card_id"]

    assert "card_id_duplicate" in codes_of(body)


def test_the_instruction_and_the_result_of_a_set_share_one_card_id():
    body = make_body({"T": 1})
    body["steps"][1]["card_id"] = "c_other"

    assert "card_id_pair_mismatch" in codes_of(body)


def test_a_body_where_only_some_steps_have_a_card_id_is_not_a_legacy_body():
    body = make_body({"D": 2})
    body["steps"][1].pop("card_id")

    assert codes_of(body) == ["card_id_missing"]


def test_a_stored_body_with_only_some_card_ids_cannot_be_read(tmp_path):
    body = make_body({"D": 2})
    body["steps"][1].pop("card_id")
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(body), encoding="utf-8")

    with pytest.raises(wp().WorkPlanUnreadable) as raised:
        wp().load_body(path)

    assert raised.value.reason == "schema_invalid"


def test_reading_a_legacy_file_fills_the_card_ids_in_memory_and_never_rewrites_the_file(tmp_path):
    raw = json.dumps(make_body({"T": 1}, card_ids=False))
    path = tmp_path / "plan.json"
    path.write_text(raw, encoding="utf-8")

    loaded = wp().load_body(path)

    assert [s["card_id"] for s in loaded["steps"]] == ["T#1", "T#1"]
    assert path.read_text(encoding="utf-8") == raw
    assert (wp().body_stores_card_ids(json.loads(raw)), wp().body_stores_card_ids(loaded)) == (False, True)


def test_the_worked_example_is_a_mixed_order_that_carries_card_ids():
    example = wp().contract_example()

    assert [s["key"] for s in example["steps"]] == ["T#1", "TR#1", "D#1", "TS#1", "TSR#1", "T#2", "TR#2", "TS#2", "TSR#2"]
    assert all(s.get("card_id") for s in example["steps"])
    assert wp().validate(copy.deepcopy(example)) == example


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_the_template_rules_describe_the_mixed_order_and_the_card_id(locale):
    payload = wp().template_payload(locale)
    text = "\n".join(payload["rules"])

    assert "card_id" in text and "순서까지 같아야" not in text and "in the same order" not in text
    assert payload["contract"]["optional_step_fields"] == ["card_id", "instruction_mode"]
