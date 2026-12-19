"""What follows an exhausted review count on a card that stores no value of its own (F198): a test card stops, a work
or plan card is approved and goes on; a stored value always wins. A new card stores its creator's own default only
when it is not the kind's system one."""
import pytest

from flowgate.ai.roles import card_init
from flowgate.flow.card.settings import repository, run_defaults
from flowgate.flow.card.settings.review import exhaustion

LOOP = {"stop_reason": exhaustion.EXHAUSTED}
TS = {"node_type": "document", "doc_type": "TS"}
WORK = {"node_type": "document", "doc_type": "T"}


@pytest.mark.parametrize("node, stored, expected", [
    pytest.param(TS, {}, False, id="test-card-stops"),
    pytest.param(TS, {"after_review_exhausted": "continue"}, True, id="test-card-stored-continue"),
    pytest.param(WORK, {}, True, id="work-card-goes-on"),
    pytest.param({"node_type": "custom"}, {}, True, id="custom-card-goes-on"),
    pytest.param(WORK, {"after_review_exhausted": "stop"}, False, id="work-card-stored-stop"),
])
def test_an_exhausted_review_count_follows_the_card_kinds_default(monkeypatch, node, stored, expected):
    monkeypatch.setattr(repository, "values", lambda flow_id, key: stored)

    assert exhaustion.eligible("flow", {**node, "node_key": "n1"}, LOOP) is expected


@pytest.mark.parametrize("mine, expected", [
    pytest.param({}, [], id="system-defaults-store-nothing"),
    pytest.param({"after_review_exhausted_run": "stop"}, [("work", "stop")], id="own-work-stop"),
    pytest.param({"after_review_exhausted_test": "continue"}, [("test", "continue")], id="own-test-continue"),
])
def test_a_new_card_stores_only_an_own_review_exhaustion_default(monkeypatch, mine, expected):
    puts = []
    monkeypatch.setattr(card_init.repository, "values", lambda flow_id, key: {})
    monkeypatch.setattr(card_init.repository, "put",
                        lambda flow_id, key, name, value, by, source=None: puts.append((key, name, value)) or True)
    monkeypatch.setattr(card_init.repository, "bump_version", lambda flow_id, key: None)
    effective = run_defaults.merged(mine)

    card_init.copy_run_times("flow", "user", [{"node_key": "work", **WORK}, {"node_key": "test", **TS}],
                             lambda user_id: effective)

    assert [(key, value) for key, name, value in puts if name == "after_review_exhausted"] == expected
