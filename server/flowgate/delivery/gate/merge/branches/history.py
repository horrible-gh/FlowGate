"""Commit history of a project for the commit graph: its refs, its Flows and one page of commits.

A pure read: the refs, one ``git log`` over their tips and the stored Flow rows. It takes no lock, writes nothing and
never reaches the network. ``project_git_status`` is not used here because it repairs Flow states while it reads.

Three branches matter: the project base (what fetch and push work on), the default base (the work base of the newest
Flow) and the base the caller chose, whose first-parent line is the trunk of the graph.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.branches.catalog_names import _branch_context, _one_line
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.worktree.branch_names import FG_FLOW_PREFIX, FG_LINE_PREFIX

DEFAULT_LIMIT = 500
MAX_LIMIT = 1000

# One line per record, NUL after every field. ``_run_git`` masks credential-like text ("token <word>", "cookie: ...")
# across blanks and up to the line end: free text comes last and is closed by NUL, so a mask stays inside its record.
_LOG_FORMAT = "--format=%H%x00%P%x00%cI%x00%an%x00%s%x00"
_REF_FORMAT = "--format=%(objectname)%00%(refname)%00"
_CURSOR = re.compile(r"([1-9][0-9]{0,8})\.([0-9a-f]{64})")
_BRANCH_MERGE_TITLE = re.compile(r"Merge branch '(.+?)'(?: |$)")
_INTERNAL_MERGE_TITLE = re.compile(r"Merge (?:base|line branch|attempt ref) '")
_STATES = {
    "merging": "merging", "awaiting_choice": "waiting", "waiting": "waiting", "merged": "merged", "pushed": "merged",
}


class _FlowNames:
    """Which Flow a branch name stands for (the stored branches first, then the ``fg/flow/`` name itself) and the
    branch each Flow was started from."""

    def __init__(self, project_id: str, rows: list[dict], groups: dict[str, dict], project_base: str):
        self._project_id = project_id
        self._groups = groups
        self._project_base = project_base
        self._stored = {row["branch"]: row["group_id"] for row in rows if row.get("branch")}

    def is_flow(self, branch: str) -> bool:
        return branch in self._stored or branch.startswith(FG_FLOW_PREFIX)

    def group_id(self, branch: str) -> Optional[str]:
        """The Flow's id, or None when no such Flow exists."""
        found = self._stored.get(branch)
        if found is None and branch.startswith(FG_FLOW_PREFIX):
            parts = branch[len(FG_FLOW_PREFIX):].split("/")
            if len(parts) == 2:
                found = ".".join((self._project_id, *parts))
        return found if found in self._groups else None


    def work_base(self, group_id: str) -> str:
        return self._groups[group_id].get("work_base_ref") or self._project_base

    def work_bases(self) -> set[str]:
        return {self.work_base(group_id) for group_id in self._groups}

    def newest_work_base(self) -> str:
        """The work base of the Flow made last; the project base without a Flow."""
        def made(group_id: str) -> tuple[float, int]:
            number = group_id.rsplit(".", 1)[-1]
            created = datetime.fromisoformat(self._groups[group_id]["created_at"])   # stored with and without an offset
            return created.timestamp(), int(number) if number.isdecimal() else 0
        return self.work_base(max(self._groups, key=made)) if self._groups else self._project_base


