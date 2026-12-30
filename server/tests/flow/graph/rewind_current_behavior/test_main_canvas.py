"""Rewind of the main canvas around a join."""
from flowgate.infra.git.worktree.branch_names import line_branch_name
from testkit import git
from testkit.seed.flow_graph_rewind import ask as rewind, texts, told

JOINED = ["r a j c s", "r b j"]             # a on the first line, b on the second, joined on the main canvas


def test_a_range_with_a_join_of_the_main_canvas_is_taken_back(client, begin, folder):
    work = begin(JOINED)
    work.finish("a", {"a.txt": "a\n"})
    work.finish("b", {"b.txt": "b\n"})
    assert work.states()["j"] == "done" and texts(folder) == {"a.txt": "a\n", "b.txt": "b\n"}

    told(rewind(client, work, "b"))             # a card of the second line, then one of the first
    assert {"b", "j"} <= work.told("pending") and work.states()["a"] == "done" and texts(folder) == {"a.txt": "a\n"}
    told(rewind(client, work, "a"))
    assert {"a", "b", "j"} <= work.told("pending") and texts(folder) == {}


def test_a_card_after_a_join_is_rewound_and_the_joined_results_stay(client, begin, folder):
    work = begin(JOINED)
    work.finish("a", {"a.txt": "a\n"})
    work.finish("b", {"b.txt": "b\n"})
    work.finish("c", {"c.txt": "c\n"})

    assert len(told(rewind(client, work, "c"))["reverts"]) == 1

    assert work.states()["j"] == "done" and work.states()["c"] == "pending"
    assert texts(folder) == {"a.txt": "a\n", "b.txt": "b\n"}


def test_a_card_of_the_second_line_is_undone_on_its_line_before_the_join(client, begin, folder):
    work = begin(JOINED)
    work.finish("b", {"b.txt": "b\n"})
    head = git.run(["rev-parse", "HEAD"], folder)

    (revert,) = told(rewind(client, work, "b"))["reverts"]

    # the Flow branch does not hold the commit at all: only the line's own branch goes on
    line = line_branch_name(git.run(["branch", "--show-current"], folder), 2)
    assert git.run(["rev-parse", line], folder) == revert["revert_commit"]
    assert "b.txt" not in git.run(["ls-tree", "--name-only", line], folder).split()
    assert git.run(["rev-parse", "HEAD"], folder) == head and "b" in work.told("pending")
