"""Final approval of a Git Flow: ``POST /api/v1/documents/workflow/finalize`` measures the real changes of the Flow's worktree
against its recorded work-base commit and the changes the reports declared (document.approve). The plain finalize cases
(no Git, steps not approved, permissions) are in test_document_workflow_routes.py."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow, flow_workflow_scope


@pytest.fixture
def git_root(git_flow, admin_user):
    """The root requirement of the Git Flow, its workflow not closed."""
    return seed.documents.create_document(git_flow, admin_user, type_code="R", title="Root requirement")


@pytest.fixture
def worktree(project, git_flow, checkout):
    """The Flow's real worktree on ``main`` with its work-base floor recorded as verified; nothing changed in it yet."""
    return flow_workflow_scope.start_worktree(project, git_flow, checkout)


def finalize(client, root):
    return client.post("/api/v1/documents/workflow/finalize", json={"doc_id": root["doc_id"]})


def review_status(root):
    return flow_workflow.stored_document(root["doc_id"])["doc_review_status"]


def test_finalize_refuses_a_change_nobody_reported_and_keeps_the_workflow_open(client, git_root, worktree):
    before = review_status(git_root)
    flow_workflow_scope.leave_change(worktree, "unreported.txt")

    response = finalize(client, git_root)

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "unresolved_unreported_changes"
    assert (detail["unresolved_count"], detail["truncated"]) == (1, False)
    assert detail["unresolved"] == [{"path": "unreported.txt", "actual_status": "A", "old_path": None}]
    assert review_status(git_root) == before != "wf_done"


def test_finalize_lists_only_the_first_forty_unreported_paths_and_says_it_cut_the_list(client, git_root, worktree):
    for number in range(41):
        flow_workflow_scope.leave_change(worktree, f"stray-{number:02d}.txt")

    response = finalize(client, git_root)

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "unresolved_unreported_changes"
    assert (detail["unresolved_count"], len(detail["unresolved"]), detail["truncated"]) == (41, 40, True)
    assert review_status(git_root) != "wf_done"


def test_finalize_closes_the_workflow_once_a_report_declares_the_change(client, git_flow, admin_user, git_root, worktree):
    flow_workflow_scope.leave_change(worktree, "reported.txt")
    flow_workflow_scope.report_changes(git_flow, admin_user, ["reported.txt"])

    response = finalize(client, git_root)

    assert response.status_code == 200, response.text
    assert response.json()["document"]["doc_review_status"] == "wf_done"
    assert review_status(git_root) == "wf_done"


def test_finalize_refuses_when_one_of_two_changes_is_still_unreported(client, git_flow, admin_user, git_root, worktree):
    flow_workflow_scope.leave_change(worktree, "reported.txt")
    flow_workflow_scope.leave_change(worktree, "forgotten.txt")
    flow_workflow_scope.report_changes(git_flow, admin_user, ["reported.txt"])

    response = finalize(client, git_root)

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert [row["path"] for row in detail["unresolved"]] == ["forgotten.txt"] and detail["unresolved_count"] == 1
    assert review_status(git_root) != "wf_done"


def test_finalize_of_a_worktree_without_changes_closes_the_workflow(client, git_root, worktree):
    response = finalize(client, git_root)

    assert response.status_code == 200, response.text
    assert review_status(git_root) == "wf_done"


def test_finalize_refuses_while_the_work_base_commit_is_not_verified(client, git_flow, git_root, worktree):
    before = review_status(git_root)
    flow_workflow_scope.record_unverified(git_flow, "fork_ambiguous")
    flow_workflow_scope.leave_change(worktree, "unmeasured.txt")

    response = finalize(client, git_root)

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "group_work_base_unverified"
    assert "work-base commit" in detail["message"]
    assert detail["details"]["group_id"] == git_flow["group_id"]
    assert (detail["details"]["work_base_ref"], detail["details"]["work_base_state"]) == ("main", "unverified")
    assert detail["details"]["reason"] == "fork_ambiguous"
    assert review_status(git_root) == before != "wf_done"


def test_a_repeat_finalize_of_a_closed_workflow_answers_the_same_closed_root(client, git_root, worktree):
    assert finalize(client, git_root).status_code == 200

    again = finalize(client, git_root)

    assert again.status_code == 200, again.text
    assert again.json()["document"]["doc_review_status"] == "wf_done"
