"""Classify GitHub workflow permission refusals separately from other push errors.

A token without workflow permission cannot push any commit that changes a file under
.github/workflows/. The workflow classification requires GitHub's full refusal phrase.
"""
import subprocess

import pytest

from flowgate.delivery.gate.publish import push_reject

_WORKFLOW_REFUSALS = (
    " ! [remote rejected] feature/v0.2.0 -> feature/v0.2.0 (refusing to allow a Personal Access Token"
    " to create or update workflow `.github/workflows/ci.yml` without `workflow` scope)",
    " ! [remote rejected] main -> main (refusing to allow a GitHub App to create or update workflow"
    " `.github/workflows/ci.yml` without `workflows` permission)",
    " ! [remote rejected] main -> main (refusing to allow an OAuth App to create or update workflow"
    " `.github/workflows/ci.yml` without `workflow` scope)",
)


def _proc(stderr: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(["git", "push"], 1, "", stderr)


@pytest.mark.parametrize("line", _WORKFLOW_REFUSALS)
def test_a_workflow_permission_refusal_is_the_workflow_kind(line):
    stderr = "To https://github.com/acme/repo.git\n" + line + "\nerror: failed to push some refs to 'https://github.com/acme/repo.git'\n"
    reject = push_reject.build(_proc(stderr), remote_ahead=False, local_ahead=2)
    assert reject["kind"] == "workflow"
    assert reject["retryable"] is False
    assert any("workflow" in l for l in reject["lines"])
    # The run's error code is unchanged: the same push_rejected stop and [Push again] as before.
    assert push_reject.error_code(stderr) == "push_rejected"


def test_a_remote_that_went_ahead_still_wins_over_the_workflow_words():
    assert push_reject.kind_of(_proc(_WORKFLOW_REFUSALS[0]), True) == "remote_ahead"


@pytest.mark.parametrize("stderr", (
    " ! [remote rejected] main -> main (pre-receive hook declined)\nremote: workflow check failed",
    " ! [remote rejected] main -> main (refusing to allow a push to this ref)",
    # Another refusal whose branch or file name merely contains "workflow" is not this kind.
    " ! [remote rejected] feature/workflow-fix -> feature/workflow-fix (refusing to allow a push to this ref)",
    " ! [remote rejected] main -> main (refusing to allow a push to this ref)\nremote: see docs/workflow.md",
))
def test_only_both_phrases_together_make_the_workflow_kind(stderr):
    assert push_reject.kind_of(_proc(stderr), False) != "workflow"


def test_the_workflow_refusal_is_found_whatever_the_case():
    assert push_reject.kind_of(_proc(_WORKFLOW_REFUSALS[0].upper()), False) == "workflow"


@pytest.mark.parametrize("stderr, expected", [
    ("fatal: unable to access 'https://example.test/repo.git/': The requested URL returned error: 403",
     "push_authentication_required"),
    ("remote: Permission denied (publickey).", "push_authentication_required"),
    (" ! [rejected] main -> main (fetch first)", "push_rejected"),
    (" ! [remote rejected] main -> main (protected branch hook declined)", "push_protected_branch"),
])
def test_the_run_distinguishes_access_failures_from_remote_changes_and_branch_policy(stderr, expected):
    assert push_reject.error_code(stderr) == expected


_REJECTIONS = [
    pytest.param("To https://example.test/team403/repo.git\n ! [rejected] main -> main (fetch first)",
                 "remote_ahead", id="repository-path"),
    pytest.param("remote: error: GH013: Repository rule violations found for commit ab403cd",
                 "rule", id="commit-id"),
]


@pytest.mark.parametrize("stderr, kind", _REJECTIONS)
def test_digits_in_a_repository_path_or_object_id_preserve_the_rejection_kind(stderr, kind):
    assert push_reject.build(_proc(stderr))["kind"] == kind


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="server bug: the run treats 403 in a repository path or object ID as an HTTP status")
@pytest.mark.parametrize("stderr, _kind", _REJECTIONS)
def test_digits_in_a_repository_path_or_object_id_do_not_signal_an_access_failure(stderr, _kind):
    assert push_reject.error_code(stderr) == "push_rejected"
