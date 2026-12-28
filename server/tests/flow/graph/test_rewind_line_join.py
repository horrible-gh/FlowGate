"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on cards of two or more lines and on their join, and what the
source holds once the cards are done again: the work of every card shown as done, nothing of the one taken back."""
import pytest

from testkit.seed import flow_graph_rewind as rewinds, flow_graph_work

JOINED = ["r a j c s", "r b j"]             # a on the first line, b on the second, c after their join
THREE = ["r a j s", "r b j", "r c j"]
A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}
AGAIN = "second\n"


@pytest.fixture
def folder(project, flow, git_remote):
    """The Flow's worktree in a project connected to a bare repository."""
    return rewinds.connected(project, flow, git_remote("main"))


@pytest.fixture
def begin(flow, admin_user, folder):
    def go(main, inside=(), **cards):
        work = flow_graph_work.begin(flow, admin_user, main, inside)
        for alias, files in cards.items():
            work.finish(alias, files)
        return work

    return go


@pytest.fixture
def rewind(client):
    def go(work, alias) -> dict:
        answer = rewinds.told(rewinds.ask(client, work, alias))
        assert answer["operation_status"] == "completed"
        return answer

    return go


def test_only_the_first_line_is_rewound_and_the_second_comes_back_with_the_join(begin, rewind, folder):
    work = begin(JOINED, a=A, b=B, c=C)
    before = rewinds.branches(folder)

    rewind(work, "a")

    assert {"a", "j", "c"} <= work.told("pending") and work.states()["b"] == "done"
    assert rewinds.texts(folder) == {}
    assert before[rewinds.git.run(["branch", "--show-current"], folder)] in rewinds.backups(folder)

    rewinds.again(work, a={"a.txt": AGAIN}, c=C)

    assert {"a", "b", "j", "c"} <= work.told("done")
    assert rewinds.texts(folder) == {"a.txt": AGAIN, **B, **C}


def test_only_the_second_line_is_rewound_and_the_first_stays(begin, rewind, folder):
    work = begin(JOINED, a=A, b={**B, "old.txt": "old\n"}, c=C)

    rewind(work, "b")

    assert {"b", "j", "c"} <= work.told("pending") and work.states()["a"] == "done"
    assert rewinds.texts(folder) == A

    rewinds.again(work, b={"b.txt": AGAIN}, c=C)

    assert rewinds.texts(folder) == {**A, "b.txt": AGAIN, **C}


def test_a_card_of_the_second_line_is_rewound_before_the_join(begin, rewind, folder):
    work = begin(JOINED, b=B)

    assert len(rewind(work, "b")["reverts"]) == 1

    rewinds.again(work, b={"b2.txt": AGAIN}, a=A)
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {**A, "b2.txt": AGAIN}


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


def test_one_of_three_lines_is_rewound_and_the_other_two_stay_done(begin, rewind, folder):
    work = begin(THREE, a=A, b=B, c=C)
    assert rewinds.texts(folder) == {**A, **B, **C}

    rewind(work, "b")

    assert {"a", "c"} <= work.told("done") and rewinds.texts(folder) == A
    rewinds.again(work, b={"b.txt": AGAIN})
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {**A, "b.txt": AGAIN, **C}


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


def test_a_branching_card_is_rewound_with_both_lines(begin, rewind, folder):
    work = begin(["r p a j s", "p b j"], p={"p.txt": "p\n"}, a=A, b=B)

    rewind(work, "p")

    assert rewinds.texts(folder) == {} and {"p", "a", "b", "j"} <= work.told("pending")
    rewinds.again(work, p={"p.txt": AGAIN}, a=A, b={"b.txt": AGAIN})
    assert rewinds.texts(folder) == {"p.txt": AGAIN, **A, "b.txt": AGAIN}
