"""What Git tells about the commits of a card now: whether they are still in the source, what took them back and which
merge commits a join left. Reads only; a read that fails raises ``record.ReflectionError``.

A commit is in the source when a branch of the Flow holds it and nothing on that branch took it back. Being an ancestor
alone does not tell it: a commit undone by a later commit stays an ancestor. The branch is the Flow branch, and for a
commit the Flow branch does not hold yet (a line before its join) the line branches that hold it.

What a rewind commits names what it undoes in its message (``FlowGate-Reverts``, ``FlowGate-Resolves``), and a rewind
given up names its own commit (``FlowGate-Compensates``), which then undoes nothing. Undoing a merge takes back all the
merge brought in, so the card's own work commit goes with it. The merge need not be the card's: a join's merge that is
undone takes back the work of every card on the line it brought in.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Collection, Iterable, Mapping, Optional

from flowgate.delivery.report.reflection import record
from flowgate.infra.db.connection import to_now_iso_tz
from flowgate.infra.git.worktree.branch_names import line_branch_no, line_branch_pattern

ATTEMPT = "FlowGate-Attempt"
JOIN_LINE, JOIN_CARD = "FlowGate-Join-Line", "FlowGate-Join-Node"
OPERATION = "FlowGate-Time-Machine"
REVERTS, RESOLVES, COMPENSATES = "FlowGate-Reverts", "FlowGate-Resolves", "FlowGate-Compensates"


@dataclass
class Standing:
    """``in_source``: None when it cannot be told. ``removed_*``: the rewind whose commit undid it, if one did.
    ``undoes``: the commit is a rewind's own, not work of the card."""
    in_source: Optional[bool] = None
    removed_operation_id: Optional[str] = None
    removed_at: Optional[str] = None
    undoes: bool = False


def _text(root: Path, args: list[str], data: Optional[bytes] = None) -> str:
    return record._git(args, root, data).decode("utf-8", "replace")


def _trailers(body: str) -> dict[str, str]:
    found = {}
    for line in body.splitlines():
        key, sep, value = line.partition(":")
        if sep and key.startswith("FlowGate-"):
            found[key.strip()] = value.strip()
    return found


def _commits(root: Path, args: list[str], fields: str) -> Iterable[list[str]]:
    """``git log`` of ``args``: ``fields`` (a format each) and the message of every commit, newest first."""
    out = _text(root, ["log", f"--format={fields}%x1f%B%x1e", *args])
    count = fields.count("%x1f") + 1
    for entry in out.split("\x1e"):
        parts = entry.strip("\r\n").split("\x1f", count)
        if len(parts) > count:
            yield parts


def _present(root: Path, shas: Iterable[str]) -> set[str]:
    wanted = sorted(set(shas))
    if not wanted:
        return set()
    lines = _text(root, ["cat-file", "--batch-check"], ("\n".join(wanted) + "\n").encode()).splitlines()
    return {line.split()[0] for line in lines if line.split()[1:2] == ["commit"]}


def _tips(root: Path, flow_branch: str) -> tuple[Optional[str], list[str]]:
    """``(tip of the Flow branch, tips of its line branches)``."""
    flow, line_tips = None, []
    for line in _text(root, ["for-each-ref", "--format=%(objectname) %(refname)", "refs/heads/" + flow_branch,
                             line_branch_pattern(flow_branch)]).splitlines():
        sha, _sep, ref = line.partition(" ")
        name = ref.removeprefix("refs/heads/")
        if name == flow_branch:
            flow = sha
        elif line_branch_no(flow_branch, name) is not None:
            line_tips.append(sha)
    return flow, line_tips


def _held(root: Path, tip: str, shas: set[str]) -> set[str]:
    if not shas:
        return set()
    return shas - set(_text(root, ["rev-list", *sorted(shas), "^" + tip]).split())


