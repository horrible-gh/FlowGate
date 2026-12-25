"""Whether a card or a card attempt ended is read from the Graph records alone
(``graph_source_hooks.attempt_status`` / ``card_status``): no Group worktree, repository or attempt tree is resolved for
it, so a source that cannot be reached never changes it -- on a real database, in a project with no Git source."""
import pytest

from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.flow.graph.run.execution import workspace
from testkit.seed.graph_test_cards import graph_cards  # noqa: F401 (fixture)


def test_whether_a_card_and_its_attempt_ended_is_read_from_the_records_alone(graph_cards):  # noqa: F811
    key = graph_cards.keys["ts"]
    ts = graph_cards.attempt("ts", input_commit=None, prepared=False)

    assert graph_source_hooks.attempt_status(ts) == "active"
    assert graph_source_hooks.card_status(graph_cards.flow_id, key) == "active"

    graph_cards.attempt("ts", status="ended", input_commit=None, prepared=False, attempt_id=ts)
    with pytest.raises(graph_source_hooks.GraphSourceError):
        workspace.judged_source(ts)               # the source it would be judged on cannot be found

    assert graph_source_hooks.attempt_status(ts) == "ended"
    assert graph_source_hooks.card_status(graph_cards.flow_id, key) == "ended"


def test_an_invalidated_attempt_is_carried_on_by_the_attempt_its_card_was_started_again_with(graph_cards):  # noqa: F811
    done = graph_cards.attempt("ts", status="ended", attempt_id="att_0", prepared=False)
    graph_cards.store._execute("UPDATE graph_node_attempts SET created_at = ? WHERE attempt_id = ?",
                               ["2025-12-31T00:00:00Z", done])          # an earlier one never carries a later one on
    old = graph_cards.attempt("ts", status="invalidated", attempt_id="att_1", prepared=False)
    graph_cards.attempt("ts_other", attempt_id="att_other", prepared=False)
    graph_cards.store._execute("UPDATE graph_node_attempts SET status = 'invalidated', active_node_key = NULL "
                               "WHERE node_key = ? AND attempt_id NOT IN (?, ?)", [graph_cards.keys["ts"], done, old])
    assert graph_source_hooks.succeeding_attempt(old) is None

    heir = graph_cards.attempt("ts", input_commit=None, attempt_id="att_2", prepared=False)
    assert graph_source_hooks.succeeding_attempt(old) == {"attempt_id": heir, "status": "active", "prepared": False}
    assert graph_source_hooks.attempt_status(old) == "invalidated"

    graph_cards.attempt("ts", status="ended", attempt_id=heir, prepared=False)
    assert graph_source_hooks.succeeding_attempt(old) == {"attempt_id": heir, "status": "ended", "prepared": True}
    assert graph_source_hooks.attempt_status(old) == "ended"      # its runs stand as those of the one that ended
    assert graph_source_hooks.succeeding_attempt("att_missing") is None


def _at(text):
    return graph_source_hooks.moment(text)


def test_whether_a_card_had_ended_at_a_time_is_read_from_its_attempts(graph_cards):  # noqa: F811
    def held(attempt_id, opened, closed):
        graph_cards.store._execute("UPDATE graph_node_attempts SET created_at = ?, ended_at = ? WHERE attempt_id = ?",
                                   [opened, closed, attempt_id])

    def ended(at):
        return graph_source_hooks.card_ended_at(graph_cards.flow_id, graph_cards.keys["ts"], _at(at))

    graph_cards.store._execute("DELETE FROM graph_node_attempts WHERE node_key = ?", [graph_cards.keys["ts"]])
    assert ended("2026-03-01T00:00:00Z") is False                  # never opened
    held(graph_cards.attempt("ts", status="ended", attempt_id="att_1", prepared=False), "2026-03-01T01:00:00Z",
         str(int(_at("2026-03-01T02:00:00Z").timestamp() * 1000)))  # epoch milliseconds are read as well
    held(graph_cards.attempt("ts", attempt_id="att_2", prepared=False), "2026-03-01T04:00:00Z", None)

    assert [ended(f"2026-03-01T0{hour}:30:00Z") for hour in range(6)] == [False, False, True, True, False, False]


@pytest.mark.parametrize("stored", [None, "", "soon", "2026-03-01T00:00:00", "9" * 30])
def test_a_stored_time_that_cannot_be_read_is_none(stored):
    assert graph_source_hooks.moment(stored) is None


def test_an_attempt_or_card_with_no_record_has_no_status(graph_cards):  # noqa: F811
    assert graph_source_hooks.attempt_status("att_missing") is None
    assert graph_source_hooks.attempt_status(None) is None
    assert graph_source_hooks.card_status("flow_missing", graph_cards.keys["ts"]) is None
    assert graph_source_hooks.card_status(graph_cards.flow_id, None) is None
