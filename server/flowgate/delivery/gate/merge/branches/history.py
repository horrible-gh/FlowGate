"""Commit history of a project for the commit graph: its refs, its Flows and one page of commits.

A pure read: the refs, one ``git log`` over their tips and the stored Flow rows. It takes no lock, writes nothing and
never reaches the network. ``project_git_status`` is not used here because it repairs Flow states while it reads.
"""
from __future__ import annotations

import hashlib
import re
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
    """Which Flow a branch name stands for: the stored branches first, then the ``fg/flow/`` name itself."""

    def __init__(self, project_id: str, rows: list[dict], groups: dict[str, dict]):
        self._project_id = project_id
        self._groups = groups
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


def read_history(project_id: str, limit: int = DEFAULT_LIMIT, cursor: Optional[str] = None) -> dict:
    """One page of the history, children before their parents. ``cursor`` is an earlier page's ``next_cursor``."""
    from flowgate.delivery.gate.merge import review as _gs
    _, base_root, base_branch = _branch_context(project_id)
    rows = _gs.db_git.list_states_of_project_any(project_id)
    groups = {group["group_id"]: group for group in _gs.db_groups.get_groups_by_projects([project_id])}
    page = _history_page(base_root, base_branch, _FlowNames(project_id, rows, groups), groups, limit, cursor)
    ahead, behind = _gs._base_ahead_behind(base_root, base_branch)
    return {
        "ok": True,
        "base": {**page["base"], "ahead": ahead, "behind": behind},
        "refs": page["refs"],
        "flows": _flow_rows(rows, groups, base_branch),
        "commits": page["commits"],
        "next_cursor": page["next_cursor"],
    }


def _history_page(base_root: Path, base_branch: str, names: _FlowNames, groups: dict[str, dict], limit: int,
                  cursor: Optional[str]) -> dict:
    start, seen_digest = _decode_cursor(cursor) if cursor else (0, None)
    local, remote = _read_tips(base_root)
    if base_branch not in local:
        raise GitServiceError(409, "invalid_state", f"base branch '{base_branch}' has no local commit")
    refs = _list_refs(base_branch, local, remote, names)
    digest = _tips_digest(refs)
    if seen_digest is not None and seen_digest != digest:
        raise GitServiceError(409, "history_moved", "a branch moved since the previous page was read")

    commits = _read_commits(base_root, refs)
    if start and start >= len(commits):
        raise _invalid_cursor()
    # Everything is derived from the first commit on, so a later page carries the same values as a full read.
    _classify(commits, base_branch, refs, names, groups)
    end = start + limit
    return {
        "base": {"branch": base_branch, "tip": local[base_branch], "remote_tip": remote.get(base_branch)},
        "refs": refs,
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
    """``({local branch: tip}, {origin branch without "origin/": tip})``."""
    local: dict[str, str] = {}
    remote: dict[str, str] = {}
    for line in _git_read(base_root, ["for-each-ref", _REF_FORMAT, "refs/heads", "refs/remotes/origin"]).split("\n"):
        tip, _, ref = line.rstrip("\0").partition("\0")
        if ref.startswith("refs/heads/"):
            local[ref[len("refs/heads/"):]] = tip
        elif ref.startswith("refs/remotes/origin/") and ref != "refs/remotes/origin/HEAD":
            remote[ref[len("refs/remotes/origin/"):]] = tip
    return local, remote


def _run_prefixes() -> tuple[str, str]:
    """Name prefixes of the branches card runs work on; they are no part of the graph."""
    from flowgate.delivery.gate.merge.finalize.target import GRAPH_ATTEMPT_BRANCH_PREFIX
    return GRAPH_ATTEMPT_BRANCH_PREFIX, FG_LINE_PREFIX


def _list_refs(base_branch: str, local: dict[str, str], remote: dict[str, str], names: _FlowNames) -> list[dict]:
    hidden = _run_prefixes()
    refs = [{"name": base_branch, "kind": "base", "tip": local[base_branch], "group_id": None}]
    shown = [name for name in sorted(local) if name != base_branch and not name.startswith(hidden)]
    for kind in ("local", "flow"):
        refs += [{"name": name, "kind": kind, "tip": local[name], "group_id": names.group_id(name)}
                 for name in shown if names.is_flow(name) == (kind == "flow")]
    refs += [{"name": name, "kind": "remote", "tip": remote[name], "group_id": names.group_id(name)}
             for name in sorted(remote) if not name.startswith(hidden)]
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

def _classify(commits: list[dict], base_branch: str, refs: list[dict], names: _FlowNames,
              groups: dict[str, dict]) -> None:
    """Fill in ``kind``, ``landed_by`` and ``group_id`` of every commit."""
    by_sha = {commit["sha"]: commit for commit in commits}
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
    for sha, group_id in _open_flow_commits(by_sha, in_base, base_branch, refs, groups).items():
        by_sha[sha]["group_id"] = group_id


def _mainline(by_sha: dict[str, dict], tip: str) -> list[str]:
    """The base's first-parent line, newest first."""
    line = []
    sha: Optional[str] = tip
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


def _open_flow_commits(by_sha: dict[str, dict], in_base, base_branch: str, refs: list[dict],
                       groups: dict[str, dict]) -> dict[str, Optional[str]]:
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
        work_base = groups[group_id].get("work_base_ref") or base_branch
        if work_base not in work_bases:
            work_bases[work_base] = reach([other["tip"] for other in refs if other["name"] == work_base], ())
        for sha in reach([ref["tip"]], work_bases[work_base]):
            owners[sha] = group_id if owners.get(sha, group_id) == group_id else None
    return owners


def _flow_rows(rows: list[dict], groups: dict[str, dict], base_branch: str) -> list[dict]:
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
            "work_base": group.get("work_base_ref") or base_branch,
        })
    return flows


def _flow_state(row: dict, update_conflict: bool) -> str:
    status = row.get("status") or "none"
    if status == "conflict" or update_conflict:
        return "conflict"
    if row.get("provision_error") and not row.get("worktree_registered"):
        return "failed"
    return _STATES.get(status, "working")
