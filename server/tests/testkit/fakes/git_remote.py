"""Git remote: a real bare repository in a temporary folder."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from testkit import git


@dataclass
class GitRemote:
    bare: Path    # the remote (a bare repository)
    seed: Path    # a working clone whose ``origin`` is ``bare``

    @property
    def url(self) -> str:
        return str(self.bare)

    def git(self, *args: str, cwd: Path | None = None) -> str:
        """Run a real git command in the working clone (or in ``cwd``)."""
        return git.run(list(args), cwd or self.seed)

    def branches(self) -> list[str]:
        """Branch names that exist on the remote."""
        listed = git.run(["for-each-ref", "--format=%(refname:short)", "refs/heads"], self.bare)
        return sorted(line for line in listed.splitlines() if line)


@pytest.fixture
def git_remote(git_repositories, tmp_path):
    """Factory: ``git_remote()`` or ``git_remote("release-branches")`` returns a fresh ``GitRemote``."""
    made = []

    def make(shape: str = "main") -> GitRemote:
        destination = tmp_path / f"git-remote-{len(made)}"
        destination.mkdir()
        bare, seed = git_repositories(shape, destination)
        remote = GitRemote(bare=bare, seed=seed)
        made.append(remote)
        return remote

    return make
