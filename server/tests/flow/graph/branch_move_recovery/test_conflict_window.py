"""A rewind of a join that stops on a conflict: given up it ends as if it had never begun, resolved it goes on."""
import pytest

from flowgate.flow.graph.time_machine import operation
from testkit.seed import flow_graph_rewind as rewinds
from testkit.seed.flow_graph_rewind import left

A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}


@pytest.fixture
def parked(client, joined, folder):
    """The join asked back while a later chat commit changed a file it brought in: the conflict window is open."""
    rewinds.chat_commit(folder, {"b.txt": "b\nchat\n", "chat.txt": "chat\n"})
    before = left(joined, folder)
    answer = rewinds.told(rewinds.ask(client, joined, "j"))
    assert answer["operation_status"] == "conflict"
    assert [row["path"] if isinstance(row, dict) else row for row in answer["conflict_session"]["files"]] == ["b.txt"]
    return before


def test_a_conflict_given_up_brings_every_branch_back(joined, flow, folder, parked):
    rewinds.give_up(flow["group_id"])

    assert left(joined, folder) == parked
    assert rewinds.statuses(joined)[-1] == "blocked"


def test_a_resolved_conflict_goes_on_with_the_resolution(joined, flow, folder, parked):
    rewinds.resolve(flow["group_id"], {"b.txt": "chat\n"})

    assert rewinds.statuses(joined)[-1] == "completed" and "j" in joined.told("pending")
    assert rewinds.texts(folder) == {**A, "b.txt": "chat\n", "chat.txt": "chat\n"}


def test_putting_the_branches_back_cut_off_goes_on_at_the_next_start(joined, flow, folder, parked, move_crash):
    with move_crash.after("restore"):
        rewinds.give_up(flow["group_id"])

    operation.recover()

    assert left(joined, folder) == parked
    assert rewinds.statuses(joined)[-1] == "blocked"
