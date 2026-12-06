"""Shared setup of the Snapshot route tests: a project with a Flow, a finished AI run and its worker token.

Snapshot rows and folders come from ``testkit.seed.ai_source``. An *active* (not stale) Snapshot needs the
Flow's own git worktree to compare with, so ``live`` builds a git-integrated project from a real bare repo.
"""
from dataclasses import dataclass

import pytest

from testkit import seed
from testkit.seed import ai_source, infra_git

FILES = {"notes/plan.txt": b"plan v1\n", "notes/more.txt": b"more\n"}


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user, name="snapproj")


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def run(flow, admin_user):
    """A finished AI run of the Flow and the worker token that is current for it."""
    return ai_source.create_cli_run(flow, admin_user)


@pytest.fixture
def worker_client(api_client, run):
    return api_client(token=run["raw_token"])


@pytest.fixture
def outsider(store):
    """A signed-up user with no role in the project."""
    return seed.users.create_user()


@dataclass
class Live:
    """A git-integrated Flow whose worktree holds ``FILES``, with a run of that Flow."""
    slot: object
    run: dict

    def snapshot(self, **kwargs) -> dict:
        return ai_source.publish_snapshot(self.run, FILES, **kwargs)


@pytest.fixture
def live(git_remote, store):
    slot = infra_git.provision(infra_git.integrated_slot(git_remote("main")))
    ai_source.write_worktree(slot.path, FILES)
    owner = seed.users.create_admin()
    return Live(slot, ai_source.create_cli_run(slot.group, owner))
