"""The work of a chat card put into the Flow branch again, commit by commit. Called with the Group's Git lock held.

What to put in is read from the card's reflection and from Git, never from a list of its own. Every commit put in again
names the one it repeats (``SOURCE``), so the latest form of each piece of work is known however often the card was taken
back, and a commit is put in only when it is not in the source now (``history.standing``: a commit undone later is still
an ancestor). So a run cut off by a server stop goes on with what is left, and nothing is put in twice.

The change of a commit is laid on the branch in memory first. What fits is committed with the original's message, author
and times. A change that does not fit is parked for the conflict window as a rewind parks one (``branch_moves.put_down``):
the unmerged index entries only, the files keep their content. The window's commit is that piece of work.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge import conflict, review as git
from flowgate.delivery.report.reflection import history, record as reflection, service as reflections
from flowgate.delivery.report.reflection import store as reflection_store
from flowgate.flow.graph.time_machine import branch_moves, git_revert, replay
from flowgate.flow.graph.time_machine.git_revert_state import GitReadError, _head, _parents, _read, _settled, _subject

SOURCE = "FlowGate-Source-Commit"       # of a commit put in again: the commit whose work it is
WORK = "work"
RESOLVED, GIVEN_UP = "resolved", "given_up"
_OWN_LINES = (f"{history.ATTEMPT}:", f"{SOURCE}:")


@dataclass(frozen=True)
class Work:
    """The card's pieces of work in their latest form, in the order they were first made."""
    left: list[str]             # not in the source
    held: list[dict]            # in the source: the reflection's commits


class Unusable(Exception):
    """It cannot be told what of the card is in the source, or a commit cannot be put in again."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _messages(root: Path, args: list[str]) -> list[tuple[str, dict]]:
    """``(commit, the FlowGate lines of its message)`` of ``git log`` with ``args``."""
    found = []
    for entry in _read(root, ["log", "--format=%H%x1f%B%x1e", *args]).split("\x1e"):
        sha, sep, body = entry.strip("\r\n").partition("\x1f")
        if sep:
            found.append((sha, history._trailers(body)))
    return found


def work(flow_id: str, node_key: str, root: Path) -> Work:
    commits = [c for c in reflections.card_commits(flow_id, node_key) if c["commit_kind"] == WORK and not c["undoes"]]
    shas = [c["commit_sha"] for c in commits]
    repeats = {sha: told[SOURCE] for sha, told in (_messages(root, ["--no-walk=unsorted", *shas]) if shas else ())
               if told.get(SOURCE)}
    moved = reflection_store.replaced_commits(flow_id)
    before_move = {new: old for old, new in moved.items()}
    row_ids = {row["commit_sha"]: int(row["id"]) for row in reflection_store.card_rows(flow_id, node_key)}

    def now(sha: str) -> str:
        while sha in moved:
            sha = moved[sha]
        return sha

    def first(sha: str) -> int:
        """Where the piece of work stands among the card's: the row of the commit it was first made in."""
        seen, at = set(), row_ids.get(sha)
        while sha not in seen:
            seen.add(sha)
            sha = repeats.get(sha) or before_move.get(sha) or sha
            at = row_ids.get(sha, at)
        return at if at is not None else len(row_ids) + max(row_ids.values(), default=0)

    repeated = {now(source) for source in repeats.values()}
    latest = sorted((c for c in reversed(commits) if c["commit_sha"] not in repeated),
                    key=lambda c: first(c["commit_sha"]))
    if any(c["in_source"] is None for c in latest):
        raise Unusable("source_unreadable")
    return Work([c["commit_sha"] for c in latest if not c["in_source"]], [c for c in latest if c["in_source"]])


def _record(row: dict, project_id: str, root: Path, sha: str, attempt_id: Optional[str] = None) -> None:
    reflection.record_direct_commit(group_id=row["group_id"], node_key=row["node_key"], commit_sha=sha, root=root,
                                    project_id=project_id, attempt_id=attempt_id or row["attempt_id"])