class _Reach:
    """Which commits each branch tip reaches, from one pass over the commits however many branches there are.

    Every commit gets a bit mask of the tips that reach it. Commits with the same mask are only counted, so comparing
    two tips costs as much as there are different masks.
    """

    def __init__(self, commits: list[dict], tips: list[str]):
        self._bits = {tip: 1 << index for index, tip in enumerate(dict.fromkeys(tips))}
        self._masks = dict(self._bits)
        self._counts: Counter[int] = Counter()
        for commit in commits:   # children first: a mask is complete before it is handed to the parents
            mask = self._masks.get(commit["sha"], 0)
            self._counts[mask] += 1
            for parent in commit["parents"]:
                self._masks[parent] = self._masks.get(parent, 0) | mask

    def contains(self, tip: str, sha: str) -> bool:
        return bool(self._masks.get(sha, 0) & self._bits[tip])

    def ahead_behind(self, tip: str, other: Optional[str]) -> tuple[Optional[int], Optional[int]]:
        if other is None:
            return None, None
        ours, theirs = self._bits[tip], self._bits[other]
        ahead = sum(count for mask, count in self._counts.items() if mask & ours and not mask & theirs)
        behind = sum(count for mask, count in self._counts.items() if mask & theirs and not mask & ours)
        return ahead, behind

    def forked_before(self, tip: str, other: str, limit: str) -> bool:
        """Whether ``tip`` and ``other`` parted at a real ancestor of ``limit``: they share commits, all of them are
        in ``limit``, and ``limit`` itself is not shared."""
        both = self._bits[tip] | self._bits[other]
        shared = [mask for mask in self._counts if mask & both == both]
        return (bool(shared) and all(mask & self._bits[limit] for mask in shared)
                and self._masks[limit] & both != both)