def _undone(root: Path, tip: str, floor: Optional[str]) -> tuple[dict[str, tuple], set[str]]:
    """``({undone commit: (operation, when)}, the commits that undo)`` on ``tip`` and not on ``floor``."""
    undone: dict[str, tuple] = {}
    undoing, given_up = set(), set()
    args = ["--fixed-strings", *(f"--grep={key}: " for key in (REVERTS, RESOLVES, COMPENSATES)), tip]
    for sha, when, body in _commits(root, args + (["^" + floor] if floor else []), "%H%x1f%cI"):
        told = _trailers(body)
        if told.get(COMPENSATES):               # newest first: read before the commit it names
            given_up.add(told[COMPENSATES])
            undoing.add(sha)
            continue
        target = told.get(REVERTS) or told.get(RESOLVES)
        if not target:
            continue
        undoing.add(sha)
        if sha not in given_up:
            undone.setdefault(target, (told.get(OPERATION), to_now_iso_tz(when)))
    return undone, undoing


def _merged_onto(root: Path, shas: Iterable[str]) -> dict[str, str]:
    """``{merge: its first parent}`` of the merges among ``shas``. A commit the repository no longer has is left out."""
    present = _present(root, shas)
    if not present:
        return {}
    told = [line.split() for line in _text(root, ["rev-list", "--no-walk", "--parents", *sorted(present)]).splitlines()]
    return {sha: parents[0] for sha, *parents in told if len(parents) > 1}


def standing(root: Path, flow_branch: str, shas: Collection[str], *, floor: Optional[str] = None,
             renamed: Optional[Mapping[str, str]] = None) -> dict[str, Standing]:
    """Where each of a card's commits stands. ``floor``: a commit older than all of them, where the search for what
    undid them ends. ``renamed``: the Flow's commits laid on a moved branch again (old -> new), whichever card's they
    are: a message still names the old. A commit undone twice (its own merge, then the join's) is told by the first."""
    out = {sha: Standing() for sha in shas}
    flow, line_tips = _tips(root, flow_branch)
    if flow is None:
        return out
    present = _present(root, [*shas, *([floor] if floor else [])])
    floor = floor if floor in present else None
    known = present & set(shas)
    on_flow = _held(root, flow, known)
    held_by = [(flow, on_flow)] + [(tip, _held(root, tip, known - on_flow)) for tip in line_tips]
    for sha in known:
        out[sha].in_source = any(sha in held for _tip, held in held_by)
    for tip, held in held_by:
        if not held:
            continue
        undone, undoing = _undone(root, tip, floor)
        for sha in undoing & held:
            out[sha].in_source, out[sha].undoes = False, True
        by_target = {}
        for target, why in reversed(undone.items()):        # oldest first
            while renamed and target in renamed:
                target = renamed[target]
            by_target.setdefault(target, why)
        merged_onto = _merged_onto(root, by_target)
        left = held - undoing
        for target, (operation_id, when) in by_target.items():
            if not left:
                break
            brought = {target}
            if target in merged_onto:       # also a merge of another card: a join's brings in the work of a line
                brought |= set(_text(root, ["rev-list", target, "^" + merged_onto[target]]).split())
            for sha in brought & left:
                found = out[sha]
                found.in_source = False
                if found.removed_at is None:
                    found.removed_operation_id, found.removed_at = operation_id, when
            left -= brought
    return out


def attempt_merges(root: Path, tip: str, attempt_id: str, *, line_tips: Collection[str] = (),
                   commits: Collection[str] = ()) -> list[dict]:
    """The merge commits the join attempt left on the first-parent line of ``tip``, oldest first:
    ``{commit_sha, parent_commit, line_tip, line_no, source_node_key}``.

    A merge is the attempt's when its message names the attempt, when its second parent is one of ``line_tips`` (what
    the attempt asked to merge: a conflict committed by hand has no message of ours) or when it is one of ``commits``
    (already known as the attempt's). ``line_tip`` is always the second parent: a commit id in the message is the old
    one once the branch was moved. ``line_no`` / ``source_node_key``: what the message tells of them, else None."""
    found = []
    for sha, parents, body in _commits(root, ["--first-parent", "--merges", tip], "%H%x1f%P"):
        told, parents = _trailers(body), parents.split()
        joined = told.get(ATTEMPT) == attempt_id and (JOIN_LINE in told or JOIN_CARD in told)
        if not joined and parents[1] not in line_tips and sha not in commits:
            continue
        line = told.get(JOIN_LINE, "") if joined else ""
        found.append({"commit_sha": sha, "parent_commit": parents[0], "line_tip": parents[1],
                      "line_no": int(line) if line.isdigit() else None,
                      "source_node_key": told.get(JOIN_CARD) if joined else None})
    return found[::-1]
