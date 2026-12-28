"""Whether what a rewind would take out of a branch was merged into the target branch or pushed already.

A join or a pull is taken back by moving the branch to before it. Once its merge is in the target branch (here or at the
remote) or in the pushed Flow branch, the old commits would come back with the next pull, so such a rewind is refused.
The remote is known by the repository's own ``origin/...`` refs: nothing here uses the network.
"""
from __future__ import annotations

import logging
from typing import Collection

from flowgate.delivery.gate.merge import review as git
from flowgate.delivery.gate.merge.finalize import target_plan
from flowgate.delivery.report.reflection import store as reflections
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.graph_model import BASE_PULL_PALETTE_ID
from flowgate.flow.graph.model.line_model import MERGING_TYPES
from flowgate.flow.graph.run.execution import workspace
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.flow.graph.time_machine import pulls
from flowgate.flow.graph.time_machine.git_revert_state import _lines

log = logging.getLogger(__name__)

TERMINAL = ("merged", "pushed")


def terminal(flow_id: str) -> bool:
    """The Flow itself is merged or pushed."""
    return (git.db_git.get_state(flow_id) or {}).get("status") in TERMINAL


def _tips(repo, refs: list[str]) -> set[str]:
    return {line.split()[0] for line in _lines(repo, ["for-each-ref", "--format=%(objectname) %(refname)", *refs])
            if line.split()[1] in refs}


def target_tips(project_id: str, flow_id: str, repo, flow_branch: str) -> set[str]:
    """Where the target branch, which is the one pulled in, stands here and at the remote."""
    base = target_plan.default_target_of_group(project_id, flow_id, git.db_git.get_config(project_id) or {}) or ""
    base = base.removeprefix("refs/heads/").removeprefix("origin/")
    return _tips(repo, [f"refs/heads/{base}", f"refs/remotes/origin/{base}"]) if base and base != flow_branch else set()


def published(project_id: str, flow_id: str, repo, flow_branch: str, shas: Collection[str],
              forwarded: Collection[str] = ()) -> set[str]:
    """The commits of ``shas`` the target branch (local or remote) or the pushed Flow branch holds. ``forwarded``: the
    commits a pull only moved the branch forward to. The target branch holds those from the start, so there the first
    commit the Flow made after such a pull tells it."""
    if not shas and not forwarded:
        return set()
    pushed = _tips(repo, [f"refs/remotes/origin/{flow_branch}"])
    tips = pushed | target_tips(project_id, flow_id, repo, flow_branch)

    def held(wanted: Collection[str], by: set[str]) -> set[str]:
        found = set()
        for tip in sorted(by) if wanted else ():
            found |= set(wanted) - set(_lines(repo, ["rev-list", *sorted(wanted), "^" + tip]))
        return found

    out = held(shas, tips) | held(forwarded, pushed)
    upstream = {*pulls.recorded(repo, flow_id), *forwarded} if forwarded else set()
    for sha in set(forwarded) - out:
        own = pulls.first_own(repo, flow_branch, sha, upstream)
        if own and held([own], tips):
            out.add(sha)
    return out


def _first_merges(flow_id: str, run_id: str, joins: Collection[str]) -> dict[str, str]:
    """``{join card: the first merge its current attempt left}``, as recorded."""
    attempts, found = run_store.current_attempts(run_id), {}
    for key in joins:
        rows = [row for row in reflections.card_rows(flow_id, key)
                if row["attempt_id"] == attempts.get(key) and not row["replaced_by_sha"] and not row["removed_at"]
                and row["commit_kind"] in ("merge", "conflict_resolution")]
        if rows:
            found[key] = rows[-1]["commit_sha"]         # newest first
    return found


def nodes(run_id: str, flow_id: str) -> frozenset:
    """The cards of the run a rewind from which would be refused as published already (the run read's
    ``already_published``). Never raises."""
    try:
        run = run_store.run_by_id(run_id)
        rows = {row["node_key"]: row for row in run_store.node_runs(run_id)} if run else {}
        if not rows or not git.db_git.get_state(flow_id):
            return frozenset()
        stored = definition_store.revision(flow_id, int(run["revision_no"])) or {}
        subflows = {key: frame.start for key, frame in subflow.frames(stored.get("nodes") or []).items()}
        if terminal(flow_id):
            return frozenset([*rows, *subflows])
        drawn = subflow.expand(stored) if stored else {}
        joins = [n["node_key"] for n in drawn.get("nodes") or [] if n.get("node_type") in MERGING_TYPES
                 and (rows.get(n["node_key"]) or {}).get("status") == "done"]
        merges = _first_merges(flow_id, run_id, joins) if joins and reflections.available() else {}
        forwarded = {}
        attempts = run_store.current_attempts(run_id)
        for node in drawn.get("nodes") or []:
            key = node["node_key"]
            if node.get("palette_item_id") != BASE_PULL_PALETTE_ID or key not in attempts \
                    or (rows.get(key) or {}).get("status") != "done":
                continue
            pull = workspace.attempt(attempts[key]) or {}
            if pull.get("integrated_commit") and pull["integrated_commit"] != pull.get("input_commit"):
                (forwarded if pulls.forwarded(pull) else merges)[key] = pull["integrated_commit"]
        if not merges and not forwarded:
            return frozenset()
        project_id = git._project_of_group(flow_id)
        repo, branch = git.effective_src_root(project_id, flow_id), git.db_git.get_state(flow_id).get("branch")
        if repo is None or not branch:
            return frozenset()
        out = published(project_id, flow_id, repo, branch, set(merges.values()), set(forwarded.values()))
        found = {key for key, sha in {**merges, **forwarded}.items() if sha in out}
        before: dict[str, set] = {}
        for edge in drawn.get("edges") or []:
            before.setdefault(edge["target"], set()).add(edge["source"])
        left = list(found)
        while left:
            for key in before.get(left.pop(), set()) - found:
                found.add(key)
                left.append(key)
        return frozenset(found | {key for key, start in subflows.items() if start in found})
    except Exception:  # noqa: BLE001 -- the run read goes on
        log.warning("published cards of run %s could not be read", run_id, exc_info=True)
        return frozenset()
