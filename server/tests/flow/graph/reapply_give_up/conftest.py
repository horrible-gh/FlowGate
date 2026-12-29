"""A chat or pull card taken back whose work does not fit any more."""
import pytest

from testkit.seed import flow_source_again


@pytest.fixture
def again(client, project, flow, admin_user, git_remote):
    """``again("chat")`` / ``again("pull")``: the card taken back, its work does not fit any more."""
    def make(alias, **latest) -> flow_source_again.Again:
        return flow_source_again.begin(client, project, flow, admin_user, git_remote, alias, **latest)

    return make
