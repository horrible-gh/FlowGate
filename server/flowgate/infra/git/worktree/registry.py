"""The worktrees of a repository as ``git worktree list`` names them."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from flowgate.infra.git.command import _run_git
from util.secret_redaction import MASK


@dataclass(frozen=True)
class RegisteredWorktree:
    path: str
    head: Optional[str]
    branch: Optional[str]  # full ref name; None when HEAD is detached
    prunable: bool


# One line of the plain ``git worktree list``; a masked branch name has lost its "]".
_LINE = re.compile(r"(?P<path>.+?) +(?:\(bare\)|(?P<head>[0-9a-f]{40,}|\*{3}) +(?:\[(?P<name>.+?)\]?|\(.+?\)))"
                   r"(?: locked)?(?P<prunable> prunable)?")


def read_worktrees(repo: Path) -> tuple:
    """``(git result, [RegisteredWorktree, ...])`` in Git's order, prunable entries included.

    A failed command gives no entries; what that means is the caller's decision.

    ``_run_git`` masks "token <word>" across line ends, and the value of "token=<value>" across NULs: a branch
    name can swallow the start of the next entry in either porcelain format. ``-z`` is read first; the entries
    a mask touched are read again from the plain list, where "]" or the line end stops every mask."""
    proc = _run_git(["worktree", "list", "--porcelain", "-z"], cwd=repo)
    if proc.returncode != 0:
        return proc, []
    entries = []
    for block in (proc.stdout or "").split("\0\0"):
        fields = {key: value for key, _, value in (line.partition(" ") for line in block.split("\0"))}
        if fields.get("worktree") and MASK not in block:
            entries.append(RegisteredWorktree(
                path=fields["worktree"], head=fields.get("HEAD"), branch=fields.get("branch"),
                prunable="prunable" in fields))
    if MASK not in (proc.stdout or ""):
        return proc, entries
    plain = _run_git(["-c", "core.abbrev=no", "-c", "core.quotePath=false", "worktree", "list"], cwd=repo)
    if plain.returncode != 0:
        return plain, []
    whole = {entry.path: entry for entry in entries}
    listed = [_from_line(repo, line) for line in (plain.stdout or "").splitlines()]
    return proc, [whole.get(entry.path, entry) for entry in listed]


def _from_line(repo: Path, line: str) -> RegisteredWorktree:
    found = _LINE.fullmatch(line)
    if found is None:  # the folder's own path is masked to the line end
        return RegisteredWorktree(path=line, head=None, branch=None, prunable=False)
    head, name = found["head"], found["name"]
    branch = f"refs/heads/{name}" if name else None
    if name and MASK not in name:
        # The list shortens the name, and a folder name ending in "token" masks the commit after it.
        full = _run_git(["rev-parse", name, "--symbolic-full-name", name], cwd=repo)
        values = (full.stdout or "").split()
        if full.returncode == 0 and len(values) == 2:
            head, branch = values
    return RegisteredWorktree(path=found["path"], head=None if head == MASK else head, branch=branch,
                              prunable=bool(found["prunable"]))
