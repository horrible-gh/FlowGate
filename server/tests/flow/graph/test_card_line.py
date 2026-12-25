"""The branch of the line a card is on (``graph_source_hooks.card_line``), read from the run's records on a Flow with a
real Git worktree."""
import pytest

from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.infra.git.worktree import service as worktree
from testkit import seed
from testkit.seed import delivery_gate, flow_graph
from testkit.seed.graph_test_cards import GraphCards


@pytest.fixture
def repo_flow(project, git_remote, storage_root):
    delivery_gate.connect_git(project, git_remote("main"))
    flow = seed.flows.create_flow(project)
    return {**flow, "branch": delivery_gate.open_worktree(flow)["branch"]}


def test_only_a_card_of_another_line_has_a_line_branch(client, repo_flow, admin_user, store):
    """``r -> a`` and ``r -> b`` (connected in that order): ``a`` continues line 1, ``b`` heads line 2."""
    nodes = [flow_graph.root("r"), flow_graph.card("a"), flow_graph.card("b")]
    keys = flow_graph.confirm(repo_flow, admin_user, nodes, [("r", "a"), ("r", "b")])["keys"]
    run_id = flow_graph.start(repo_flow, admin_user)["run_id"]
    graph = GraphCards(repo_flow, run_id, keys, {}, admin_user, store)
    flow_id = repo_flow["group_id"]
    assert graph_source_hooks.card_line(flow_id, "node_missing") is None

    for alias in ("a", "b"):
        graph.attempt(alias, input_commit=None, prepared=False)

    assert graph_source_hooks.card_line(flow_id, keys["a"]) is None
    assert graph_source_hooks.card_line(flow_id, keys["b"]) == worktree.line_branch_name(repo_flow["branch"], 2)
