"""A Flow without a ledger branch keeps its pre-``fg/`` branch (local or on origin) instead of forking an ``fg/``
branch beside it, and a module id the per-segment rule would empty (``-``) still names a Flow branch."""
import pytest

import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import review  # noqa: F401
from flowgate.infra.git.worktree import service
from flowgate.infra.storage.paths import src_root
from testkit import seed
from testkit.seed import infra_git as seed_git

MODULE = seed_git.MODULE


def old_branch(slot) -> str:
    """The name the Flow's branch had before ``fg/``: ``<project>_<module>_<number>``."""
    return service.legacy_worktree_branch_name(slot.project_id, MODULE, slot.group_id)


def ensure(slot) -> str:
    return service.ensure_worktree(slot.project_id, MODULE, slot.group_id)


def clone_base_through_a_sibling(slot) -> None:
    """Another Flow of the project asks for its slot first, so the base checkout exists already."""
    sibling = seed.flows.create_flow(slot.project, module=MODULE)
    assert service.ensure_worktree(slot.project_id, MODULE, sibling["group_id"]) == "ok", \
        service.take_worktree_failure_reason()


def push_branch(slot, name: str) -> None:
    slot.remote.git("push", "-q", "origin", f"main:refs/heads/{name}")


def assert_slot_on(slot, branch: str) -> None:
    path = src_root(slot.project["project_name"], branch)
    assert seed_git.try_git(["symbolic-ref", "--short", "HEAD"], path).stdout.strip() == branch
    assert (path / "README.md").read_text(encoding="utf-8") == "hello\n"
    assert slot.ledger()["branch"] == branch and slot.ledger()["worktree_registered"]


@pytest.mark.parametrize("module, group_id, flow_branch, line_two", [
    ("-", "p147.-.0001", "fg/flow/-/0001", "fg/line/-/0001/02"),
    ("a-b", "p147.a-b.0001", "fg/flow/a-b/0001", "fg/line/a-b/0001/02"),
])
def test_module_id_names_its_flow_branch_and_line_branches(module, group_id, flow_branch, line_two):
    assert service.worktree_branch_name("p147", module, group_id) == flow_branch
    assert service.line_branch_name(flow_branch, 2) == line_two


def test_old_branch_only_on_origin_is_kept_at_the_first_request(integrated):
    slot = integrated
    push_branch(slot, old_branch(slot))

    assert ensure(slot) == "ok", service.take_worktree_failure_reason()

    assert_slot_on(slot, old_branch(slot))
    assert slot.branch not in slot.branches()


@pytest.mark.parametrize("where", ["local", "origin"])
def test_old_branch_in_an_existing_base_checkout_is_kept(integrated, where):
    slot = integrated
    clone_base_through_a_sibling(slot)
    if where == "local":
        slot.base("branch", old_branch(slot), "main")
    else:
        push_branch(slot, old_branch(slot))
        slot.base("fetch", "-q", "origin")

    assert ensure(slot) == "ok", service.take_worktree_failure_reason()

    assert_slot_on(slot, old_branch(slot))
    assert slot.branch not in slot.branches()


def test_fg_branch_next_to_the_old_one_wins(integrated):
    slot = integrated
    clone_base_through_a_sibling(slot)
    slot.base("branch", old_branch(slot), "main")
    slot.base("branch", slot.branch, "main")

    assert ensure(slot) == "ok", service.take_worktree_failure_reason()

    assert_slot_on(slot, slot.branch)


def test_new_flow_gets_an_fg_branch(integrated):
    slot = integrated

    assert ensure(slot) == "ok", service.take_worktree_failure_reason()

    assert slot.branch == f"fg/flow/{MODULE}/{slot.group_id.rsplit('.', 1)[1]}"
    assert_slot_on(slot, slot.branch)
    assert old_branch(slot) not in slot.branches()


def test_flow_with_a_ledger_branch_keeps_it_when_an_old_branch_appears(provisioned):
    slot = provisioned
    push_branch(slot, old_branch(slot))
    slot.base("fetch", "-q", "origin")

    assert ensure(slot) == "ok", service.take_worktree_failure_reason()

    assert_slot_on(slot, slot.branch)


def old_branch_appears_on_origin_unfetched(slot) -> None:
    """The base checkout exists and the old branch is pushed to origin after its last fetch: the request's own
    ref check does not see it, only the provision job's fetch brings it."""
    clone_base_through_a_sibling(slot)
    push_branch(slot, old_branch(slot))


def test_old_branch_fetched_by_the_job_is_not_forked_beside(integrated):
    slot = integrated
    old_branch_appears_on_origin_unfetched(slot)

    assert ensure(slot) == "failed"

    assert service.take_worktree_failure_reason() == "legacy_branch_present"
    assert slot.branch not in slot.branches()


@pytest.mark.xfail(strict=True, reason="server bug: the refused provision records the fg/ name in the ledger, so the "
                                       "next request forks fg/ beside the fetched old branch")
def test_request_after_the_job_refused_takes_the_fetched_old_branch(integrated):
    slot = integrated
    old_branch_appears_on_origin_unfetched(slot)
    assert ensure(slot) == "failed"

    assert ensure(slot) == "ok", service.take_worktree_failure_reason()

    assert slot.branch not in slot.branches()
    assert_slot_on(slot, old_branch(slot))
