import pytest

import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import review  # noqa: F401
from flowgate.delivery.gate.repository import git_integration
from flowgate.infra.db import connection
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.locks import mutex
from testkit.seed import infra_git as seed_git


@pytest.fixture
def conflicted(provisioned):
    """The base checkout with ``main`` and ``topic`` both rewriting ``shared.txt``; no merge started yet."""
    seed_git.diverge(provisioned.base_root)
    return provisioned


def merge_head_exists(slot) -> bool:
    return (slot.base_root / ".git" / "MERGE_HEAD").exists()


def refuse_base(project_id) -> GitServiceError:
    with pytest.raises(GitServiceError) as refused:
        mutex.guard_base_free(project_id)
    return refused.value


def test_base_without_a_merge_is_free(provisioned):
    pid = provisioned.project_id
    assert mutex.base_merge_in_progress(pid) is None
    assert mutex.open_merge_session_of_project(pid) is None
    mutex.guard_base_free(pid)


def test_merge_stopped_on_a_conflict_is_seen_from_the_files_even_without_a_session(conflicted):
    seed_git.stop_on_conflict(conflicted.base_root)
    pid = conflicted.project_id
    assert mutex.base_merge_in_progress(pid) == {"merge_id": None, "group_id": None}
    mutex.guard_base_free(pid)


def test_open_session_owns_the_stopped_merge_and_blocks_the_base(conflicted):
    seed_git.stop_on_conflict(conflicted.base_root)
    merge_id = seed_git.open_session(conflicted)
    pid = conflicted.project_id
    assert mutex.base_merge_in_progress(pid) == {"merge_id": merge_id, "group_id": conflicted.group_id}
    refused = refuse_base(pid)
    assert (refused.status, refused.code) == (409, "merge_conflict_open")
    assert refused.details["blocking_group_id"] == conflicted.group_id
    assert refused.details["merge_id"] == merge_id


def test_abort_and_closing_the_session_free_the_base_again(conflicted):
    seed_git.stop_on_conflict(conflicted.base_root)
    merge_id = seed_git.open_session(conflicted)
    conflicted.base("merge", "--abort")
    git_integration.close_session(merge_id, "aborted")
    pid = conflicted.project_id
    assert not merge_head_exists(conflicted)
    assert (conflicted.base_root / "shared.txt").read_text(encoding="utf-8") == "main\n"
    assert mutex.base_merge_in_progress(pid) is None
    assert mutex.open_merge_session_of_project(pid) is None
    mutex.guard_base_free(pid)


def test_merge_gone_from_disk_leaves_the_session_blocking_until_it_is_closed(conflicted):
    seed_git.stop_on_conflict(conflicted.base_root)
    merge_id = seed_git.open_session(conflicted)
    conflicted.base("merge", "--abort")
    pid = conflicted.project_id
    assert mutex.base_merge_in_progress(pid) is None
    assert refuse_base(pid).code == "merge_conflict_open"
    git_integration.close_session(merge_id, "aborted")
    mutex.guard_base_free(pid)


def test_merge_retried_after_an_abort_belongs_to_the_new_session(conflicted):
    seed_git.stop_on_conflict(conflicted.base_root)
    first = seed_git.open_session(conflicted)
    conflicted.base("merge", "--abort")
    git_integration.close_session(first, "aborted")
    seed_git.stop_on_conflict(conflicted.base_root)
    second = seed_git.open_session(conflicted)
    assert second > first
    assert mutex.base_merge_in_progress(conflicted.project_id) == {
        "merge_id": second, "group_id": conflicted.group_id}


def test_merge_resolved_and_committed_leaves_no_merge_in_progress(conflicted):
    seed_git.stop_on_conflict(conflicted.base_root)
    merge_id = seed_git.open_session(conflicted)
    (conflicted.base_root / "shared.txt").write_text("resolved\n", encoding="utf-8")
    conflicted.base("add", "shared.txt")
    conflicted.base("commit", "-q", "--no-edit")
    git_integration.close_session(merge_id, "done")
    assert not merge_head_exists(conflicted)
    assert len(conflicted.base("rev-list", "--parents", "-n", "1", "HEAD").split()) == 3
    assert mutex.base_merge_in_progress(conflicted.project_id) is None
    mutex.guard_base_free(conflicted.project_id)


def test_second_open_session_of_one_group_is_refused_and_the_first_keeps_the_base(provisioned):
    first = seed_git.open_session(provisioned)
    with pytest.raises(Exception) as refused:
        seed_git.open_session(provisioned)
    assert connection.is_unique_violation(refused.value)
    assert mutex.open_merge_session_of_project(provisioned.project_id)["merge_id"] == first


def test_group_update_session_does_not_hold_the_base_checkout(provisioned):
    seed_git.open_session(provisioned, kind="group_update")
    assert mutex.open_merge_session_of_project(provisioned.project_id) is None
    mutex.guard_base_free(provisioned.project_id)
