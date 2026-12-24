"""An unpassed test card that spent its review count and stores ``continue``, on stored rows: it is approved only to let
a card after it go on. The last card of the line, or one followed by discarded cards alone, stops for a person."""
import pytest

from flowgate.flow.card.settings import repository
from flowgate.flow.card.settings.review import exhaustion
from flowgate.flow.graph.run import discard
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.judged_card import card_of, every_case_judged
from testkit.seed import judged_review

LOOP = {"stop_reason": exhaustion.EXHAUSTED}


def spent_card(flow, user, *, after, discarded=0):
    """The test card in review with ``after`` cards behind it, the first ``discarded`` of them discarded, its last
    review's issues spending the count."""
    card = card_of(flow, user, after)
    repository.put(flow["group_id"], card.run["node_key"], "after_review_exhausted", "continue", user["user_id"])
    for key in card.run["after_keys"][:discarded]:
        repository.put(flow["group_id"], key, discard.FIELD, True, user["user_id"])
    every_case_judged(card)
    card.in_review()
    card.submitted("issues")
    judged_review.loop_closed(exhaustion.EXHAUSTED)
    return card


@pytest.mark.parametrize("after, discarded", [
    pytest.param(0, 0, id="the last card"),
    pytest.param(1, 1, id="a discarded card after it"),
    pytest.param(2, 2, id="discarded cards alone after it"),
])
def test_a_test_card_with_no_card_after_it_stops_for_a_person(card_flow, admin_user, after, discarded):  # noqa: F811
    card = spent_card(card_flow, admin_user, after=after, discarded=discarded)

    card.run_ends()

    assert card.verdict == "not_passed:" + exhaustion.EXHAUSTED
    assert card.doc["doc_review_status"] != "approved" and card.states[0] == "review"
    assert card.records(exhaustion.DECIDED) == card.records(exhaustion.APPROVED) == []
    assert card.shown["review_exhaustion_approval"] is None


@pytest.mark.parametrize("after, discarded", [
    pytest.param(1, 0, id="a card after it"),
    pytest.param(2, 1, id="a card behind a discarded one"),
])
def test_a_test_card_with_a_card_after_it_is_approved_and_that_card_opens(card_flow, admin_user, after,  # noqa: F811
                                                                         discarded):
    card = spent_card(card_flow, admin_user, after=after, discarded=discarded)

    card.run_ends()

    assert card.doc["doc_review_status"] == "approved" and card.states[0] == "done"
    assert card.shown["review_exhaustion_approval"]["doc_id"] == card.doc_id
    opened = card.run["after_keys"][discarded]
    notice = exhaustion.upstream_notice({"run_id": card.run["run_id"], "node_key": opened})
    assert notice is not None and card.doc_id in notice


def test_the_last_work_card_is_approved_as_before(card_flow, admin_user):  # noqa: F811
    card = card_of(card_flow, admin_user)
    last = {"node_key": card.run["next_key"], "node_type": "document", "doc_type": "T"}

    assert not exhaustion.has_next_card(card_flow["group_id"], last["node_key"])
    assert exhaustion.eligible(card_flow["group_id"], last, LOOP)
