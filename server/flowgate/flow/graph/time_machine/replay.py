"""Lay the commits that stay on a moved branch again: new commit objects only, no branch, index or file is touched.

``span`` reads the commits a move can concern, ``tainted`` tells which of them hold a dropped commit, ``lay`` makes them
again, oldest first. Each is the original's own change (its first parent to it) on the new first parent, with every
parent replaced by its new commit, so a conflict someone resolved by hand stays resolved. A dropped commit gets no new
one: what stood on it stands on the commit in its place. ``lay`` stops at a commit whose change does not fit any more.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Collection, Optional

from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.time_machine.git_revert import _run_raw
from flowgate.flow.graph.time_machine.git_revert_state import GitReadError, _lines, _read
from flowgate.infra.git.command import GIT_LOCAL_TIMEOUT_SEC

_OID = re.compile(rb"[0-9a-f]{64}|[0-9a-f]{40}")
_META = "%an%x00%ae%x00%ad%x00%cd%x00%B"


class Unverified(Exception):
    """A commit does not have the shape a move needs."""

    def __init__(self, commit_sha: str):
        super().__init__(commit_sha)
        self.commit_sha = commit_sha


@dataclass
class Span:
    order: list[str] = field(default_factory=list)                  # oldest first
    parents: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Conflict:
    """``commit`` could not be laid on ``parents[0]``. ``tree``: the merged tree (its conflicted files with markers);
    ``stages``: the index entries of each conflicted path, ``{path bytes: [[mode, oid, stage]]}``."""
    commit: str
    parents: list[str]
    tree: str
    stages: dict[bytes, list[list[str]]]


def parents_of(repo, shas: Collection[str]) -> dict[str, list[str]]:
    """The parents of each commit; a commit the repository does not have raises."""
    if not shas:
        return {}
    found = {}
    for line in _lines(repo, ["rev-list", "--no-walk=unsorted", "--parents", *sorted(shas)]):
        sha, *parents = line.split()
        found[sha] = parents
    return found


def span(repo, tips: Collection[str], dropped: Collection[str]) -> Span:
    """The commits of ``tips`` down to below the oldest dropped one. What only a dropped merge brought in is left out:
    of a dropped commit the first parent goes on alone."""
    if not dropped or not tips:
        return Span()
    floors = sorted({parents[0] for parents in parents_of(repo, dropped).values() if parents})
    below = _lines(repo, ["merge-base", "--octopus", *floors])[:1] if floors else []
    found = Span()
    for line in _lines(repo, ["rev-list", "--topo-order", "--reverse", "--parents", *sorted(set(tips)),
                              *("^" + sha for sha in below)]):
        sha, *parents = line.split()
        found.order.append(sha)
        found.parents[sha] = parents
    stays, left = set(), list(tips)
    while left:
        sha = left.pop()
        if sha in found.parents and sha not in stays:
            stays.add(sha)
            left.extend(found.parents[sha][:1] if sha in dropped else found.parents[sha])
    return Span([sha for sha in found.order if sha in stays], {sha: found.parents[sha] for sha in stays})


def tainted(commits: Span, dropped: Collection[str]) -> dict[str, frozenset]:
    """``{commit: the dropped commits it is or holds}``; a commit that holds none is left out."""
    held: dict[str, frozenset] = {}
    dropped = set(dropped)
    for sha in commits.order:
        found = frozenset().union(*(held.get(parent, frozenset()) for parent in commits.parents[sha]))
        if sha in dropped:
            found |= {sha}
        if found:
            held[sha] = found
    return held


def check(commits: Span, dropped: Collection[str], held: dict[str, frozenset]) -> None:
    """A merge that stays may not bring a dropped commit in by itself: its change would hold that commit's content."""
    for sha in commits.order:
        parents = commits.parents[sha]
        if sha in dropped or sha not in held:
            continue
        if any(held.get(parent, frozenset()) - held.get(parents[0], frozenset()) for parent in parents[1:]):
            raise Unverified(sha)


