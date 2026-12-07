"""F144: a push GitHub refuses for the token's missing Workflows permission is its own ``pushReject`` kind.

GitHub refuses the whole push when one commit touches ``.github/workflows/`` and the token has no
Workflows permission. Before F144 that fell into ``other`` (screen: "rejected by the remote").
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
