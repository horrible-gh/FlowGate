"""What a rewind takes back and on which branches, read from the attempts, the reflections and the repository.

A rewind that only undoes commits of the Flow branch keeps its way: revert commits, no move. As soon as a join's merge,
a pull of the upstream branch or a commit of another line is in the range, the operation is a branch move
(``branch_moves``): it backs up every branch it touches, takes the joins and pulls out of them and undoes what is left by
revert commits on the branch it was merged into. Reads only, outside every Flow guard.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge import review as git
from flowgate.delivery.gate.merge.branches import rollback
from flowgate.delivery.report.reflection.record import ReflectionError
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.flow.graph.run.execution import lines, workspace
from flowgate.flow.graph.run.result import join
from flowgate.flow.graph.time_machine import branch_move as contract, published, pulls, replay
from flowgate.flow.graph.time_machine.git_revert_state import GitReadError, _lines, _parents


class Refused(Exception):
    """The rewind cannot start; ``reasons`` as an assessment holds them."""

    def __init__(self, code: str, **params):
        super().__init__(code)
        self.reasons = [{"code": code, **params}]


def _card_merge(row: dict, flow_branch: str) -> Optional[dict]:
    merged = row.get("integrated_commit")
    if not merged or merged in (row.get("result_commit"), row.get("input_commit")):
        return None                         # nothing of its own: it only holds its predecessor's merge
    number, branch = lines.recorded(workspace._mode(row))
    return {"kind": contract.CARD_MERGE, "node_key": row["node_key"], "attempt_id": row["attempt_id"],
            "branch": branch or flow_branch, "line_no": number, "commit_sha": merged,
            "result_commit": row.get("result_commit")}


def _join(row: dict) -> tuple[Optional[dict], Optional[join.Target]]:
    found = join.target(row)
    if found.mode == join.DOCUMENT_ONLY:
        return None, None
    merges = join.merges(row, found)
    if not merges:
        return None, found
    return {"kind": contract.JOIN, "node_key": row["node_key"], "attempt_id": row["attempt_id"],
            "branch": found.branch, "line_no": found.line_no, "commit_sha": merges[-1]["commit_sha"],
            "parent_commit": merges[0]["parent_commit"], "merges": merges}, found


def _line_end(row: dict, found: join.Target, number: int) -> Optional[str]:
    """The last commit a line merged before the join left on it: its last card with one. None when none has."""
    _types, before = join._graph(join._run_record(row["group_id"], row["revision_no"]))
    seen, left = set(), [found.sources.get(number)]
    while left:
        key = left.pop(0)
        if not key or key in seen or found.line_of.get(key) != number:
            continue
        seen.add(key)
        done = workspace._prior(row["run_id"], key)
        if done and done.get("integrated_commit"):
            return done["integrated_commit"]
        left.extend(sorted(before.get(key, ())))
    return None


class _Branches:
    """The Flow branch and its lines: where each stands and the first-parent line of each, read once."""

    def __init__(self, repo: Path, flow_branch: str):
        self.repo, self.flow_branch = repo, flow_branch
        tip = git._rev_parse(repo, f"refs/heads/{flow_branch}^{{commit}}")
        if not tip:
            raise Refused("no_worktree")
        self.tips = {flow_branch: tip}
        self.number = {flow_branch: lines.FIRST_LINE}
        for number, branch, sha in lines.line_branches(repo, flow_branch):
            self.tips[branch], self.number[branch] = sha, number
        self.restored: dict[str, str] = {}              # a deleted line branch: where it is made again
        self._own: dict[str, set] = {}

    def start(self, branch: str) -> Optional[str]:
        return self.tips.get(branch) or self.restored.get(branch)

    def holds(self, branch: str, sha: str) -> bool:
        """``sha`` is on the first-parent line of the branch."""
        if branch not in self._own:
            start = self.start(branch)
            self._own[branch] = set(_lines(self.repo, ["rev-list", "--first-parent", start])) if start else set()
        return sha in self._own[branch]

    def restore(self, number: int, sha: Optional[str]) -> None:
        branch = lines.branch_of(self.flow_branch, number)
        if number <= lines.FIRST_LINE or branch in self.tips or branch in self.restored or not sha:
            return
        if git._rev_parse(self.repo, sha + "^{commit}") != sha:
            raise Refused(contract.LINE_TIP_MISSING, line_no=number)
        self.restored[branch], self.number[branch] = sha, number


def _direct(commits: list[dict], attempts: dict[str, str], branches: _Branches) -> list[dict]:
    """The commits made straight on a branch. One no first-parent line holds came in with the merge of its card."""
    found = []
    for commit in commits:
        sha = commit["commit_sha"]
        branch = next((name for name in branches.number if branches.holds(name, sha)), None)
        if branch is None:
            continue
        parents = _parents(branches.repo, sha)
        if len(parents) != 1:
            raise Refused(contract.COMMITS_UNVERIFIED, commit_sha=sha, node_key=commit["node_key"])
        found.append({"kind": contract.DIRECT_COMMIT, "node_key": commit["node_key"],
                      "attempt_id": commit.get("attempt_id") or attempts.get(commit["node_key"]), "branch": branch,
                      "line_no": branches.number[branch], "commit_sha": sha, "parent_commit": parents[0],
                      "result_commit": None})
    return found


def _verify(target: dict, branches: _Branches) -> None:
    shas = [merge["commit_sha"] for merge in target.get("merges") or ()] or [target["commit_sha"]]
    for sha in shas:
        shaped = target["kind"] != contract.CARD_MERGE or target["result_commit"] in _parents(branches.repo, sha)[1:]
        if not shaped or not branches.holds(target["branch"], sha):
            raise Refused(contract.COMMITS_UNVERIFIED, commit_sha=sha, node_key=target["node_key"])


def taken_out(targets: list[dict]) -> set[str]:
    """The merges of the joins and pulls: they go by moving the branch, whatever else is in the range."""
    return {merge["commit_sha"] for t in targets for merge in t.get("merges") or ()} \
        | {t["commit_sha"] for t in targets if t["kind"] == contract.BASE_PULL}


def collect(flow_id: str, impact: dict) -> Optional[dict]:
    """``{targets, drop, moves, upstream, moved}`` of a rewind that moves branches (``upstream``: the commits whose
    history is not laid again; ``moved``: every commit that gets another id or is taken out, never journaled);
    ``{targets}`` only when direct commits of the Flow branch are undone with its cards; None when the range has nothing
    but cards of the Flow branch. Raises ``Refused``."""
    try:
        return _collect(flow_id, impact)
    except (GitReadError, ReflectionError) as exc:
        raise Refused(contract.COMMITS_UNVERIFIED, detail=str(exc)[:200]) from exc
    except replay.Unverified as exc:
        raise Refused(contract.COMMITS_UNVERIFIED, commit_sha=exc.commit_sha) from exc
    except port.GraphSourceError as exc:
        from flowgate.delivery.gate.decisions.publish import cleanup
        raise Refused(contract.WORK_SLOT_RELEASED if cleanup.slot_released(flow_id) else "no_worktree",
                      reason=(exc.details or {}).get("reason")) from exc


def _collect(flow_id: str, impact: dict) -> Optional[dict]:
    rows = [workspace.attempt(a["attempt_id"]) for a in impact["attempts"] if a.get("input_source") != "document_only"]
    flow_branch = lines.flow_branch(flow_id)
    targets, joins, pulled = [], [], []
    for row in rows:
        if join.is_join(row):
            target, found = _join(row)
            if target:
                targets.append(target)
                joins.append((row, found, target))
        elif pulls.is_card(row):
            pulled.append(row)
        else:
            target = _card_merge(row, flow_branch)
            if target:
                targets.append(target)
    direct = impact.get("direct_commits") or []
    if not direct and not pulled and all(
            t["kind"] == contract.CARD_MERGE and t["branch"] == flow_branch for t in targets):
        return None
    repo = git.effective_src_root(workspace._project(rows[0]) if rows else git._project_of_group(flow_id), flow_id)
    if repo is None:
        raise port.GraphSourceError("graph_worktree_unavailable", reason="no_group_worktree")
    branches = _Branches(Path(repo), flow_branch)
    for row, found, target in joins:
        merged = {merge["line_no"] for merge in target["merges"]}
        for merge in target["merges"]:
            branches.restore(merge["line_no"] or lines.FIRST_LINE, merge["line_tip"])
        for number in sorted(set(found.sources) - merged - {found.line_no}):
            branches.restore(number, _line_end(row, found, number))
    targets += [target for target in (pulls.target(branches.repo, row, flow_branch) for row in pulled) if target]
    targets += _direct(direct, {a["node_key"]: a["attempt_id"] for a in impact["attempts"]}, branches)
    if all(t["kind"] not in contract.MOVED_KINDS and t["branch"] == flow_branch for t in targets):
        return {"targets": targets}
    return {"targets": targets, **_moves(flow_id, targets, branches)}


def _moves(flow_id: str, targets: list[dict], branches: _Branches) -> dict:
    for target in targets:
        if branches.start(target["branch"]) is None:
            raise Refused(contract.LINE_TIP_MISSING, line_no=target["line_no"], node_key=target["node_key"])
        _verify(target, branches)
    out, bases, upstream = taken_out(targets), pulls.bases(targets), []
    if any(t["kind"] == contract.BASE_PULL for t in targets):
        upstream = sorted({t["source_commit"] for t in targets if t["kind"] == contract.BASE_PULL}
                          | set(pulls.recorded(branches.repo, flow_id))
                          | published.target_tips(git._project_of_group(flow_id), flow_id, branches.repo,
                                                  branches.flow_branch))
    starts = {branch: branches.start(branch) for branch in [*branches.tips, *branches.restored]}
    commits = replay.span(branches.repo, starts.values(), out, bases, upstream)
    held = replay.tainted(commits, out)
    # a commit of the range that stands on a join or a pull goes out with it, by no commit of its own
    drop = out | {t["commit_sha"] for t in targets if t["commit_sha"] in held}
    commits = replay.span(branches.repo, starts.values(), drop, bases, upstream)
    held = replay.tainted(commits, drop)
    replay.check(commits, drop, held)
    # the branch of a pull is one of the operation even when a later pull keeps it where it stands
    undone_on = {t["branch"] for t in targets if t["commit_sha"] not in drop or t["kind"] == contract.BASE_PULL}
    backup = rollback._backup_ref(flow_id)
    moves = []
    for branch in sorted(starts, key=branches.number.get):
        if starts[branch] not in held and branch not in undone_on and branch not in branches.restored:
            continue
        number, old = branches.number[branch], branches.tips.get(branch)
        suffix = "" if number <= lines.FIRST_LINE else f"_{number:02d}"
        moves.append({"branch": branch, "line_no": number, "old_tip": old, "start_tip": starts[branch],
                      "new_tip": None, "backup_ref": backup + suffix if old else None})
    return {"drop": [sha for sha in commits.order if sha in drop], "moves": moves, "upstream": upstream,
            "moved": sorted(held)}


def reverted(targets: list[dict], drop=()) -> list[dict]:
    """The targets undone by a commit, as ``git_revert`` takes them."""
    out = []
    for t in targets:
        if t["kind"] not in contract.REVERTED_KINDS or t["commit_sha"] in drop:
            continue
        item = {key: t[key] for key in ("attempt_id", "node_key", "commit_sha", "result_commit", "branch", "line_no")}
        if t["kind"] == contract.DIRECT_COMMIT:
            item.update(kind=contract.DIRECT_COMMIT, parent_commit=t["parent_commit"])
        out.append(item)
    return out
