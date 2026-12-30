"""What a join card's reflection holds on a real repository after a conflict or a branch move, and the direct
commits and pulls recorded for a card."""
from flowgate.delivery.gate.merge import conflict
from flowgate.delivery.gate.repository import git_integration
from flowgate.delivery.report.reflection import record, rewound, service
from flowgate.flow.graph.run.result import join
from testkit import git
from testkit.seed.join_reflection import head, laid_again, lines_of, numbers

TWO_LINES = ["r a j d s", "r b j"]          # a on the first line, b on the second
THREE_LINES = ["r a j s", "r b j", "r c j"]
FOUR_LINES = [*THREE_LINES, "r d j"]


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
