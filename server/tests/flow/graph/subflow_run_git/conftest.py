"""The Flow's worktree in a project connected to a bare repository, and a run with a subflow in it."""
import pytest

from testkit.seed import delivery_gate, flow_graph_work


@pytest.fixture
def folder(project, flow, git_remote):
    """The Flow's worktree in a project connected to a bare repository."""
    delivery_gate.connect_git(project, git_remote("main"))
    return delivery_gate.worktree_path(flow, delivery_gate.open_worktree(flow))


@pytest.fixture
def begin(flow, admin_user, folder):
    def go(main, inside):
        return flow_graph_work.begin(flow, admin_user, main, inside)

    return go
