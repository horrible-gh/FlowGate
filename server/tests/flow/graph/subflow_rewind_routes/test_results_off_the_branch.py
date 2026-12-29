"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` with subflows: the results of the cards taken back leave
the branch of the Flow."""
import pytest

from testkit import git
from testkit.seed import delivery_gate, flow_graph_work
from testkit.seed.flow_graph_rewind import aliases, ask as rewind, told


def test_a_rewound_subflow_takes_its_results_off_the_branch(client, flow, project, admin_user, git_remote):
    delivery_gate.connect_git(project, git_remote("main"))
    folder = delivery_gate.worktree_path(flow, delivery_gate.open_worktree(flow))
    work = flow_graph_work.begin(flow, admin_user, ["r a s b"], ["start x y end"])
    for alias in ("a", "x", "y"):
        work.finish(alias, {f"{alias}.txt": f"{alias}\n"})

    answer = told(rewind(client, work, "s"))

    assert len(answer["reverts"]) == 2
    files = set(git.run(["ls-tree", "--name-only", "HEAD"], folder).split())
    assert "a.txt" in files and not {"x.txt", "y.txt"} & files


def test_a_card_is_rewound_after_the_unchanged_card_that_followed_it(client, flow, project, admin_user, git_remote):
    delivery_gate.connect_git(project, git_remote("main"))
    folder = delivery_gate.worktree_path(flow, delivery_gate.open_worktree(flow))
    work = flow_graph_work.begin(flow, admin_user, ["r a b s"], ["start x end"])
    work.finish("a", {"a.txt": "a\n"})
    work.finish("b", {})
    merged, unchanged = work.attempt("a")["integrated_commit"], work.attempt("b")
    assert merged == unchanged["input_commit"] == unchanged["integrated_commit"]     # b holds a's merge, none of its own

    assert told(rewind(client, work, "b"))["reverts"] == []
    answer = told(rewind(client, work, "a"))

    assert len(answer["reverts"]) == 1 and {"a", "b"} <= work.told("pending")
    assert "a.txt" not in git.run(["ls-tree", "--name-only", "HEAD"], folder).split()


@pytest.mark.parametrize("asked, back, kept", [
    ("s", {"start", "x", "y", "end", "b"}, set()), ("y", {"y", "end", "b"}, {"x.txt"})])
def test_a_subflow_whose_end_card_merged_lines_is_rewound_from_any_of_its_cards(client, flow, project, admin_user,
                                                                               git_remote, asked, back, kept):
    delivery_gate.connect_git(project, git_remote("main"))
    folder = delivery_gate.worktree_path(flow, delivery_gate.open_worktree(flow))
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x end", "start y end"])
    for alias in ("x", "y"):
        work.finish(alias, {f"{alias}.txt": f"{alias}\n"})

    assert aliases(work, told(rewind(client, work, asked))["impact"]["node_keys"]) == back

    # y came in with the merge of the end card, so it leaves the branch with it and stays on its own line
    assert {"x.txt", "y.txt"} & set(git.run(["ls-tree", "--name-only", "HEAD"], folder).split()) == kept
    assert work.states()["y"] == ("pending" if "y" in back else "done")
