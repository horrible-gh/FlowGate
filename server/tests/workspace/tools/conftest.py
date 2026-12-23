"""Fixtures shared by the workspace/tools tests."""
import pytest

from testkit import seed
from testkit.fakes.tools_install import installer  # noqa: F401  (fixture)
from testkit.fakes.tools_login import server_logins  # noqa: F401  (fixture)
from testkit.fakes.workspace_tools import tools_server  # noqa: F401  (fixture)


@pytest.fixture
def worker_client(api_client):
    """A client signed in as an ordinary (non-administrator) user."""
    return api_client(seed.users.create_user())
