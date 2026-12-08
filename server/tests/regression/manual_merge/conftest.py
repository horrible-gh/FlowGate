"""Fixtures of the manual merge regression tests: a provisioned Git-integrated Flow."""
import pytest

from testkit.seed import infra_git


@pytest.fixture
def slot(store, git_remote):
    """``infra_git.Slot`` of a Git-integrated project whose Flow has its worktree (git missing: skipped)."""
    return infra_git.provision(infra_git.integrated_slot(git_remote("main")))