def read_history(project_id: str, limit: int = DEFAULT_LIMIT, cursor: Optional[str] = None,
                 base: Optional[str] = None) -> dict:
    """One page of the history, children before their parents. ``cursor`` is an earlier page's ``next_cursor``;
    ``base`` is the local branch the graph is drawn around, the default base when it is left out."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.base.group_work import _flowgate_owner
    _, base_root, project_base = _branch_context(project_id)
    start, seen_digest = _decode_cursor(cursor) if cursor else (0, None)
    rows = _gs.db_git.list_states_of_project_any(project_id)
    groups = {group["group_id"]: group for group in _gs.db_groups.get_groups_by_projects([project_id])}
    names = _FlowNames(project_id, rows, groups, project_base)

    local, remote = _read_tips(base_root)
    if project_base not in local:
        raise GitServiceError(409, "invalid_state", f"base branch '{project_base}' has no local commit")
    default_base = names.newest_work_base()
    if default_base not in local:
        default_base = project_base
    chosen = base or default_base
    if chosen not in local:
        raise GitServiceError(404, "branch_not_found", "local branch was not found")
    refs = _list_refs(chosen, local, remote, names)
    digest = _tips_digest(refs)   # the chosen base is listed as such, so another base is another digest
    if seen_digest is not None and seen_digest != digest:
        raise GitServiceError(409, "history_moved", "a branch moved since the previous page was read")

    commits = _read_commits(base_root, refs)
    if start and start >= len(commits):
        raise _invalid_cursor()
    # Everything is derived from the first commit on, so a later page carries the same values as a full read.
    by_sha = {commit["sha"]: commit for commit in commits}
    reach = _Reach(commits, [ref["tip"] for ref in refs])
    _classify(commits, by_sha, refs, names)
    _compare_refs(refs, chosen, project_base, local, remote, names, reach)
    _mark_old_refs(refs, default_base, project_base, local, remote, names, reach)
    old = {ref["name"] for ref in refs if ref["old"] and ref["kind"] != "remote"}

    def base_row(branch: str) -> dict:
        ahead, behind = reach.ahead_behind(local[branch], remote.get(branch))
        return {"branch": branch, "tip": local[branch], "remote_tip": remote.get(branch), "ahead": ahead,
                "behind": behind}

    # The choices: every ordinary local branch. Those a Flow was started from stand first, the older ones last.
    forked = names.work_bases()
    ordinary = [name for name in local if name != project_base and _flowgate_owner(
        name, ledger=rows, project_id=project_id, base_root=None, base_branch=project_base) is None]

    end = start + limit
    return {
        "ok": True,
        "base": base_row(chosen),
        "project_base": base_row(project_base),
        "default_base": default_base,
        "base_choices": [project_base, *sorted(
            ordinary, key=lambda name: (2 if name in old else 0 if name in forked else 1, name))],
        "refs": refs,
        "flows": _mark_flows(_flow_rows(rows, groups, names), by_sha, local, old, default_base, project_base, reach),
        "commits": commits[start:end],
        "next_cursor": f"{end}.{digest}" if end < len(commits) else None,
    }


# ── Cursor ─────────────────────────────────────────────────────

def _invalid_cursor() -> GitServiceError:
    return GitServiceError(422, "invalid_cursor", "cursor is not a next_cursor of this history")


def _decode_cursor(cursor: str) -> tuple[int, str]:
    match = _CURSOR.fullmatch(cursor)
    if match is None:
        raise _invalid_cursor()
    return int(match.group(1)), match.group(2)


def _tips_digest(refs: list[dict]) -> str:
    listed = "\n".join(f"{ref['kind']} {ref['name']} {ref['tip']}" for ref in refs)
    return hashlib.sha256(listed.encode("utf-8")).hexdigest()


# ── Git reads ──────────────────────────────────────────────────

def _git_read(base_root: Path, args: list[str]) -> str:
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(args, cwd=base_root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if proc.returncode != 0:
        raise GitServiceError(500, "history_read_failed", "Git could not read the history",
                              diagnostic=_one_line(proc.stderr))
    return proc.stdout or ""


def _read_tips(base_root: Path) -> tuple[dict[str, str], dict[str, str]]:
    """``({local branch: tip}, {origin branch without "origin/": tip})`` without the branches card runs work on."""
    hidden = _run_prefixes()
    local: dict[str, str] = {}
    remote: dict[str, str] = {}
    for line in _git_read(base_root, ["for-each-ref", _REF_FORMAT, "refs/heads", "refs/remotes/origin"]).split("\n"):
        tip, _, ref = line.rstrip("\0").partition("\0")
        if ref.startswith("refs/heads/"):
            local[ref[len("refs/heads/"):]] = tip
        elif ref.startswith("refs/remotes/origin/") and ref != "refs/remotes/origin/HEAD":
            remote[ref[len("refs/remotes/origin/"):]] = tip
    return tuple({name: tip for name, tip in tips.items() if not name.startswith(hidden)} for tips in (local, remote))


def _run_prefixes() -> tuple[str, str]:
    """Name prefixes of the branches card runs work on; they are no part of the graph."""
    from flowgate.delivery.gate.merge.finalize.target import GRAPH_ATTEMPT_BRANCH_PREFIX
    return GRAPH_ATTEMPT_BRANCH_PREFIX, FG_LINE_PREFIX


def _list_refs(base_branch: str, local: dict[str, str], remote: dict[str, str], names: _FlowNames) -> list[dict]:
    refs = [{"name": base_branch, "kind": "base", "tip": local[base_branch], "group_id": names.group_id(base_branch)}]
    shown = [name for name in sorted(local) if name != base_branch]
    for kind in ("local", "flow"):
        refs += [{"name": name, "kind": kind, "tip": local[name], "group_id": names.group_id(name)}
                 for name in shown if names.is_flow(name) == (kind == "flow")]
    refs += [{"name": name, "kind": "remote", "tip": remote[name], "group_id": names.group_id(name)}
             for name in sorted(remote)]
    return refs


def _read_commits(base_root: Path, refs: list[dict]) -> list[dict]:
    """Every commit the refs reach, children before their parents, from a single ``git log``."""
    tips = list(dict.fromkeys(ref["tip"] for ref in refs))
    commits = []
    for line in _git_read(base_root, ["log", "--topo-order", _LOG_FORMAT, *tips, "--"]).split("\n"):
        fields = line.split("\0")
        if len(fields) < 4:
            continue   # the end of the output, or the rest of a title that holds a carriage return
        sha, parents, committed_at, author, subject = (*fields, "")[:5]
        commits.append({
            "sha": sha, "parents": parents.split(), "subject": subject, "author": author,
            "committed_at": committed_at, "kind": "commit", "landed_by": None, "group_id": None,
        })
    return commits


# ── Merges and Flows ───────────────────────────────────────────

def _classify(commits: list[dict], by_sha: dict[str, dict], refs: list[dict], names: _FlowNames) -> None:
    """Fill in ``kind``, ``landed_by`` and ``group_id`` of every commit, seen from the chosen base (the first ref)."""
    mainline = _mainline(by_sha, refs[0]["tip"])
    position = {sha: index for index, sha in enumerate(mainline)}
    hidden = _run_prefixes()
    for commit in commits:
        if len(commit["parents"]) > 1:
            commit["kind"] = "internal_merge"
            if commit["sha"] in position:
                commit["kind"], commit["group_id"] = _mainline_merge(commit["subject"], names, hidden)

    landed = _landed_positions(commits, position)
    for sha, index in landed.items():
        if sha in by_sha:   # a shallow clone names parents it does not hold
            by_sha[sha]["landed_by"] = mainline[index]
            by_sha[sha]["group_id"] = by_sha[mainline[index]]["group_id"]
    in_base = position.keys() | landed.keys()
    for sha, group_id in _open_flow_commits(by_sha, in_base, refs, names).items():
        by_sha[sha]["group_id"] = group_id


def _mainline(by_sha: dict[str, dict], tip: Optional[str]) -> list[str]:
    """The first-parent line of ``tip``, newest first."""
    line = []
    sha = tip
    while sha in by_sha:
        line.append(sha)
        sha = next(iter(by_sha[sha]["parents"]), None)
    return line


def _mainline_merge(subject: str, names: _FlowNames, hidden: tuple[str, str]) -> tuple[str, Optional[str]]:
    """``(kind, group_id)`` of a merge on the base's first-parent line, read from its title."""
    title = _BRANCH_MERGE_TITLE.match(subject)
    branch = title.group(1) if title else ""
    if names.is_flow(branch):
        return "flow_merge", names.group_id(branch)
    if _INTERNAL_MERGE_TITLE.match(subject) or branch.startswith(hidden):
        return "internal_merge", None
    return "branch_merge", None


