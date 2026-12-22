"""A review count stored on a card runs as stored: the system repeat limit is not applied to it again."""
import pytest

from flowgate.ai.providers import execution_policy
from flowgate.ai.roles import assignment_store
from flowgate.flow.card.settings import brief_stage, repository
from flowgate.flow.card.settings.review import stage_base
from flowgate.flow.card.settings.runtime import run_steps
from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from testkit import seed
from testkit.fakes.card_cycle import recorded_review_loops
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed import ai_roles, flow_card, flow_graph

BASIS = {"doc_id": "doc-basis", "revision_no": 1, "rejection_count": 0}
COUNT_OF = {sa.RESULT_REVIEW: "review_count", sa.INSTRUCTION_REVIEW: "instruction_review_count"}


@pytest.fixture(autouse=True)
def system_limit(store):
    assert execution_policy.get_repeat_count_max() == 3


@pytest.fixture
def work_card(card_flow, admin_user):  # noqa: F811
    """A work card whose three roles are an AI's."""
    flow_graph.assign_ai_roles(admin_user, seed.providers.register_provider())
    return flow_card.custom_card(card_flow, admin_user)


def store_values(flow, node, **values):
    def body():
        for name, value in values.items():
            repository.put(flow["group_id"], node["node_key"], name, value, None)

    with_flow_guard(flow["group_id"], body)


def assigned_review(flow, node, stage):
    """The review assignment ``stage`` opens after the card's AI wrote its instruction and its result."""
    attempt = ai_roles.stage_attempt(flow, node_key=node["node_key"])
    run = run_steps.run_by_id(attempt["run_id"])

    def body():
        assignment_store.insert_if_absent(ai_roles.assignment_row(attempt, stage=sa.INSTRUCTION, role="instruction"))
        assignment_store.insert_if_absent(ai_roles.assignment_row(attempt))
        return sa.start_stage(flow["group_id"], run, node, attempt["attempt_id"], stage, 1, author=sa.AI, basis=BASIS)

    return with_flow_guard(flow["group_id"], body)


@pytest.mark.parametrize("stage", [sa.RESULT_REVIEW, sa.INSTRUCTION_REVIEW])
def test_a_count_above_the_system_limit_is_assigned_in_full(card_flow, work_card, stage):  # noqa: F811
    store_values(card_flow, work_card, **{COUNT_OF[stage]: 6})

    review = assigned_review(card_flow, work_card, stage)

    assert (review["actor"], review["review_rounds"]) == (sa.AI, 6)


def test_a_result_count_outside_the_stored_range_is_one_round(card_flow, work_card):  # noqa: F811
    store_values(card_flow, work_card, review_count=31)

    review = assigned_review(card_flow, work_card, sa.RESULT_REVIEW)

    assert (review["actor"], review["review_rounds"]) == (sa.AI, 1)


def test_an_instruction_count_outside_the_stored_range_waits_for_a_person(card_flow, work_card):  # noqa: F811
    store_values(card_flow, work_card, instruction_review_count=31)

    review = assigned_review(card_flow, work_card, sa.INSTRUCTION_REVIEW)

    assert (review["actor"], review["actor_reason"]) == (sa.WAIT_SETUP, sa.SETTING_UNREADABLE)


@pytest.mark.parametrize("value, setting", [
    (6, stage_base.NEEDS_REVIEW), (30, stage_base.NEEDS_REVIEW), (-1, stage_base.NEEDS_REVIEW),
    (0, stage_base.NO_REVIEW), (31, None), (-2, None), ("6", None),
])
def test_the_review_setting_is_read_against_the_stored_range(card_flow, work_card, value, setting):  # noqa: F811
    store_values(card_flow, work_card, review_count=value)

    assert stage_base.review_setting(card_flow["group_id"], work_card["node_key"]) == setting


@pytest.mark.parametrize("count, rounds", [(6, [6]), (31, []), (0, [])])
def test_a_test_cards_brief_review_starts_with_the_stored_count(card_flow, admin_user, monkeypatch, count,  # noqa: F811
                                                                rounds):
    loops = recorded_review_loops(monkeypatch)
    node = flow_card.test_card(card_flow, admin_user)
    store_values(card_flow, node, instruction="use", instruction_brief=True, instruction_ai="prov_writer",
                 instruction_review_ai="prov_review", instruction_review_count=count)
    attempt = ai_roles.stage_attempt(card_flow, node_key=node["node_key"])

    started = brief_stage._review(card_flow["group_id"], attempt["run_id"], node, "doc-brief",
                                  admin_user["user_id"], attempt["attempt_id"])

    assert started is bool(rounds)
    assert [loop["review_count"] for loop in loops] == rounds
