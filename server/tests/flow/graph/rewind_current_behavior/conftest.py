"""A Flow with a real Git worktree for the time-machine route tests."""
import pytest

from testkit.seed import flow_graph_rewind as rewinds, flow_graph_work


@pytest.fixture
def folder(project, flow, git_remote):
    """The Flow's worktree in a project connected to a bare repository."""
    return rewinds.connected(project, flow, git_remote("main"))


@pytest.fixture
def begin(flow, admin_user, folder):
    def go(main, inside=()):
        return flow_graph_work.begin(flow, admin_user, main, inside)

    return go
