"""Fixtures for runs through a subflow."""
import pytest

from testkit.seed import flow_graph_work


@pytest.fixture
def begin(flow, admin_user):
    """``begin(main, inside, mode=, subflow=)``: the drawing confirmed and its run started."""
    def go(main, inside=(), **command):
        return flow_graph_work.begin(flow, admin_user, main, inside, **command)

    return go