def reaches(commits: Span, tip: str, sha: str) -> bool:
    seen, left = set(), [tip]
    while left:
        at = left.pop()
        if at == sha:
            return True
        if at not in seen:
            seen.add(at)
            left.extend(commits.parents.get(at, ()))
    return False


def _merged(repo, base: str, onto: str, commit: str) -> tuple[str, dict[bytes, list[list[str]]]]:
    """``(tree, conflicted paths)`` of the change from ``base`` to ``commit`` on ``onto``."""
    proc = _run_raw(repo, ["merge-tree", "--write-tree", "-z", f"--merge-base={base}", onto, commit])
    tree = _OID.match(proc.stdout or b"")
    if proc.returncode not in (0, 1) or tree is None:
        raise GitReadError(f"merge-tree failed: {(proc.stderr or b'').decode('utf-8', 'replace').strip()[:200]}")
    stages: dict[bytes, list[list[str]]] = {}
    if proc.returncode == 1:
        for record in proc.stdout[tree.end() + 1:].split(b"\0"):
            if not record:
                break
            meta, _tab, raw = record.partition(b"\t")
            stages.setdefault(raw, []).append(meta.decode("ascii").split())
        if not stages:
            raise GitReadError("merge-tree named no conflicted path")
    return tree.group().decode("ascii"), stages


def recommit(repo, original: str, tree: str, parents: list[str]) -> str:
    """The commit ``original`` again with ``tree`` and ``parents``. Everything else in it is given, none left to the
    server's environment: the original's message, author and both times; the committer is the application's."""
    name, email, authored, committed, message = _read(
        repo, ["log", "-1", "--date=raw", "--format=" + _META, original]).split("\0", 4)
    proc = git._run_git(
        [*git._GIT_IDENT, "-c", "i18n.commitEncoding=UTF-8", "commit-tree", tree,
         *(arg for parent in parents for arg in ("-p", parent)), "-m", message.rstrip("\n")], cwd=repo,
        author_env={"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email, "GIT_AUTHOR_DATE": "@" + authored},
        extra_env={"GIT_COMMITTER_DATE": "@" + committed}, timeout=GIT_LOCAL_TIMEOUT_SEC)
    made = (proc.stdout or "").strip()
    if proc.returncode != 0 or not _OID.fullmatch(made.encode()):
        raise GitReadError(f"commit-tree failed: {(proc.stderr or '').strip()[:200]}")
    return made


def _new_parents(old: list[str], names: dict[str, str]) -> list[str]:
    return list(dict.fromkeys(names.get(parent, parent) for parent in old))


def lay(repo, commits: Span, dropped: Collection[str], names: dict[str, str]) -> Optional[Conflict]:
    """Extend ``names`` (old commit -> new one; of a dropped commit the one in its place) over ``commits``. A pair that
    is there already is taken as it is. Returns the first commit that conflicts, None when all are laid."""
    for sha in commits.order:
        if sha in names:
            continue
        old = commits.parents[sha]
        if sha in dropped:
            names[sha] = names.get(old[0], old[0])
            continue
        new = _new_parents(old, names)
        if new == old:
            continue
        tree, stages = _merged(repo, old[0], new[0], sha)
        if stages:
            return Conflict(sha, new, tree, stages)
        names[sha] = recommit(repo, sha, tree, new)
    return None


def verify(repo, commits: Span, dropped: Collection[str], kept: dict[str, str]) -> None:
    """The recorded new commits are in the repository on the parents they were recorded with; raises otherwise."""
    made = parents_of(repo, set(kept.values()))
    names = dict(kept)
    for sha in commits.order:
        if sha in dropped:
            first = commits.parents[sha][0]
            names[sha] = names.get(first, first)
        elif sha in kept and made.get(kept[sha]) != _new_parents(commits.parents[sha], names):
            raise Unverified(sha)
