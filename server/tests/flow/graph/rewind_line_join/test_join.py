"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on the join of two lines, and what the
source holds once the cards are done again: the work of every card shown as done, nothing of the one taken back."""
import pytest

from testkit.seed import flow_graph_rewind as rewinds

JOINED = ["r a j c s", "r b j"]             # a on the first line, b on the second, c after their join
A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}
AGAIN = "second\n"


def test_only_the_join_is_rewound_and_joins_the_same_work_again(begin, rewind, folder):
    work = begin(JOINED, a=A, b=B)

    assert rewind(work, "j")["reverts"] == []           # the branch goes back: no commit undoes the join

    assert "j" in work.told("pending") and {"a", "b"} <= work.told("done")
    assert rewinds.texts(folder) == A
    rewinds.again(work)
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {**A, **B}


def test_a_join_whose_conflict_was_resolved_is_rewound_with_its_resolution(begin, rewind, flow, folder):
    work = begin(JOINED, a={"shared.txt": "a\n"}, b={"shared.txt": "b\n", **B})
    rewinds.resolve(flow["group_id"], {"shared.txt": "a\nb\n"})
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {"shared.txt": "a\nb\n", **B}

    rewind(work, "b")

    assert rewinds.texts(folder) == {"shared.txt": "a\n"}
    rewinds.again(work, b=B)
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {"shared.txt": "a\n", **B}


@pytest.mark.parametrize("deleted", [True, False])
def test_the_branch_of_a_joined_line_is_there_again_deleted_or_not(begin, rewind, folder, deleted):
    work = begin(JOINED, a=A, b=B)
    line = rewinds.line_branch(folder)
    assert line not in rewinds.branches(folder)         # the join deleted it
    tip = rewinds.git.run(["rev-parse", "HEAD^2"], folder)
    if not deleted:
        rewinds.git.run(["branch", line, tip], folder)

    rewind(work, "j")
    assert rewinds.branches(folder)[line] == tip

    rewind(work, "b")
    assert rewinds.branches(folder)[line] != tip and rewinds.texts(folder) == A
    rewinds.again(work, b={"b.txt": AGAIN})
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {**A, "b.txt": AGAIN}
