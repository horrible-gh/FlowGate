"""Move one Graph attempt directory (its owner marker and worktree) to another place, and back.

The worktree is moved by ``git worktree move`` so the repository keeps knowing where it is; the rest is renamed.
A directory with no linked worktree (none added yet, or its link is gone) is renamed as it is."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from flowgate.infra.git.command import _run_git

_log = logging.getLogger(__name__)

TREE = "tree"


class AttemptMoveError(Exception):
    """The directory could not be moved; what was done so far is undone by ``revert``."""


@dataclass
class AttemptMove:
    directory: Path
    target: Path
    repo: Optional[Path] = None   # the repository the worktree belongs to
    made: bool = False
    done: list = field(default_factory=list)   # [(by git, from, to)], in order

    def apply(self) -> None:
        self.target.parent.mkdir(parents=True, exist_ok=True)
        tree = self.directory / TREE
        if tree.is_symlink() or not (tree / ".git").exists():
            os.rename(self.directory, self.target)
            self.done.append((False, self.directory, self.target))
            return
        if self.repo is None:
            raise AttemptMoveError("repository not found")
        self.target.mkdir()
        self.made = True
        proc = _run_git(["worktree", "move", str(tree), str(self.target / TREE)], cwd=self.repo)
        if proc.returncode != 0:
            raise AttemptMoveError((proc.stderr or "").strip()[:300])
        self.done.append((True, tree, self.target / TREE))
        for entry in sorted(self.directory.iterdir()):
            os.rename(entry, self.target / entry.name)
            self.done.append((False, entry, self.target / entry.name))
        self.directory.rmdir()

    def revert(self) -> None:
        """Best effort; a step that cannot be undone is logged and the content stays where it is."""
        try:
            for by_git, source, target in reversed(self.done):
                source.parent.mkdir(parents=True, exist_ok=True)
                if not by_git:
                    os.rename(target, source)
                    continue
                proc = _run_git(["worktree", "move", str(target), str(source)], cwd=self.repo)
                if proc.returncode != 0:
                    _log.error("could not move the attempt worktree %s back: %s", target,
                               (proc.stderr or "").strip()[:300])
            if self.made:
                self.target.rmdir()
            if self.target.parent.is_dir() and not any(self.target.parent.iterdir()):
                self.target.parent.rmdir()
        except OSError:
            _log.error("could not restore the attempt directory %s", self.directory, exc_info=True)

    def drop_emptied(self) -> None:
        """After the move is settled: the ``attempts/`` and number folders it emptied."""
        for folder in (self.directory.parent, self.directory.parent.parent):
            try:
                folder.rmdir()
            except OSError:
                pass
