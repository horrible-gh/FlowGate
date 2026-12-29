"""A Flow with two lines and their join in a project connected to a repository."""
import pytest

from testkit.seed import flow_graph_rewind as rewinds, flow_graph_work

JOINED = ["r a j c s", "r b j"]
A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}


@pytest.fixture
def folder(project, flow, git_remote):
    return rewinds.connected(project, flow, git_remote("main"))


@pytest.fixture
def joined(flow, admin_user, folder):
    """Both lines and their join done, c waiting."""
    work = flow_graph_work.begin(flow, admin_user, JOINED)
    work.finish("a", A)
    work.finish("b", B)
    assert rewinds.texts(folder) == {**A, **B}
    return work
