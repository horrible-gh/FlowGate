"""What a join card's reflection holds on a real repository: a merge for each line it brought in."""
from flowgate.flow.graph.run.result import join
from testkit import git
from testkit.seed.join_reflection import contents, head, lines_of, numbers

TWO_LINES = ["r a j d s", "r b j"]          # a on the first line, b on the second
THREE_LINES = ["r a j s", "r b j", "r c j"]


def test_a_join_of_two_lines_records_its_merge_with_the_line_and_its_card(begin, told, worktree_root):
    work = begin(TWO_LINES)
    work.finish("a", {"a.txt": "a\n"})
    work.finish("b", {"b.txt": "b\n", "b2.txt": "b\n"})

    answer = told(work, "j")

    assert lines_of(work, answer) == [("merge", 2, "b")]
    assert answer["commits"][0]["commit_sha"] == head(worktree_root) and answer["commits"][0]["in_source"] is True
    assert numbers(answer) == {"in_source": True, "work_count": 0, "merge_count": 1, "conflict_count": 0,
                               "file_count": 2, "unrecorded_count": 0}


def test_a_join_of_three_lines_records_a_merge_for_each_line_it_brought_in(begin, told, worktree_root):
    work = begin(THREE_LINES)
    work.finish("a", {"a.txt": "a\n"})
    work.finish("b", {"b.txt": "b\n", "b2.txt": "b\n"})
    work.finish("c", {"c.txt": "c\n"})

    answer = told(work, "j")

    assert work.states()["j"] == "done" and contents(worktree_root) == {
        "a.txt": "a\n", "b.txt": "b\n", "b2.txt": "b\n", "c.txt": "c\n"}
    assert lines_of(work, answer) == [("merge", 2, "b"), ("merge", 3, "c")]
    assert numbers(answer) == {"in_source": True, "work_count": 0, "merge_count": 2, "conflict_count": 0,
                               "file_count": 3, "unrecorded_count": 0}
    assert [{f["path"] for f in c["files"]} for c in reversed(answer["commits"])] == [{"b.txt", "b2.txt"}, {"c.txt"}]
    assert [(m["line_tip"], m["line_no"]) for m in join.merges(work.attempt("j"))] == [
        (work.attempt(alias)["integrated_commit"], line) for alias, line in (("b", 2), ("c", 3))]


def test_a_line_merged_before_the_join_leaves_no_commit_and_nothing_unrecorded(begin, told, worktree_root):
    work = begin(TWO_LINES)
    work.finish("b", {"b.txt": "b\n"})
    git.run(["merge", "--no-ff", "-m", "by hand", work.attempt("b")["integrated_commit"]], worktree_root)
    work.finish("a", {"a.txt": "a\n"})

    answer = told(work, "j")

    assert work.states()["j"] == "done" and work.attempt("j")["integrated_commit"] == head(worktree_root)
    assert answer["commits"] == [] and join.merges(work.attempt("j")) == []
    assert answer["summary"]["revertible"] is True and answer["summary"]["in_source"] is None


def test_the_end_card_of_a_subflow_records_the_lines_it_merged(begin, told):
    work = begin(["r s d"], ["start x end", "start y end"])
    work.finish("x", {"x.txt": "x\n"})
    work.finish("y", {"y.txt": "y\n"})

    answer = told(work, "end")

    assert lines_of(work, answer) == [("merge", 2, "y")]
    assert numbers(answer)["merge_count"] == 1 and numbers(answer)["unrecorded_count"] == 0
