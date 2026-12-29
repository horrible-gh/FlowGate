"""A test card and its review AI at work."""
import pytest

from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_sources  # noqa: F401 -- fixture
from testkit.fakes.judged_card import card_of
from testkit.fakes.reviewer import Reviewer


@pytest.fixture
def card(card_flow, admin_user):  # noqa: F811
    return card_of(card_flow, admin_user)


@pytest.fixture
def reviewing(monkeypatch, api_client):
    """``reviewing(card, rounds)``: the review AI of the card at work in the first review of ``rounds``."""
    def start(card, rounds):
        card.in_review(rounds=rounds)
        return Reviewer(monkeypatch, api_client, card.user, card.doc_id)
    return start