def _landed_positions(commits: list[dict], position: dict[str, int]) -> dict[str, int]:
    """``{sha: mainline position}`` of the oldest mainline merge each commit beside the mainline came in with.

    ``commits`` lists children first, so a commit's value is final before it is handed to its parents.
    """
    landed: dict[str, int] = {}
    for commit in commits:
        index = position.get(commit["sha"], landed.get(commit["sha"]))
        if index is None:
            continue
        for parent in commit["parents"]:
            if parent not in position:
                landed[parent] = max(index, landed.get(parent, index))
    return landed


def _open_flow_commits(by_sha: dict[str, dict], in_base, refs: list[dict],
                       names: _FlowNames) -> dict[str, Optional[str]]:
    """``{sha: group_id}`` of the commits only one Flow has: reached from its branch, not in the base and not in
    the branch the Flow was started from. A commit two Flows share maps to None."""
    def reach(tips: list[str], stop) -> set[str]:
        found: set[str] = set()
        pending = list(tips)
        while pending:
            sha = pending.pop()
            if sha in by_sha and sha not in found and sha not in in_base and sha not in stop:
                found.add(sha)
                pending += by_sha[sha]["parents"]
        return found

    work_bases: dict[str, set[str]] = {}
    owners: dict[str, Optional[str]] = {}
    for ref in refs:
        group_id = ref["group_id"]
        if group_id is None or ref["tip"] in in_base:
            continue
        work_base = names.work_base(group_id)
        if work_base not in work_bases:
            work_bases[work_base] = reach([other["tip"] for other in refs if other["name"] == work_base], ())
        for sha in reach([ref["tip"]], work_bases[work_base]):
            owners[sha] = group_id if owners.get(sha, group_id) == group_id else None
    return owners


