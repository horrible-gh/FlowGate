"""Which card's work is told to be in the source: before and after its line joins, undone and made again."""
from flowgate.delivery.report.reflection import history, rewound
from flowgate.flow.graph.run.result import join
from flowgate.infra.git.worktree.branch_names import line_branch_name
from testkit import git
from testkit.seed.join_reflection import contents, head, laid_again, numbers, undo, written

TWO_LINES = ["r a j d s", "r b j"]          # a on the first line, b on the second
THREE_LINES = ["r a j s", "r b j", "r c j"]


def rewind(client, work, alias) -> dict:
    response = client.post(f"/api/v1/runs/{work.run_id}/nodes/{work.keys[alias]}/time-machine")
    assert response.status_code == 200, response.json()
    return response.json()["time_machine"]


def test_a_merge_of_a_join_undone_takes_the_work_of_its_line_out_of_the_source(begin, told, worktree_root):
    work = begin(THREE_LINES)
    for alias in ("a", "b", "c"):
        work.finish(alias, {f"{alias}.txt": f"{alias}\n"})
    before = told(work, "b")
    merge = join.merges(work.attempt("j"))[0]["commit_sha"]

    undoing = undo(worktree_root, merge, "op_1")

    assert contents(worktree_root) == {"a.txt": "a\n", "c.txt": "c\n"}
    gone = told(work, "b")
    assert numbers(gone) == {"in_source": False, "work_count": 0, "merge_count": 0, "conflict_count": 0,
                             "file_count": 0, "unrecorded_count": 0}
    (entry,) = gone["summary"]["rewinds"]
    assert entry["operation_id"] == "op_1" and entry["removed_at"]
    assert {c["commit_sha"] for c in entry["commits"]} == {c["commit_sha"] for c in before["commits"]}
    assert numbers(told(work, "j"))["merge_count"] == 1
    for alias in ("a", "c"):                        # the other lines keep their work
        kept = told(work, alias)["summary"]
        assert (kept["in_source"], kept["work_count"], kept["file_count"], kept["rewinds"]) == (True, 1, 1, [])

    undo(worktree_root, undoing, "op_1", "FlowGate-Compensates")        # the rewind given up: the work is back
    assert contents(worktree_root) == {"a.txt": "a\n", "b.txt": "b\n", "c.txt": "c\n"}
    assert told(work, "b")["summary"] == before["summary"]


def test_work_undone_on_its_line_and_again_with_the_join_is_told_by_the_first(tmp_path):
    flow, line = "fg/flow/m/0001", line_branch_name("fg/flow/m/0001", 2)
    git.run(["init", "-b", flow, str(tmp_path)], tmp_path)
    start = written(tmp_path, "start.txt")
    git.run(["checkout", "-b", line], tmp_path)
    first = written(tmp_path, "first.txt")
    undo(tmp_path, first, "op_1")
    second = written(tmp_path, "second.txt")
    git.run(["checkout", flow], tmp_path)
    git.run(["merge", "--no-ff", "-m", "join", line], tmp_path)
    merge = head(tmp_path)
    undo(tmp_path, merge, "op_2")

    def removed_by(**moved) -> dict:
        found = history.standing(tmp_path, flow, [first, second], floor=start, **moved)
        return {sha: (at.in_source, at.removed_operation_id) for sha, at in found.items()}

    assert contents(tmp_path) == {"start.txt": "start.txt"}
    assert removed_by() == {first: (False, "op_1"), second: (False, "op_2")}

    # the branch is moved: the undoing commit still names the join's old merge, which the repository may have lost
    git.run(["reset", "--hard", start], tmp_path)
    moved = laid_again(tmp_path, merge, written(tmp_path, "base.txt"))
    git.run(["reset", "--hard", moved], tmp_path)
    lost = "1" * 40
    undo(tmp_path, moved, "op_3", named=lost)
    assert removed_by() == {first: (False, "op_1"), second: (True, None)}
    assert removed_by(renamed={lost: moved}) == {first: (False, "op_1"), second: (False, "op_3")}


def test_a_card_of_a_line_not_joined_yet_is_in_the_source_of_its_line(begin, told, worktree_root):
    work = begin(TWO_LINES)
    work.finish("b", {"b.txt": "b\n"})
    assert not (worktree_root / "b.txt").exists()

    before = told(work, "b")
    work.finish("a", {"a.txt": "a\n"})

    assert (worktree_root / "b.txt").exists()
    for answer in (before, told(work, "b")):
        assert all(c["in_source"] is True for c in answer["commits"])
        assert (answer["summary"]["in_source"], answer["summary"]["work_count"], answer["summary"]["file_count"]) == (
            True, 1, 1)


def test_a_rewound_card_counts_only_what_is_in_the_source_now(client, begin, told, worktree_root):
    work = begin(["r a d s"])
    work.finish("a", {"a.txt": "first\n", "old.txt": "old\n"})
    first = {c["commit_sha"] for c in told(work, "a")["commits"]}
    operation = rewind(client, work, "a")["operation_id"]

    gone = told(work, "a")
    assert numbers(gone) == {"in_source": False, "work_count": 0, "merge_count": 0, "conflict_count": 0,
                             "file_count": 0, "unrecorded_count": 0}
    (entry,) = gone["summary"]["rewinds"]
    assert entry["operation_id"] == operation and entry["removed_at"]
    assert {c["commit_sha"] for c in entry["commits"]} == first

    work.start()
    work.finish("a", {"a.txt": "second\n"})

    again = told(work, "a")
    assert numbers(again) == {"in_source": True, "work_count": 1, "merge_count": 1, "conflict_count": 0,
                              "file_count": 1, "unrecorded_count": 0}
    assert again["summary"]["counts"] == {"M": 0, "A": 1, "D": 0} and len(again["summary"]["rewinds"]) == 1


def test_commits_marked_as_removed_are_out_of_the_source_with_the_work_they_brought(begin, told, flow):
    work = begin(["r a d s"])
    work.finish("a", {"a.txt": "a\n"})
    merged, result = work.attempt("a")["integrated_commit"], work.attempt("a")["result_commit"]

    marked = rewound.mark_removed(flow["group_id"], [merged, "0" * 40], "op_1", "2026-01-02T03:04:05+09:00")

    assert marked == {"marked": sorted([merged, result]), "unknown": ["0" * 40]}
    answer = told(work, "a")
    assert numbers(answer)["in_source"] is False and numbers(answer)["work_count"] == 0
    assert [(e["operation_id"], e["removed_at"], len(e["commits"])) for e in answer["summary"]["rewinds"]] == [
        ("op_1", "2026-01-02T03:04:05+09:00", 2)]
