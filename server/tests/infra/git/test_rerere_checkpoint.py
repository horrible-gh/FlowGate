import pytest

import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import review  # noqa: F401
from flowgate.delivery.gate.repository import git_integration
from flowgate.infra.git import rerere_checkpoint
from flowgate.infra.git.credentials import GitServiceError
from testkit import git
from testkit.seed import infra_git as seed_git


@pytest.fixture
def conflicted(provisioned):
    """The base checkout with ``main`` and ``topic`` both rewriting ``shared.txt``; no merge started yet."""
    seed_git.diverge(provisioned.base_root)
    return provisioned


def open_conflict(slot) -> int:
    """Start the merge, stop on the conflict and open the session the way the resolver does."""
    seed_git.stop_on_conflict(slot.base_root)
    merge_id = seed_git.open_session(slot)
    seed_git.record_baseline(merge_id, slot.base_root)
    git_integration.set_status(slot.group_id, "conflict", merge_id=merge_id)
    return merge_id


def context_of(merge_id: int) -> dict:
    return git_integration.session_context(git_integration.get_session(merge_id))


def resolve(slot, merge_id: int, text: str = "main\n") -> None:
    """Resolve ``shared.txt`` by hand, submit it and let rerere record the answer."""
    (slot.base_root / "shared.txt").write_text(text, encoding="utf-8")
    slot.base("add", "shared.txt")
    git_integration.mark_file_resolved(merge_id, "shared.txt")
    rerere_checkpoint.record_resolution(merge_id, slot.base_root, "shared.txt")


def hold_resolution(slot) -> dict:
    """Conflict, session, resolution, then the hold that saves it and aborts the merge."""
    merge_id = open_conflict(slot)
    rerere_checkpoint.start_session(slot.group_id, merge_id, slot.base_root)
    resolve(slot, merge_id)
    return rerere_checkpoint.hold(slot.group_id, merge_id)["result"]


def merge_head_exists(slot) -> bool:
    return (slot.base_root / ".git" / "MERGE_HEAD").exists()


def active_checkpoint(slot) -> dict | None:
    return git_integration.active_resolution_checkpoint(slot.project_id, slot.group_id)


def test_session_without_a_held_checkpoint_registers_the_conflict_and_keeps_it(conflicted):
    merge_id = open_conflict(conflicted)
    assert rerere_checkpoint.start_session(conflicted.group_id, merge_id, conflicted.base_root) is None
    context = context_of(merge_id)
    assert list(context["rerere_ids"]) == ["shared.txt"]
    assert len(context["rerere_stages"]["shared.txt"]) == 3
    assert "<<<<<<<" in (conflicted.base_root / "shared.txt").read_text(encoding="utf-8")
    assert conflicted.base("ls-files", "-u", "--", "shared.txt") != ""


def test_submitted_resolution_is_recorded_in_the_rerere_cache(conflicted):
    merge_id = open_conflict(conflicted)
    rerere_checkpoint.start_session(conflicted.group_id, merge_id, conflicted.base_root)
    resolve(conflicted, merge_id)
    entry = context_of(merge_id)["rerere_ids"]["shared.txt"].partition(".")[0]
    cache = conflicted.base_root / ".git" / "rr-cache" / entry
    assert [p.read_text(encoding="utf-8") for p in cache.glob("postimage*")] == ["main\n"]


def test_resolution_of_a_path_without_a_rerere_id_records_nothing(conflicted):
    merge_id = open_conflict(conflicted)
    rerere_checkpoint.record_resolution(merge_id, conflicted.base_root, "shared.txt")
    assert not (conflicted.base_root / ".git" / "rr-cache").exists()


def test_hold_saves_the_checkpoint_aborts_the_merge_and_returns_the_group_to_waiting(conflicted):
    merge_id = open_conflict(conflicted)
    rerere_checkpoint.start_session(conflicted.group_id, merge_id, conflicted.base_root)
    resolve(conflicted, merge_id)
    held = rerere_checkpoint.hold(conflicted.group_id, merge_id)["result"]
    assert (held["status"], held["preserved_paths"], held["unsupported_paths"]) == ("held", ["shared.txt"], [])
    assert not merge_head_exists(conflicted)
    assert (conflicted.base_root / "shared.txt").read_text(encoding="utf-8") == "main\n"
    assert git_integration.get_session(merge_id)["status"] == "aborted"
    assert git_integration.get_state(conflicted.group_id)["status"] == "waiting"
    checkpoint = active_checkpoint(conflicted)
    assert (checkpoint["checkpoint_id"], checkpoint["resolved_paths"]) == (held["checkpoint_id"], ["shared.txt"])


def test_same_conflict_met_again_gets_the_held_resolution_back(conflicted):
    hold_resolution(conflicted)
    merge_id = open_conflict(conflicted)
    result = rerere_checkpoint.start_session(conflicted.group_id, merge_id, conflicted.base_root)
    assert (result["classification"], result["reused_paths"], result["invalid_paths"]) == ("SAFE", ["shared.txt"], [])
    assert result["remaining_conflicts"] == 0
    assert git_integration.remaining_conflicts(merge_id) == []
    assert conflicted.base("ls-files", "-u") == ""
    assert (conflicted.base_root / "shared.txt").read_text(encoding="utf-8") == "main\n"
    assert active_checkpoint(conflicted)["replay_merge_id"] == merge_id


def test_checkpoint_of_another_merge_head_is_dropped_and_the_conflict_stays_open(conflicted):
    hold_resolution(conflicted)
    root = conflicted.base_root
    git.run(["checkout", "-q", "topic"], root)
    (root / "shared.txt").write_text("topic again\n", encoding="utf-8")
    git.run(["commit", "-q", "-am", "topic moved on"], root)
    git.run(["checkout", "-q", "main"], root)
    merge_id = open_conflict(conflicted)
    result = rerere_checkpoint.start_session(conflicted.group_id, merge_id, root)
    assert (result["classification"], result["reused_paths"], result["invalid_paths"]) == (
        "INVALID", [], ["shared.txt"])
    assert active_checkpoint(conflicted) is None
    assert git_integration.remaining_conflicts(merge_id) == ["shared.txt"]
    assert "<<<<<<<" in (root / "shared.txt").read_text(encoding="utf-8")


def test_hold_with_nothing_resolved_is_refused_and_leaves_the_merge_open(conflicted):
    merge_id = open_conflict(conflicted)
    rerere_checkpoint.start_session(conflicted.group_id, merge_id, conflicted.base_root)
    with pytest.raises(GitServiceError) as refused:
        rerere_checkpoint.hold(conflicted.group_id, merge_id)
    assert (refused.value.status, refused.value.code) == (409, "nothing_to_hold")
    assert merge_head_exists(conflicted)
    assert git_integration.get_session(merge_id)["status"] == "open"
    assert active_checkpoint(conflicted) is None


def test_hold_of_a_session_that_is_not_a_finalize_merge_is_refused(provisioned):
    merge_id = seed_git.open_session(provisioned, kind="group_update")
    with pytest.raises(GitServiceError) as refused:
        rerere_checkpoint.hold(provisioned.group_id, merge_id)
    assert (refused.value.status, refused.value.code) == (409, "hold_not_supported")
