"""Seed generators for the work base ownership tests of flow/workflow: a ledger branch a Flow owns and a project base
branch changed in the stored Git config.

    from testkit.seed import flow_workflow_ownership as ownership
    ownership.own_branch(flow, "slot-owned")              # the ledger says ``flow`` works on that branch
    ownership.set_project_base_branch(project, "fg/x")    # the stored project base, nothing else changed
"""
from __future__ import annotations


def own_branch(flow: dict, branch: str) -> None:
    """Record ``branch`` as the worktree branch of ``flow`` in the Git ledger, as a started Flow has it."""
    from flowgate.delivery.gate.repository import git_integration

    git_integration.register_worktree(flow["group_id"], flow["project_id"], branch)


def set_project_base_branch(project: dict, branch: str) -> None:
    """Store ``branch`` as the project's base branch, keeping every other field of its Git config."""
    from flowgate.delivery.gate.repository import git_integration

    config = git_integration.get_config(project["project_id"])
    assert config is not None, "connect Git first"
    git_integration.upsert_config(project["project_id"], {**config, "base_branch": branch})


def disable_git(project: dict) -> None:
    """Turn the project's Git integration off, keeping its stored config."""
    from flowgate.delivery.gate.repository import git_integration

    config = git_integration.get_config(project["project_id"])
    git_integration.upsert_config(project["project_id"], {**config, "enabled": False})
