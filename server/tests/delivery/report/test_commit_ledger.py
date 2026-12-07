"""The TR commit ledger through the commit service: what an approval, a cancel and a restore leave stored."""
import pytest

from flowgate.delivery.report.commit import commit
from testkit import seed


def change(root, text="one\n"):
    """A pending source change in the managed worktree."""
    path = root / "src" / "feature.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def counts(flow):
    stored = commit.group_commit_summary(flow["group_id"])
    return stored["live"], stored["canceled"], stored["no_commit"]


@pytest.fixture
def approved(flow, worktree_tr, worktree_root):
    """A TR whose approval committed one source change: ``(doc id, the changed file)``."""
    path = change(worktree_root)
    payload = commit.on_document_approved(worktree_tr["doc_id"])
    assert payload["committed"] is True, payload
    return worktree_tr["doc_id"], path


def test_an_approval_that_changed_source_stores_one_live_row(flow, worktree_tr, worktree_root):
    change(worktree_root)

    payload = commit.on_document_approved(worktree_tr["doc_id"])

    assert payload["committed"] is True and payload["skipped_reason"] is None and payload["commit"]
    marker = commit.slot_commit_states([worktree_tr["doc_id"]])[worktree_tr["doc_id"]]
    assert marker["state"] == "live" and len(marker["commit"]) == 7 and payload["commit"].startswith(marker["commit"])
    assert marker["restored"] is False and marker["cancel_commit"] is None
    assert counts(flow) == (1, 0, 0)


def test_an_approval_that_changed_no_source_stores_a_row_without_a_commit(flow, worktree_tr, worktree_root):
    payload = commit.on_document_approved(worktree_tr["doc_id"])

    assert payload["committed"] is False and payload["skipped_reason"] == "no_changes" and payload["quiet"] is True
    assert commit.slot_commit_states([worktree_tr["doc_id"]]) == {}
    assert counts(flow) == (0, 0, 1)


def test_an_approval_in_a_project_without_git_stores_a_row_that_says_why(flow, tr):
    payload = commit.on_document_approved(tr["doc_id"])

    assert payload["committed"] is False and payload["skipped_reason"] in ("git_inactive", "no_worktree")
    assert counts(flow) == (0, 0, 1)


def test_the_approval_of_a_document_that_is_not_a_report_stores_nothing(flow, admin_user):
    note = seed.documents.create_document(flow, admin_user, type_code="N")

    assert commit.on_document_approved(note["doc_id"]) is None
    assert counts(flow) == (0, 0, 0)


def test_a_cancel_reverts_the_live_commit_and_the_row_becomes_canceled(flow, approved):
    doc_id, path = approved

    result = commit.cancel_tr_commits(flow["group_id"], [doc_id])

    assert result["attempted"] is True and result["blocked_reason"] is None and result["skipped"] == []
    assert [line["doc_id"] for line in result["canceled"]] == [doc_id] and result["canceled"][0]["cancel_commit"]
    assert counts(flow) == (0, 1, 0)
    marker = commit.slot_commit_states([doc_id])[doc_id]
    assert marker["state"] == "canceled" and marker["cancel_commit"]
    assert not path.exists()
    assert commit.group_commit_summary(flow["group_id"])["reapply_pending"] is True


def test_a_second_cancel_finds_no_live_row_and_changes_nothing(flow, approved):
    doc_id, _path = approved
    commit.cancel_tr_commits(flow["group_id"], [doc_id])

    again = commit.cancel_tr_commits(flow["group_id"], [doc_id])

    assert again["attempted"] is True and again["canceled"] == [] and again["blocked_reason"] is None
    assert counts(flow) == (0, 1, 0)


def test_a_cancel_names_only_the_documents_it_is_asked_for(flow, approved):
    result = commit.cancel_tr_commits(flow["group_id"], ["flowgate.none.0001.0001-TR"])

    assert result["attempted"] is True and result["canceled"] == []
    assert counts(flow) == (1, 0, 0)


def test_a_restore_puts_the_canceled_commit_back_as_a_new_live_row(flow, approved):
    doc_id, path = approved
    commit.cancel_tr_commits(flow["group_id"], [doc_id])

    result = commit.reapply_tr_commits(flow["group_id"], [doc_id])

    assert result["attempted"] is True and result["skipped"] == [] and result["blocked_reason"] is None
    assert [line["doc_id"] for line in result["reapplied"]] == [doc_id] and result["reapplied"][0]["reapply_commit"]
    assert counts(flow) == (1, 1, 0)
    marker = commit.slot_commit_states([doc_id])[doc_id]
    assert marker["state"] == "live" and marker["restored"] is True
    assert path.read_text(encoding="utf-8") == "one\n"
    assert commit.group_commit_summary(flow["group_id"])["reapply_pending"] is False


def test_a_restore_with_nothing_canceled_reapplies_nothing(flow, approved):
    doc_id, _path = approved

    result = commit.reapply_tr_commits(flow["group_id"], [doc_id])

    assert result["attempted"] is True and result["reapplied"] == [] and result["skipped"] == []
    assert counts(flow) == (1, 0, 0)


def test_a_step_redone_after_the_cancel_is_not_restored_twice(flow, worktree_tr, worktree_root, approved):
    doc_id, _path = approved
    commit.cancel_tr_commits(flow["group_id"], [doc_id])
    change(worktree_root, "two\n")
    assert commit.on_document_approved(doc_id)["committed"] is True

    result = commit.reapply_tr_commits(flow["group_id"], [doc_id])

    assert result["reapplied"] == []
    assert [(line["doc_id"], line["reason"]) for line in result["skipped"]] == [(doc_id, "superseded")]
    assert counts(flow) == (1, 1, 0)
