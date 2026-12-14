"""Data builders for the account/identity tests that have no public route to build their state."""
from __future__ import annotations


def workflow_head(document: dict, head_type: str, *, result_doc_id: str | None = None) -> None:
    """A workflow sequence on ``document`` whose only step has type ``head_type``.

    The step is done when ``result_doc_id`` is given: that document is its result.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as sequences

    sequences.insert_sequence(document["doc_id"])
    sequence = sequences.get_sequence_by_doc_id(document["doc_id"])
    sequences.insert_sequence_item(sequence["id"], 1, head_type, "Head step", "result", 0)
    if result_doc_id:
        item = sequences.get_sequence_items(sequence["id"])[0]
        sequences.set_item_result_doc_id(item["id"], result_doc_id)


def remove_workspace_member(workspace_id: str, user_id: str) -> None:
    """Take ``user_id`` out of the workspace without the guards of the member route (an owner cannot be removed there)."""
    from flowgate.account.identity.repository import workspaces as workspace_rows

    workspace_rows.remove_member(workspace_id, user_id)


def pending_merge_review(project: dict, flow: dict, remote) -> int:
    """An open merge review session of ``flow`` that waits for a human, pinned to a managed target workspace.

    Provision a real base, source worktree and target branch so the review routes and run use valid Git paths.
    """
    from flowgate.delivery.gate.repository import git_integration as db_git

    from flowgate.delivery.gate.merge.branches import catalog
    from testkit.seed import delivery_gate

    delivery_gate.connect_git(project, remote)
    delivery_gate.open_worktree(flow)
    catalog.create_branch(project["project_id"], "review/target", "main")
    context = {
        "review_state": "resolved_pending_review",
        "review_fingerprint": "fingerprint-0001",
        "instruction_generation": 0,
        "merge_target": {"branch": "review/target", "base_branch": "main", "target_kind": "branch", "managed_workspace": True},
    }
    return db_git.create_session(flow["group_id"], [], kind=db_git.SESSION_KIND_MERGE, context=context)
