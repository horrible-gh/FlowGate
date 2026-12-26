"""Fixtures of the git tests; the stand-ins live in ``testkit.fakes.infra_git``."""
import pytest

from testkit.fakes.infra_git import execution_crash, group_lock, no_git_program, process_table  # noqa: F401
from testkit.seed import infra_git


@pytest.fixture
def integrated(store, git_remote, monkeypatch):
    """A Git-integrated project and Flow without a slot; a busy lock answers at once instead of waiting."""
    monkeypatch.setenv("FLOWGATE_INTERACTIVE_WAIT_SEC", "0")
    return infra_git.integrated_slot(git_remote())


@pytest.fixture
def project_id(store):
    """A project to take locks in (no Git integration needed)."""
    from testkit.seed import projects, users

    return projects.create_project(users.create_admin())["project_id"]


@pytest.fixture
def provisioned(integrated):
    """The same, with the base checkout cloned and the Flow's slot made by ``ensure_worktree``."""
    return infra_git.provision(integrated)
