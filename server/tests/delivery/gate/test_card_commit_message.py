"""The commit of a card's work: the message of its report, then the lines FlowGate finds the commit by. They stay the
last paragraph, so Git reads them as trailers whether the message has a body or not."""
import pytest

from flowgate.delivery.gate.merge import commit
from testkit import git
from testkit.seed.commit_styles import MESSAGE, SUBJECT


@pytest.mark.parametrize("message, subject", [(MESSAGE, SUBJECT), ("fix: shared", "fix: shared")],
                         ids=["with-a-body", "one-line"])
def test_the_lines_flowgate_reads_stay_the_trailers_of_the_commit(worktree_flow, message, subject):
    path = worktree_flow["path"]
    before = git.run(["rev-parse", "HEAD"], path)
    (path / "shared.txt").write_text("changed\n", encoding="utf-8")
    trailers = f"FlowGate-Attempt: attempt-1\nFlowGate-Input: {before}\nFlowGate-Document: report-1"

    def commit_card():
        return commit.create_attempt_commit(worktree_flow["project_id"], path, worktree_flow["branch"], before,
                                            "attempt-1", "report-1", message)

    made, again = commit_card(), commit_card()

    assert made["committed"] is True and made["subject"] == subject, made
    assert git.run(["log", "-1", "--format=%B"], path).strip() == f"{message}\n\n{trailers}"
    assert git.run(["log", "-1", "--format=%(trailers:only)"], path).strip() == trailers
    # Asked again, the same commit is found by those lines.
    assert again["recovered"] is True and (again["commit_sha"], again["subject"]) == (made["commit_sha"], subject)
