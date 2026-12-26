"""A test card whose review ended with broken cases left: approved unpassed when a card comes after it, whatever it is
set to, and stopped for a person when none does, however the review ended. A stopped card is approved by the server
once every case passed. Without a broken case the review ends as before."""
from flowgate.flow.card.settings import repository
from flowgate.flow.graph.run import discard
from testkit.fakes.flow_card import card_flow, card_project, chat_runs, chat_session  # noqa: F401 -- fixtures
from testkit.fakes.judged_card import assert_stopped, assert_went_on, card_of, one_case_failed
from testkit.fakes.scenario_left_broken import in_time, WITH_BROKEN, set_to
from testkit.fakes.scenario_left_broken import told  # noqa: F401 -- fixtures


@WITH_BROKEN
def test_the_last_card_stops_for_a_person_although_it_is_set_to_go_on(card_flow, admin_user, told, end,  # noqa: F811
                                                                     cases):
    card = card_of(card_flow, admin_user, followed=False)
    set_to(card, "continue")
    cases(card)

    end(card, told)

    assert_stopped(card, 1)


@WITH_BROKEN
def test_a_card_with_a_card_after_it_goes_on_unpassed_although_it_is_set_to_stop(card_flow, admin_user,  # noqa: F811
                                                                                told, end, cases):
    card = card_of(card_flow, admin_user)
    set_to(card, "stop")
    cases(card)

    end(card, told)

    assert_went_on(card, 1)


def test_a_discarded_card_is_no_card_after_it(card_flow, admin_user, told):  # noqa: F811
    card = card_of(card_flow, admin_user)
    repository.put(card_flow["group_id"], card.run["next_key"], discard.FIELD, True, admin_user["user_id"])
    one_case_failed(card)

    in_time(card, told)

    assert_stopped(card, 1)