def catch_up(row: dict, project_id: str, root: Path) -> None:
    """What a stopped server committed without recording it."""
    known = {r["commit_sha"] for r in reflection_store.card_rows(row["group_id"], row["node_key"])}
    if not known:
        return
    for sha, told in _messages(root, ["--reverse", "--first-parent", "--fixed-strings", f"--grep={SOURCE}: ", "HEAD"]):
        if sha not in known and told.get(SOURCE) in known:
            _record(row, project_id, root, sha, told.get(history.ATTEMPT))
            known.add(sha)


def take_parked(row: dict, project_id: str, root: Path) -> Optional[str]:
    """The conflict this attempt parked, its window closed (or never opened): ``RESOLVED``, its commit is on the branch
    and recorded, or ``GIVEN_UP``, the files are as they were. None: nothing is parked."""
    step = git_revert._marker(root, row["attempt_id"])
    if step is None:
        return None
    if step.get("resolved"):
        branch_moves._finish_resolution(root, step)
        _record(row, project_id, root, step["resolved"])
    elif _head(root) == step.get("head") and not _settled(root, step["head"]):
        git_revert._restore_pre(root, step.get("pre") or [])
    git_revert._unmark(root, row["attempt_id"])
    return RESOLVED if step.get("resolved") else GIVEN_UP


def _message(root: Path, sha: str, attempt_id: str) -> str:
    lines = [line for line in _read(root, ["log", "-1", "--format=%B", sha]).splitlines()
             if not line.startswith(_OWN_LINES)]
    return "\n".join(lines).rstrip() + f"\n\n{history.ATTEMPT}: {attempt_id}\n{SOURCE}: {sha}"


def put(row: dict, project_id: str, root: Path) -> Optional[int]:
    """All that is left of the card's work goes on the branch. None when done; the conflict window's session when a
    piece of it does not fit. Raises ``Unusable``."""
    head = _head(root)
    onto, made, stuck = head, [], None
    for sha in work(row["group_id"], row["node_key"], root).left:
        parents = _parents(root, sha)
        if not parents:
            raise Unusable("commit_without_parent")
        tree, stages = replay._merged(root, parents[0], onto, sha)
        if stages:
            stuck = replay.Conflict(sha, [onto], tree, stages)
            break
        if tree == branch_moves._tree(root, onto):
            continue                                    # the branch holds this change by other work already
        onto = replay.recommit(root, sha, tree, [onto], _message(root, sha, row["attempt_id"]))
        made.append(onto)
    if made:
        proc = git._run_git([*git._GIT_IDENT, "merge", "--ff-only", onto], cwd=root)
        if proc.returncode != 0 or _head(root) != onto:
            raise Unusable("group_untracked_conflict")   # a file Git does not know is where the work belongs
        for sha in made:
            _record(row, project_id, root, sha)
    return _park(row, project_id, root, stuck) if stuck else None


def _park(row: dict, project_id: str, root: Path, stuck: replay.Conflict) -> int:
    attempt_id, sha = row["attempt_id"], stuck.commit
    try:
        branch_moves.put_down(root, attempt_id, stuck, message=_message(root, sha, attempt_id))
    except git_revert._Refused as refused:
        raise Unusable(refused.code) from refused
    session = conflict.open_tr_conflict_session(
        {"wt_path": root}, kind=git.db_git.SESSION_KIND_TR_REAPPLY, group_id=row["group_id"], ledger_row_id=0,
        doc_id="", doc_code=str(row["node_key"]), target_sha=sha, original_sha=sha, subject=_subject(root, sha), body="",
        extra_context={git_revert.CONTEXT_KEY: {
            "operation_id": attempt_id, "flow_id": row["group_id"], "run_id": row["run_id"], "commit_sha": sha,
            "move": True, "node_key": row["node_key"], "attempt_id": attempt_id}})
    if session is None:
        take_parked(row, project_id, root)
        raise Unusable("conflict_not_parked")
    return int(session["merge_id"])


def parent_of(root: Path, sha: str) -> str:
    parents = _parents(root, sha)
    if not parents:
        raise GitReadError(f"{sha} has no parent")
    return parents[0]
