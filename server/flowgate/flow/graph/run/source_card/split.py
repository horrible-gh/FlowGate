"""The commits between two positions of the Flow branch, taken apart into cards.

Only the first-parent line is read: the commits the branch itself moved over. What a commit is follows from its parents
and from what the upstream branch holds, never from its subject:

- the merge of a card's result, or of a line by a join card: its card has it already, so it is left out;
- a pull: a merge whose second parent is on the upstream branch, or a stretch the branch was only moved forward over
  (commits that are on the upstream branch themselves). Each merge is one card and each stretch is one card;
- anything else is the chat's work. Work with nothing of the above in between is one card.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from flowgate.flow.graph.model.graph_model import BASE_PULL_PALETTE_ID, CHAT_WORK_PALETTE_ID

_ATTEMPT_TRAILER = "%(trailers:key=FlowGate-Attempt,valueonly,separator=%x2C)"


class GitUnreadable(RuntimeError):
    """Git could not answer; nothing may be concluded from it."""


@dataclass(frozen=True)
class Commit:
    sha: str
    parents: tuple          # tuple[str, ...]
    by_card: bool           # it says itself that it merged a card's result

    @property
    def merge(self) -> bool:
        return len(self.parents) > 1


@dataclass(frozen=True)
class Segment:
    card: str               # CHAT_WORK_PALETTE_ID | BASE_PULL_PALETTE_ID
    start_head: str         # where the branch stood before the first commit
    commits: tuple          # tuple[str, ...]: oldest first

    @property
    def end_head(self) -> str:
        return self.commits[-1]


def git(root: Path, *args: str, ok: tuple = (0,)) -> str:
    from flowgate.delivery.gate.merge import review as gs
    proc = gs._run_git(list(args), cwd=root)
    if proc.returncode not in ok:
        raise GitUnreadable(f"git {args[0]} ended with {proc.returncode}")
    return proc.stdout or ""


def head_of(root: Path) -> str:
    return git(root, "rev-parse", "--verify", "HEAD^{commit}").strip()


def is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    from flowgate.infra.git.refs import _is_ancestor
    held = _is_ancestor(root, ancestor, descendant)
    if held is None:
        raise GitUnreadable("git merge-base gave no answer")
    return held


def commits_between(root: Path, start: str, end: str) -> list[Commit]:
    """The first-parent commits after ``start`` up to ``end``, oldest first."""
    out = []
    listed = git(root, "log", "--first-parent", "--reverse", f"--format=%H%x00%P%x00{_ATTEMPT_TRAILER}%x1e",
                 f"{start}..{end}")
    for record in listed.split("\x1e"):
        if record.strip():
            sha, parents, attempt = record.strip("\n").split("\0")
            out.append(Commit(sha, tuple(parents.split()), bool(attempt.strip())))
    return out


def upstream_refs(root: Path, name: Optional[str]) -> list[str]:
    """The upstream branch as the repository holds it: the local branch and what was last fetched of it."""
    if not name:
        return []
    plain = name[len("origin/"):] if name.startswith("origin/") else name
    from flowgate.delivery.gate.merge import review as gs
    return [ref for ref in (f"refs/heads/{plain}", f"refs/remotes/origin/{plain}")
            if gs._run_git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd=root).returncode == 0]


def _own_commits(root: Path, start: str, end: str, upstream: list[str]) -> Optional[set[str]]:
    """The commits after ``start`` the upstream branch does not have. None: there is no upstream branch."""
    if not upstream:
        return None
    return set(git(root, "rev-list", end, f"^{start}", *(f"^{ref}" for ref in upstream)).split())


def segments(root: Path, start: str, end: str, upstream_name: Optional[str], attempts: Iterable[dict]) -> list[Segment]:
    """The cards between ``start`` and ``end`` in branch order. ``attempts``: the Flow's attempts that name a commit.
    A branch taken back behind ``start`` holds nothing to tell apart."""
    if start == end or not is_ancestor(root, start, end):
        return []
    attempts = list(attempts)
    integrated = {a["integrated_commit"] for a in attempts if a.get("integrated_commit")}
    results = {a["result_commit"] for a in attempts if a.get("result_commit")}
    own = _own_commits(root, start, end, upstream_refs(root, upstream_name))

    def upstream_has(sha: str) -> bool:
        return own is not None and sha not in own

    out: list[Segment] = []
    before, first, held, kind = start, start, [], None

    def close() -> None:
        if held:
            out.append(Segment(BASE_PULL_PALETTE_ID if kind == "forward" else CHAT_WORK_PALETTE_ID, first, tuple(held)))
            held.clear()

    for commit in commits_between(root, start, end):
        others = commit.parents[1:]
        if commit.by_card or commit.sha in integrated or results & set(others):
            close()
        elif upstream_has(commit.sha) or not (others and upstream_has(others[0])):
            now = "forward" if upstream_has(commit.sha) else "work"
            if held and now != kind:
                close()
            if not held:
                first, kind = before, now
            held.append(commit.sha)
        else:
            close()
            out.append(Segment(BASE_PULL_PALETTE_ID, before, (commit.sha,)))
        before = commit.sha
    close()
    return out
