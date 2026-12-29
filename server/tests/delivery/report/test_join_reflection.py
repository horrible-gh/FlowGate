"""What a join card's reflection holds on a real repository, and which card's work is told to be in the source."""
import pytest

from flowgate.delivery.gate.merge import conflict
from flowgate.delivery.gate.repository import git_integration
from flowgate.delivery.report.reflection import history, record, rewound, service
from flowgate.flow.graph.run.result import join
from flowgate.infra.git.worktree.branch_names import line_branch_name
from testkit import git
from testkit.seed import flow_graph_work

TWO_LINES = ["r a j d s", "r b j"]          # a on the first line, b on the second
THREE_LINES = ["r a j s", "r b j", "r c j"]
FOUR_LINES = [*THREE_LINES, "r d j"]


@pytest.fixture
def begin(flow, admin_user, worktree_root):
    def go(main, inside=()):
        return flow_graph_work.begin(flow, admin_user, main, inside)

    return go


@pytest.fixture
def told(client, flow):
    """The reflection of a card as the window reads it."""
    def read(work, alias):
        response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{work.keys[alias]}/reflections")
        assert response.status_code == 200, response.json()
        return response.json()

    return read


def numbers(answer) -> dict:
    names = ("in_source", "work_count", "merge_count", "conflict_count", "file_count", "unrecorded_count")
    return {name: answer["summary"][name] for name in names}


def lines_of(work, answer) -> list[tuple]:
    """``(kind, line, last card)`` of the commits, oldest first."""
    names = {key: alias for alias, key in work.keys.items()}
    return [(c["commit_kind"], c["line_no"], names.get(c["source_node_key"])) for c in reversed(answer["commits"])]


def head(folder) -> str:
    return git.run(["rev-parse", "HEAD"], folder)


def rewind(client, work, alias) -> dict:
    response = client.post(f"/api/v1/runs/{work.run_id}/nodes/{work.keys[alias]}/time-machine")
    assert response.status_code == 200, response.json()
    return response.json()["time_machine"]


def laid_again(folder, sha: str, parent: str) -> str:
    """The merge ``sha`` as a branch move makes it again on ``parent``: the same tree and message, another commit."""
    second = git.run(["rev-parse", f"{sha}^2"], folder)
    message = git.run(["log", "-1", "--format=%B", sha], folder)
    return git.run(["commit-tree", f"{sha}^{{tree}}", "-p", parent, "-p", second, "-m", message], folder)


def undo(folder, sha: str, operation: str, trailer: str = "FlowGate-Reverts", named: str = "") -> str:
    """A commit that undoes ``sha`` (a merge: all it brought in) and says so as a rewind does; returns it. ``named``:
    the commit id the message has instead."""
    merge = len(git.run(["rev-list", "--parents", "-n", "1", sha], folder).split()) > 2
    git.run(["revert", "--no-commit", *(["-m", "1"] if merge else []), sha], folder)
    git.run(["commit", "-m", "undo", "-m", f"FlowGate-Time-Machine: {operation}\n{trailer}: {named or sha}"], folder)
    return head(folder)


def written(folder, name: str) -> str:
    """A commit that adds the file ``name``."""
    (folder / name).write_text(name, encoding="utf-8")
    git.run(["add", "-A"], folder)
    git.run(["commit", "-m", name], folder)
    return head(folder)


def contents(folder, but=("README.md", "shared.txt")) -> dict[str, str]:
    """The files of the branch as they are in the folder, without those the repository started with."""
    names = [name for name in git.run(["ls-files"], folder).splitlines() if name not in but]
    return {name: (folder / name).read_text(encoding="utf-8") for name in names}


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


