"""Reading a card's reflection, and the commits a rewind or a branch move leaves behind."""
from __future__ import annotations

from testkit import git


def numbers(answer) -> dict:
    names = ("in_source", "work_count", "merge_count", "conflict_count", "file_count", "unrecorded_count")
    return {name: answer["summary"][name] for name in names}


def lines_of(work, answer) -> list[tuple]:
    """``(kind, line, last card)`` of the commits, oldest first."""
    names = {key: alias for alias, key in work.keys.items()}
    return [(c["commit_kind"], c["line_no"], names.get(c["source_node_key"])) for c in reversed(answer["commits"])]


def head(folder) -> str:
    return git.run(["rev-parse", "HEAD"], folder)


def laid_again(folder, sha: str, parent: str) -> str:
    """The merge ``sha`` as a branch move makes it again on ``parent``: the same tree and message, another commit."""
    second = git.run(["rev-parse", f"{sha}^2"], folder)
    message = git.run(["log", "-1", "--format=%B", sha], folder)
    return git.run(["commit-tree", f"{sha}^{{tree}}", "-p", parent, "-p", second, "-m", message], folder)


def undo(folder, sha: str, operation: str, trailer: str = "FlowGate-Reverts", named: str = "") -> str:
    """A commit that undoes ``sha`` (a merge: all it brought in) and says so as a rewind does; returns it. ``named``:
    the commit id the message has instead."""
    merge = len(git.run(["rev-list", "--parents", "-n", "1", sha], folder).split()) > 2
    git.run(["revert", "--no-commit", *(["-m", "1"] if merge else []), sha], folder)
    git.run(["commit", "-m", "undo", "-m", f"FlowGate-Time-Machine: {operation}\n{trailer}: {named or sha}"], folder)
    return head(folder)


def written(folder, name: str) -> str:
    """A commit that adds the file ``name``."""
    (folder / name).write_text(name, encoding="utf-8")
    git.run(["add", "-A"], folder)
    git.run(["commit", "-m", name], folder)
    return head(folder)


def contents(folder, but=("README.md", "shared.txt")) -> dict[str, str]:
    """The files of the branch as they are in the folder, without those the repository started with."""
    names = [name for name in git.run(["ls-files"], folder).splitlines() if name not in but]
    return {name: (folder / name).read_text(encoding="utf-8") for name in names}
