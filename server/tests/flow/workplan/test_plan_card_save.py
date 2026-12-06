"""The card-id save contract of a work plan (``assign_card_ids``): which sent ids are kept, which are refused, and which the server
assigns, measured against the body the save replaces."""
import copy

import pytest


@pytest.fixture(autouse=True)
def bound_store(store):
    """The database the service functions read the type registry and the AI settings from."""


def wp():
    from flowgate.flow.workplan.plan import service

    return service


def make_body(counts, order=None, *, card_ids=True):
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


def with_ids(body, ids):
    """``body`` with the card of each key in ``ids`` named by the given id (a set shares it)."""
    for step in body["steps"]:
        card_key = step["pair_key"] if step["pair_role"] == "result" else step["key"]
        if card_key in ids:
            step["card_id"] = ids[card_key]
    return body


def renumbered(steps):
    """Keys and ordinals by position, the way the editor renumbers after cards move."""
    out, seen = [], {}
    for step in (copy.deepcopy(s) for s in steps):
        if step["pair_role"] == "result":
            instruction = out[-1]
            step.update(key=f"{step['type']}#{instruction['ordinal']}", ordinal=instruction["ordinal"], pair_key=instruction["key"])
            instruction["pair_key"] = step["key"]
        else:
            seen[step["type"]] = seen.get(step["type"], 0) + 1
            step.update(key=f"{step['type']}#{seen[step['type']]}", ordinal=seen[step["type"]])
        out.append(step)
    return out


def refused(sent, previous):
    with pytest.raises(wp().WorkPlanValidationError) as raised:
        wp().assign_card_ids(sent, previous)
    return raised.value


def test_an_existing_card_that_lost_its_id_is_refused():
    previous = wp().validate(make_body({"D": 2}))
    sent = copy.deepcopy(previous)
    sent["steps"][1].pop("card_id")

    assert [e["code"] for e in refused(sent, previous).errors] == ["card_id_missing"]


def test_a_card_id_the_previous_body_never_had_is_refused():
    previous = wp().validate(make_body({"D": 1}))

    error = refused(make_body({"D": 2}), previous)

    assert [e["code"] for e in error.errors] == ["card_id_unknown"] and error.errors[0]["params"]["value"] == "D#2"


def test_a_card_whose_type_changed_is_refused():
    previous = wp().validate(make_body({"D": 1, "P": 1}))
    sent = copy.deepcopy(previous)
    p_step = next(s for s in sent["steps"] if s["type"] == "P")
    d_step = next(s for s in sent["steps"] if s["type"] == "D")
    p_step["card_id"], d_step["card_id"] = d_step["card_id"], p_step["card_id"]

    assert {e["code"] for e in refused(sent, previous).errors} == {"card_id_type_changed"}


def test_new_cards_get_a_server_id_and_a_set_shares_it():
    previous = wp().validate(make_body({"T": 1}))
    sent = copy.deepcopy(previous)
    sent["quantities"]["T"]["count"] = 2
    added = [s for s in wp().expand_steps(["T"], sent["quantities"]) if s["ordinal"] == 2]
    for step in added:
        step.pop("card_id")
    sent["steps"] = sent["steps"] + added

    assigned = wp().assign_card_ids(sent, previous)

    ids = {s["key"]: s["card_id"] for s in assigned["steps"]}
    assert ids["T#1"] == ids["TR#1"] == "T#1"
    assert ids["T#2"].startswith("c_") and ids["T#2"] == ids["TR#2"]
    assert wp().validate(assigned)["steps"][2]["card_id"] == ids["T#2"]


def test_a_legacy_fixed_order_body_without_ids_inherits_the_ids_of_the_same_keys():
    previous = wp().validate(with_ids(make_body({"D": 1, "T": 1}), {"T#1": "c_knowncard01"}))

    assigned = wp().assign_card_ids(make_body({"D": 2, "T": 1}, card_ids=False), previous)

    ids = {s["key"]: s["card_id"] for s in assigned["steps"]}
    assert ids["D#1"] == "D#1" and ids["T#1"] == ids["TR#1"] == "c_knowncard01"
    assert ids["D#2"].startswith("c_") and ids["D#2"] != "c_knowncard01"


def test_a_reordered_body_without_ids_is_refused_instead_of_guessed():
    previous = wp().validate(make_body({"D": 1, "T": 1}))
    sent = make_body({"D": 1, "T": 1}, order=["T#1", "D#1"], card_ids=False)

    assert {e["code"] for e in refused(sent, previous).errors} == {"card_id_missing"}


def test_creation_keeps_the_ids_that_were_sent_and_fills_the_missing_ones():
    sent = make_body({"D": 2})
    sent["steps"][0]["card_id"] = "c_fromclient1"
    sent["steps"][1].pop("card_id")

    assigned = wp().assign_card_ids(sent, None)

    assert assigned["steps"][0]["card_id"] == "c_fromclient1" and assigned["steps"][1]["card_id"].startswith("c_")


def test_a_new_card_moved_ahead_of_an_existing_card_of_its_type_gets_a_server_id():
    previous = wp().validate(with_ids(make_body({"T": 1}), {"T#1": "c_a"}))
    new_card = [wp().make_step("T", 99, "TR#99", "instruction"), wp().make_step("TR", 99, "T#99", "result")]
    for step in new_card:
        step.pop("card_id")
    sent = copy.deepcopy(previous)
    sent["quantities"]["T"]["count"] = 2
    sent["steps"] = renumbered(new_card + previous["steps"])

    assigned = wp().assign_card_ids(sent, previous)

    ids = [(s["key"], s["card_id"]) for s in assigned["steps"]]
    new_id = ids[0][1]
    assert new_id.startswith("c_") and new_id != "c_a"
    assert ids == [("T#1", new_id), ("TR#1", new_id), ("T#2", "c_a"), ("TR#2", "c_a")]
    assert wp().validate(assigned)["steps"] == assigned["steps"]


def test_a_reused_key_whose_previous_card_is_not_sent_is_still_a_lost_id():
    previous = wp().validate(with_ids(make_body({"T": 2}), {"T#1": "c_a", "T#2": "c_b"}))
    sent = copy.deepcopy(previous)
    sent["steps"] = renumbered(previous["steps"][2:] + previous["steps"][:2])
    sent["steps"][0].pop("card_id")
    sent["steps"][1].pop("card_id")

    assert {e["code"] for e in refused(sent, previous).errors} == {"card_id_missing"}


def test_a_card_of_another_type_does_not_vouch_for_a_lost_id():
    previous = wp().validate(with_ids(make_body({"D": 1, "T": 1}), {"D#1": "c_d", "T#1": "c_a"}))
    sent = copy.deepcopy(previous)
    sent["steps"][1].pop("card_id")
    sent["steps"][2].pop("card_id")

    assert {e["code"] for e in refused(sent, previous).errors} == {"card_id_missing"}
