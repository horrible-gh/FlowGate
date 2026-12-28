"""A pull of the upstream branch as its card records it and as the repository holds it. Reads only.

The commit of a pull's attempt is the merge it made; the branch stood at that merge's first parent. A pull that only
moved the branch forward made no commit: its attempt names the upstream's own commit (``integration_reason``:
``branch_move.FAST_FORWARD_REASON``) and the branch stood at its ``input_commit``. Commits of the upstream are never
made again, whatever is taken out under them, so a move has to know which ones they are (``recorded``).
"""
from __future__ import annotations

from typing import Collection, Iterable, Optional

from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.model.graph_model import BASE_PULL_PALETTE_ID
from flowgate.flow.graph.run.execution import lines
from flowgate.flow.graph.store import definition_store
from flowgate.flow.graph.time_machine import branch_move as contract, replay
from flowgate.flow.graph.time_machine.git_revert_state import _lines, _parents


def is_card(row: dict) -> bool:
    """The attempt ``row`` (``workspace.attempt``) is of a card that holds a pull."""
    stored = definition_store.revision(row["group_id"], int(row["revision_no"])) or {}
    return any(node["node_key"] == row["node_key"] and node.get("palette_item_id") == BASE_PULL_PALETTE_ID
               for node in stored.get("nodes") or ())


def forwarded(row: dict) -> bool:
    return row.get("integration_reason") == contract.FAST_FORWARD_REASON


def target(repo, row: dict, flow_branch: str) -> Optional[dict]:
    """What a rewind takes back of a pull's attempt; None when it brought nothing in. Raises ``replay.Unverified`` when
    the commit is not the pull the attempt tells of."""
    commit, before, forward = row.get("integrated_commit"), row.get("input_commit"), forwarded(row)
    if not commit or commit == before:
        return None
    parents = _parents(repo, commit)
    if not before or not (git._is_ancestor(repo, before, commit) is True if forward
                          else len(parents) == 2 and parents[0] == before):
        raise replay.Unverified(commit)
    return {"kind": contract.BASE_PULL, "node_key": row["node_key"], "attempt_id": row["attempt_id"],
            "branch": flow_branch, "line_no": lines.FIRST_LINE, "commit_sha": commit, "parent_commit": before,
            "result_commit": None, "source_commit": commit if forward else parents[1], "fast_forward": forward}


def bases(targets: Iterable[dict]) -> dict[str, str]:
    """``{commit: where the branch stood before}`` of the pulls that made no merge commit: not the commit's parent."""
    return {t["commit_sha"]: t["parent_commit"] for t in targets if t.get("fast_forward")}


def recorded(repo, flow_id: str) -> list[str]:
    """The upstream commits the Flow is recorded to have started from or pulled in, those the repository still has."""
    shas = {row.get("source_sha") for row in git.db_git.list_work_base_log(flow_id)}
    shas.add((git.db_git.get_state(flow_id) or {}).get("work_base_sha"))
    return sorted(sha for sha in shas if sha and git._rev_parse(repo, sha + "^{commit}") == sha)


def first_own(repo, flow_branch: str, commit: str, upstream: Collection[str]) -> Optional[str]:
    """The first commit the Flow made after a pull that only moved its branch forward to ``commit``."""
    made = _lines(repo, ["rev-list", "--first-parent", "--reverse", f"refs/heads/{flow_branch}",
                         *("^" + sha for sha in sorted({commit, *upstream}))])
    return made[0] if made else None