def test_a_join_with_a_resolved_conflict_counts_merges_and_resolutions_apart(begin, told, flow, worktree_root):
    work = begin(FOUR_LINES)
    work.finish("a", {"shared.txt": "a\n"})
    work.finish("b", {"shared.txt": "b\n"})
    work.finish("c", {"c1.txt": "c\n", "c2.txt": "c\n", "c3.txt": "c\n"})
    work.finish("d", {"d1.txt": "d\n", "d2.txt": "d\n"})
    merge_id = git_integration.get_open_session_by_group(flow["group_id"])["merge_id"]
    conflict.resolve_conflicts(flow["group_id"], merge_id, [{"path": "shared.txt", "content": "a\nb\n"}], True)
    conflict.commit_tr_conflict(flow["group_id"], merge_id)

    answer = told(work, "j")

    assert work.states()["j"] == "done" and (worktree_root / "shared.txt").read_text(encoding="utf-8") == "a\nb\n"
    assert lines_of(work, answer) == [("conflict_resolution", 2, "b"), ("merge", 3, "c"), ("merge", 4, "d")]
    assert numbers(answer) == {"in_source": True, "work_count": 0, "merge_count": 2, "conflict_count": 1,
                               "file_count": 6, "unrecorded_count": 0}
    # the merges are found again by their parents: each second parent is the tip its line ended on
    found = join.merges(work.attempt("j"))
    assert [(m["line_tip"], m["line_no"]) for m in found] == [
        (work.attempt(alias)["integrated_commit"], line) for alias, line in (("b", 2), ("c", 3), ("d", 4))]
    assert [m["commit_sha"] for m in found] == [c["commit_sha"] for c in reversed(answer["commits"])]


def test_a_conflict_committed_by_hand_is_recorded_once_as_the_resolution_of_its_line(begin, told, flow, worktree_root):
    work = begin(TWO_LINES)
    work.finish("a", {"shared.txt": "a\n"})
    work.finish("b", {"shared.txt": "b\n"})
    (worktree_root / "shared.txt").write_text("both\n", encoding="utf-8")
    git.run(["add", "-A"], worktree_root)
    git.run(["commit", "-m", "resolve"], worktree_root)         # a message that names neither the card nor the line
    assert conflict.settle_committed_graph_merge(flow["group_id"]) is not None

    assert lines_of(work, told(work, "j")) == [("conflict_resolution", 2, "b")]
    (found,) = join.merges(work.attempt("j"))
    assert (found["line_no"], found["line_tip"]) == (2, work.attempt("b")["integrated_commit"])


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


def test_a_merge_laid_on_a_moved_branch_is_listed_as_its_new_commit_only(begin, told, flow, worktree_root):
    work = begin(TWO_LINES)
    work.finish("a", {"a.txt": "a\n"})
    work.finish("b", {"b.txt": "b\n"})
    before = told(work, "j")
    old = before["commits"][0]["commit_sha"]
    base = git.run(["commit-tree", "HEAD^1^{tree}", "-p", "HEAD^1", "-m", "moved"], worktree_root)
    new = laid_again(worktree_root, old, base)
    git.run(["reset", "--hard", new], worktree_root)

    contents = rewound.replayed_contents(flow["group_id"], {old: new}, worktree_root)
    assert rewound.record_replayed(contents, "op_2") == 1 == rewound.record_replayed(contents, "op_2")

    after = told(work, "j")
    assert [(c["commit_sha"], c["parent_sha"], c["in_source"]) for c in after["commits"]] == [(new, base, True)]
    assert lines_of(work, after) == [("merge", 2, "b")] and after["summary"]["rewinds"] == []
    assert numbers(after)["merge_count"] == 1 and numbers(after)["file_count"] == 1


def test_a_chat_commit_and_both_kinds_of_pull_are_recorded_for_the_card_named(begin, flow, worktree_root):
    work = begin(["r a d s"])
    flow_id, card = flow["group_id"], work.keys["a"]
    start = head(worktree_root)
    for name in ("one.txt", "two.txt"):
        (worktree_root / name).write_text(name, encoding="utf-8")
        git.run(["add", "-A"], worktree_root)
        git.run(["commit", "-m", name], worktree_root)
    tip = head(worktree_root)
    merge = git.run(["commit-tree", "HEAD^{tree}", "-p", start, "-p", tip, "-m", "pull"], worktree_root)

    assert record.record_direct_commit(group_id=flow_id, node_key=card, commit_sha=tip)["file_count"] == 1
    forward = record.record_pull_commit(group_id=flow_id, node_key="pulled", commit_sha=tip, before_sha=start)
    resolved = record.record_pull_commit(group_id=flow_id, node_key="merged", commit_sha=merge, resolved=True)
    wrong = record.record_pull_commit(group_id=flow_id, node_key="wrong", commit_sha=start, before_sha=tip)

    assert (forward["file_count"], resolved["file_count"], wrong["error_code"]) == (2, 2, "not_fast_forward")
    kinds = {key: [(c["commit_kind"], c["parent_sha"]) for c in service.card_commits(flow_id, key)]
             for key in (card, "pulled", "merged")}
    assert kinds == {card: [("work", git.run(["rev-parse", f"{tip}^"], worktree_root))], "pulled": [("merge", start)],
                     "merged": [("conflict_resolution", start)]}
