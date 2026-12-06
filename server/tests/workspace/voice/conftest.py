"""Fixtures shared by the workspace/voice tests."""
import pytest

from testkit import seed
from testkit.fakes.workspace_voice import voice  # noqa: F401  (registers the fixture)


@pytest.fixture
def worker_client(api_client):
    """A client signed in as an ordinary (non-administrator) user."""
    return api_client(seed.users.create_user())


@pytest.fixture
def other_client(api_client):
    """A second ordinary user, to prove that one user cannot touch another user's stream."""
    return api_client(seed.users.create_user())
