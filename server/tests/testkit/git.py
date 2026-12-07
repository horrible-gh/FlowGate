"""Real git repositories for tests: one original per shape per session, a byte copy per test.

Product clone / fetch / worktree operations stay real; only the seed commits are prepared here.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from testkit.plugin import limits


def run(args, cwd) -> str:
    """Run ``git <args>`` in ``cwd`` with a fixed identity and return stdout; fail on a non-zero exit."""
    env = {**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@t"}
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=env)
    assert proc.returncode == 0, f"git {args}: {proc.stderr}"
    return proc.stdout.strip()


def _init_pair(root: Path) -> tuple[Path, Path]:
    bare, seed = root / "origin.git", root / "seed"
    run(["init", "--bare", "-b", "main", str(bare)], root)
    run(["init", "-b", "main", str(seed)], root)
    return bare, seed


def _commit_all(seed: Path, message: str) -> None:
    run(["add", "-A"], seed)
    run(["commit", "-m", message], seed)


def seed_main(root: Path) -> tuple[Path, Path]:
    """One commit on ``main``, pushed."""
    bare, seed = _init_pair(root)
    (seed / "README.md").write_text("hello\n", encoding="utf-8")
    (seed / "shared.txt").write_text("base\n", encoding="utf-8")
    _commit_all(seed, "init")
    run(["remote", "add", "origin", str(bare)], seed)
    run(["push", "origin", "main"], seed)
    return bare, seed


def seed_release_branches(root: Path) -> tuple[Path, Path]:
    """``main`` plus ``develop`` and ``release`` at the same commit."""
    bare, seed = _init_pair(root)
    (seed / "README.md").write_text("hello\n", encoding="utf-8")
    (seed / "shared.txt").write_text("line1\n", encoding="utf-8")
    _commit_all(seed, "init")
    run(["remote", "add", "origin", str(bare)], seed)
    run(["push", "origin", "main", "main:develop", "main:release"], seed)
    return bare, seed


def seed_feature_branch(root: Path) -> tuple[Path, Path]:
    """Two commits on ``main``, an ``old`` and a ``remote-only`` branch, and ``feature/v0.2.0`` one ahead."""
    bare, seed = _init_pair(root)
    for number in (1, 2):
        (seed / f"f{number}.txt").write_text(f"{number}\n", encoding="utf-8")
        _commit_all(seed, f"c{number}")
    run(["remote", "add", "origin", str(bare)], seed)
    run(["push", "origin", "main", "main~1:refs/heads/old", "main:refs/heads/remote-only"], seed)
    run(["checkout", "-b", "feature/v0.2.0"], seed)
    (seed / "v02.txt").write_text("v02\n", encoding="utf-8")
    _commit_all(seed, "v02")
    run(["push", "origin", "feature/v0.2.0"], seed)
    return bare, seed


SHAPES = {
    "main": seed_main,
    "release-branches": seed_release_branches,
    "feature-branch": seed_feature_branch,
}


class GitRepositoryFactory:
    """One immutable original per shape per pytest session (per xdist worker).

    A copy is made of bytes (objects included): never a clone, a link or a worktree registered on
    the original. There is no reuse across runs and no fallback after an original fails to build.
    """

    def __init__(self, root, shapes=None):
        self.root = Path(root)
        self.shapes = dict(SHAPES if shapes is None else shapes)
        self._originals = {}
        self._errors = {}

    def _original(self, shape):
        if shape in self._errors:
            raise RuntimeError(f"Git original {shape} failed") from self._errors[shape]
        if shape not in self._originals:
            root = self.root / f"shape-{len(self._originals) + len(self._errors)}"
            try:
                with limits.session_prep():
                    root.mkdir(parents=True)
                    bare, seed = self.shapes[shape](root)
                    assert bare.is_dir() and (seed / ".git").is_dir()
                    for gitdir in (bare, seed / ".git"):
                        assert not (gitdir / "worktrees").exists(), "original has worktrees"
                        assert not (gitdir / "objects/info/alternates").exists(), "shared objects"
                    for path in root.rglob("*"):
                        assert not path.is_symlink(), "original must contain independent files"
                        if path.is_file():
                            path.chmod(stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
            except Exception as error:
                self._errors[shape] = error
                raise
            self._originals[shape] = (bare, seed)
        return self._originals[shape]

    def __call__(self, shape, destination) -> tuple[Path, Path]:
        """Copy ``shape`` into ``destination`` and return ``(bare, seed)``: the remote and a clone of it."""
        if shape not in self.shapes:
            raise KeyError(f"unknown git shape: {shape}")   # before anything is created
        destination = Path(destination)
        original_bare, original_seed = self._original(shape)
        bare, seed = destination / "origin.git", destination / "seed"
        shutil.copytree(original_bare, bare, copy_function=shutil.copyfile)
        shutil.copytree(original_seed, seed, copy_function=shutil.copyfile)
        run(["remote", "set-url", "origin", str(bare)], seed)
        return bare, seed


@pytest.fixture(scope="session")
def git_repositories(tmp_path_factory) -> GitRepositoryFactory:
    """``git_repositories(shape, destination)`` copies a prepared repository pair for one test."""
    if shutil.which("git") is None:
        pytest.skip("git binary not on PATH")
    return GitRepositoryFactory(tmp_path_factory.mktemp("git-originals"))
