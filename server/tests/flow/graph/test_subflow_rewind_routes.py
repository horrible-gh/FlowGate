"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` with subflows: the subflow card takes back the whole inside and
what follows on the main canvas, a card inside only what follows it."""
import pytest

from testkit import git
from testkit.seed import delivery_gate, flow_graph_work


def rewind(client, work, alias):
    return client.post(f"/api/v1/runs/{work.run_id}/nodes/{work.keys[alias]}/time-machine")


def told(response):
    assert response.status_code == 200, response.json()
    return response.json()["time_machine"]


def aliases(work, node_keys):
    names = {key: alias for alias, key in work.keys.items()}
    return {names[key] for key in node_keys}


@pytest.fixture
def finished(flow, admin_user):
    """``r -> a -> s -> b`` with ``x -> y`` inside ``s``, every card done."""
    work = flow_graph_work.begin(flow, admin_user, ["r a s b"], ["start x y end"])
    for alias in ("a", "x", "y", "b"):
        work.finish(alias)
    return work


@pytest.mark.parametrize("asked, back", [
    ("s", {"start", "x", "y", "end", "b"}),
    ("x", {"x", "y", "end", "b"}),
    ("y", {"y", "end", "b"}),
    ("a", {"a", "start", "x", "y", "end", "b"}),
])
def test_a_rewind_takes_back_what_follows_inside_and_on_the_main_canvas(client, finished, asked, back):
    answer = told(rewind(client, finished, asked))

    assert answer["node_key"] == answer["impact"].get("node_key", answer["node_key"]) == finished.keys[asked]
    assert aliases(finished, answer["impact"]["node_keys"]) == back
    assert finished.told("pending") == back


def test_the_next_command_goes_through_the_subflow_again(client, finished):
    told(rewind(client, finished, "s"))

    finished.start()
    for alias in ("x", "y", "b"):
        finished.finish(alias)

    assert finished.idle_reason() == "completed"


def test_a_subflow_the_run_has_not_entered_cannot_be_rewound(client, flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r a s b"], ["start x end"])

    response = rewind(client, work, "s")

    assert response.status_code == 409, response.json()
    (reason,) = [r for r in response.json()["error"]["params"]["reasons"] if r["code"] == "node_not_done"]
    assert reason["node_key"] == work.keys["s"]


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


def test_a_subflow_whose_end_card_merged_lines_is_rewound_only_from_a_card_of_its_own_line(client, flow, project,
                                                                                         admin_user, git_remote):
    delivery_gate.connect_git(project, git_remote("main"))
    folder = delivery_gate.worktree_path(flow, delivery_gate.open_worktree(flow))
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x end", "start y end"])
    for alias in ("x", "y"):
        work.finish(alias, {f"{alias}.txt": f"{alias}\n"})
    head, states = git.run(["rev-parse", "HEAD"], folder), work.states()

    refused = rewind(client, work, "s")                     # y came in with the merge of the second line

    assert refused.status_code == 409, refused.json()
    assert refused.json()["error"]["code"] == "graph_time_machine_blocked"
    assert (git.run(["rev-parse", "HEAD"], folder), work.states()) == (head, states)

    assert aliases(work, told(rewind(client, work, "x"))["impact"]["node_keys"]) == {"x", "end", "b"}
    files = set(git.run(["ls-tree", "--name-only", "HEAD"], folder).split())
    assert "y.txt" in files and "x.txt" not in files