def _flow_rows(rows: list[dict], groups: dict[str, dict], names: _FlowNames) -> list[dict]:
    """The project's Flows with a stored Git row, in the state that row holds."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.status import update_conflict_sessions
    conflicted = update_conflict_sessions([row for row in rows if row.get("worktree_registered")])
    flows = []
    for row in sorted(rows, key=lambda item: item["group_id"]):
        group_id = row["group_id"]
        group = groups.get(group_id)
        if group is None:
            continue
        state = _flow_state(row, group_id in conflicted)
        if state == "failed" and _gs._is_group_disposed(group_id):
            continue
        number = group_id.rsplit(".", 1)[-1]
        flows.append({
            "group_id": group_id,
            "flow_no": int(number) if number.isdecimal() else None,
            "title": group.get("title") or "",
            "branch": row.get("branch") or "",
            "state": state,
            "archived": group.get("archived_at") is not None,
            "work_base": names.work_base(group_id),
        })
    return flows


def _flow_state(row: dict, update_conflict: bool) -> str:
    status = row.get("status") or "none"
    if status == "conflict" or update_conflict:
        return "conflict"
    if row.get("provision_error") and not row.get("worktree_registered"):
        return "failed"
    return _STATES.get(status, "working")


# ── Comparisons ────────────────────────────────────────────────

def _compare_refs(refs: list[dict], chosen: str, project_base: str, local: dict[str, str], remote: dict[str, str],
                  names: _FlowNames, reach: _Reach) -> None:
    """Fill in ``compared_to``, ``ahead`` and ``behind``. A Flow is measured against its own work base whatever base
    was chosen; the project base and the chosen base against their origin; the rest against the chosen base."""
    for ref in refs:
        name = ref["name"]
        if ref["group_id"] is not None:
            against = names.work_base(ref["group_id"])
            tip = local.get(against)
        elif ref["kind"] != "remote" and name in (chosen, project_base):
            tip = remote.get(name)
            against = f"origin/{name}" if tip else None
        else:
            against, tip = chosen, local[chosen]
        ahead, behind = reach.ahead_behind(ref["tip"], tip)
        ref.update(compared_to=against, ahead=ahead, behind=behind)


def _mark_old_refs(refs: list[dict], default_base: str, project_base: str, local: dict[str, str],
                   remote: dict[str, str], names: _FlowNames, reach: _Reach) -> None:
    """Fill in ``old``: not in the default base, and parted from it before the project base's tip."""
    default_tip, limit = local[default_base], local[project_base]
    if project_base in remote and reach.contains(remote[project_base], limit):
        limit = remote[project_base]
    for ref in refs:
        current = (default_base == project_base or ref["name"] in (default_base, project_base)
                   or (ref["group_id"] is not None and names.work_base(ref["group_id"]) == default_base))
        ref["old"] = (not current and not reach.contains(default_tip, ref["tip"])
                      and reach.forked_before(ref["tip"], default_tip, limit))


def _mark_flows(flows: list[dict], by_sha: dict[str, dict], local: dict[str, str], old: set[str], default_base: str,
                project_base: str, reach: _Reach) -> list[dict]:
    """Fill in ``merged`` and ``old`` of the Flows; ``old`` names the old local branches."""
    lines: dict[str, set[str]] = {}
    for flow in flows:
        work_base, tip = flow["work_base"], local.get(flow["branch"])
        flow["merged"] = flow["state"] == "merged"
        if tip is not None:
            if work_base not in lines:
                lines[work_base] = set(_mainline(by_sha, local.get(work_base)))
            # A tip on the first-parent line is a Flow without a commit of its own, or one that was fast-forwarded.
            flow["merged"] = (work_base in local and reach.contains(local[work_base], tip)
                              and (tip not in lines[work_base] or flow["merged"]))
        flow["old"] = (default_base != project_base and work_base != default_base
                       and (flow["merged"] or tip is None or flow["branch"] in old))
    return flows
