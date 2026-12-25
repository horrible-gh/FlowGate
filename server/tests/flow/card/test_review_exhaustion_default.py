"""What follows an exhausted review count on a card that stores no value of its own: a test card stops, a work card is
approved and goes on; a stored value wins, but a test card with no card after it stops either way. A new card stores its
creator's own default only when it is not the kind's system one."""
import pytest

from flowgate.ai.roles import card_init
from flowgate.flow.card.settings import run_defaults
from flowgate.flow.card.settings.review import exhaustion
from testkit.fakes.card_cycle import recorded_card_puts, stored_card_values

LOOP = {"stop_reason": exhaustion.EXHAUSTED}
TS = {"node_type": "document", "doc_type": "TS"}
WORK = {"node_type": "document", "doc_type": "T"}


@pytest.mark.parametrize("node, stored, next_card, expected", [
    pytest.param(TS, {}, True, False, id="test-card-stops"),
    pytest.param(TS, {"after_review_exhausted": "continue"}, True, True, id="test-card-stored-continue"),
    pytest.param(TS, {"after_review_exhausted": "continue"}, False, False, id="last-test-card-stored-continue"),
    pytest.param(WORK, {}, True, True, id="work-card-goes-on"),
    pytest.param(WORK, {}, False, True, id="last-work-card-goes-on"),
    pytest.param({"node_type": "custom"}, {}, True, True, id="custom-card-goes-on"),
    pytest.param(WORK, {"after_review_exhausted": "stop"}, True, False, id="work-card-stored-stop"),
])
def test_an_exhausted_review_count_follows_the_card_kinds_default(monkeypatch, node, stored, next_card, expected):
    stored_card_values(monkeypatch, stored, next_card)

    assert exhaustion.eligible("flow", {**node, "node_key": "n1"}, LOOP) is expected


@pytest.mark.parametrize("mine, expected", [
    pytest.param({}, [], id="system-defaults-store-nothing"),
    pytest.param({"after_review_exhausted_run": "stop"}, [("work", "stop")], id="own-work-stop"),
    pytest.param({"after_review_exhausted_test": "continue"}, [("test", "continue")], id="own-test-continue"),
])
def test_a_new_card_stores_only_an_own_review_exhaustion_default(monkeypatch, mine, expected):
    puts = recorded_card_puts(monkeypatch)
    effective = run_defaults.merged(mine)

    card_init.copy_run_times("flow", "user", [{"node_key": "work", **WORK}, {"node_key": "test", **TS}],
                             lambda user_id: effective)

    assert [(key, value) for key, name, value in puts if name == "after_review_exhausted"] == expected
