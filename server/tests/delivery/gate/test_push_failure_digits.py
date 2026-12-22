"""A 403 inside a commit id, a branch name or a repository path is not an HTTP status: the push and remote read failures
of a merge and of a confirm gate keep their own cause."""
import pytest

from flowgate.delivery.gate.decisions.publish import git_adapter
from flowgate.delivery.gate.merge.finalize import reconcile_plan
from testkit.seed import infra_git

FORBIDDEN = "fatal: unable to access 'https://git.example.test/repo.git/': The requested URL returned error: 403"


@pytest.mark.parametrize("stderr", [
    "To https://git.example.test/repo.git\n ! [rejected] ab403cd -> main (stale info)",
    "To https://git.example.test/team403/repo.git\n ! [rejected] main -> main (fetch first)",
])
def test_digits_leave_a_rejected_push_a_lease_rejection(stderr):
    assert reconcile_plan.classify_push(1, None, stderr) == reconcile_plan.PUSH_LEASE_REJECTED


@pytest.mark.parametrize("stderr", [
    FORBIDDEN,
    "remote: error: GH006: Protected branch update failed for refs/heads/main.\n"
    " ! [remote rejected] main -> main (protected branch hook declined)",
])
def test_a_forbidden_or_protected_push_is_a_permission_refusal(stderr):
    assert reconcile_plan.classify_push(1, None, stderr) == reconcile_plan.PUSH_PERMISSION


@pytest.mark.parametrize("stderr, refused", [
    ("fatal: unable to access 'https://git.example.test/team403/repo.git/': Could not resolve host", None),
    (FORBIDDEN, "permission"),
])
def test_a_remote_read_failure_is_a_refusal_only_with_the_http_status(stderr, refused):
    assert reconcile_plan.classify_read_failure(None, stderr) == refused


def test_a_gate_push_to_a_branch_named_with_403_that_went_ahead_is_not_an_access_failure(slot):
    slot.remote.git("checkout", "-q", "-b", "fix/403")
    (slot.remote.seed / "ahead.txt").write_text("ahead\n", encoding="utf-8")
    slot.remote.git("add", "ahead.txt")
    slot.remote.git("commit", "-q", "-m", "remote work")
    slot.remote.git("push", "-q", "origin", "fix/403")
    sha = infra_git.commit_file(slot, "ours.txt")

    outcome, code, evidence = git_adapter.push(git_adapter.slot_of(slot.group_id), sha, "fix/403")

    assert (outcome, code) == (git_adapter.PUSH_REJECTED, "push_remote_ahead"), evidence
