"""The upstream branch pulled again for the card of a pull that was taken back: what the branch holds of it. Reads only,
but for ``clean_up``. The pull itself is ``finalize.update_from_base``, as with the button."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge import review as git
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.reflection import service as reflections, store as reflection_store
from flowgate.flow.graph.run.execution import workspace
from flowgate.flow.graph.run.source_card import split
from flowgate.flow.graph.time_machine.git_revert_state import _head, _lines

_PULLS = ("merge", "conflict_resolution")


@dataclass(frozen=True)
class Pull:
    before: str                     # where the branch stood
    commit: str                     # the merge it made, or the upstream commit it moved the branch forward to
    resolved: bool = False          # its conflict was resolved
    earlier: bool = False           # an earlier run of the card brought it in
    reason: Optional[str] = None


def made(row: dict, root: Path) -> Optional[Pull]:
    """The pull this attempt made on the commit it started from (``input_commit``), None when it made none (yet)."""
    before = row.get("input_commit")
    if not before or not split.is_ancestor(root, before, "HEAD"):
        return None
    after = _lines(root, ["rev-list", "--first-parent", "--reverse", "--parents", f"{before}..HEAD"])
    sha, *parents = after[0].split() if after else ("",)
    if len(parents) != 2 or parents[0] != before:
        return None
    logged = next((entry for entry in db_git.list_work_base_log(row["group_id"]) if entry["result_head"] == sha), None)
    if logged is None and not _upstream_has(row, root, parents[1]):
        return None
    if any(r["commit_sha"] == sha and r["node_key"] and r["node_key"] != row["node_key"]
           for r in reflection_store.group_rows(row["group_id"])):
        return None                                                 # another card holds it
    return Pull(before, sha, resolved=bool((logged or {}).get("merge_id")))


def _upstream_has(row: dict, root: Path, sha: str) -> bool:
    from flowgate.flow.graph.run.source_card import job
    name = job.upstream_name(workspace._project(row), row["group_id"])
    return any(split.is_ancestor(root, sha, ref) for ref in split.upstream_refs(root, name))


def held(row: dict) -> Optional[Pull]:
    """The card's pull that an earlier run of the card brought in and that is in the source still."""
    for commit in reflections.card_commits(row["group_id"], row["node_key"]):
        if commit["commit_kind"] not in _PULLS or commit["in_source"] is not True or commit["undoes"]:
            continue
        earlier = workspace.attempt(commit["attempt_id"]) if commit["attempt_id"] else None
        if earlier and earlier.get("input_commit") and earlier.get("integrated_commit") == commit["commit_sha"]:
            return Pull(earlier["input_commit"], commit["commit_sha"], earlier=True,
                        reason=earlier.get("integration_reason"))
    return None


def clean_up(row: dict, root: Path) -> bool:
    """A merge the server stopped in the middle of is undone (the Group's Git lock is held). False: it is still there."""
    if git._rev_parse(root, "MERGE_HEAD") is None or _head(root) != row.get("input_commit"):
        return True
    return git._abort_merge(root).returncode == 0 and git._rev_parse(root, "MERGE_HEAD") is None
