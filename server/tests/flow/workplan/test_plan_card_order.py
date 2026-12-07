"""Work plan card order: the cards a plan gives its instruction steps (``flow/workplan/plan/card_order.plan_cards``)."""
from testkit.seed import flow_workplan


def test_plan_cards_list_one_card_per_instruction_step_in_plan_order(plan):
    body = flow_workplan.read_body(plan)
    cards = flow_workplan.plan_cards(plan)

    instructions = [step for step in body["steps"] if step["type"] in ("N", "T")]
    assert [(card["card_id"], card["type"]) for card in cards] == [
        (step.get("card_id"), step["type"]) for step in instructions
    ]
    assert len(cards) == 3 and len({card["card_id"] for card in cards}) == len(cards)


def test_plan_cards_of_a_plan_without_instruction_steps_are_empty(flow, admin_user):
    plan = flow_workplan.create_plan(flow, admin_user, counts={"N": 0})

    assert flow_workplan.plan_cards(plan) == []
