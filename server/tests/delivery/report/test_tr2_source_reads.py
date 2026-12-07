"""Reads of a TR2 proposal that need the Flow's managed worktree or a saved revision."""
import pytest

from testkit.seed import delivery_report


def test_precheck_of_a_ready_proposal_says_it_applies(client, edit_tr2):
    response = client.post(f"/api/v1/documents/{edit_tr2['doc_id']}/tr2/precheck")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["ready"] is True and body["drift"] is False and body["worktree_clean"] is True
    assert body["targets"] == ["README.md"] and body["code"] is None
    assert [(edit["id"], edit["status"]) for edit in body["edits"]] == [("e1", "applicable")]


def test_precheck_of_a_proposal_whose_source_moved_reports_the_drift(client, flow, admin_user, worktree_root):
    stale = delivery_report.create_tr2(flow, admin_user, body=delivery_report.edit_body(flow, worktree_root, drift=True))

    response = client.post(f"/api/v1/documents/{stale['doc_id']}/tr2/precheck")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["ready"] is False and body["drift"] is True and body["code"] == "tr2_source_drift"


def test_precheck_of_a_proposal_whose_anchor_is_gone_names_the_edit(client, flow, admin_user, worktree_root):
    body = delivery_report.edit_body(flow, worktree_root)
    body["edit_spec"]["edits"][0]["anchor_old"] = "absent text"
    broken = delivery_report.create_tr2(flow, admin_user, body=body)

    response = client.post(f"/api/v1/documents/{broken['doc_id']}/tr2/precheck")

    assert response.status_code == 200, response.json()
    result = response.json()
    assert result["ready"] is False and result["code"] == "tr2_edit_not_applicable"
    assert [(edit["id"], edit["status"]) for edit in result["edits"]] == [("e1", "anchor_missing")]


def test_a_declared_edit_target_is_read_from_the_worktree(client, edit_tr2):
    response = client.get(f"/api/v1/documents/{edit_tr2['doc_id']}/tr2/files/README.md")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["path"] == "README.md" and body["kind"] == "edit" and body["exists"] is True
    assert body["before_text"] == "hello\n" and body["size"] == 6 and body["truncated"] is False
    assert [edit["id"] for edit in body["edits"]] == ["e1"]


def test_a_declared_target_that_is_not_in_the_worktree_is_read_as_missing(client, flow, admin_user, worktree_root):
    absent = delivery_report.create_tr2(
        flow, admin_user, body=delivery_report.edit_body(flow, worktree_root, file="docs/absent.md"))

    response = client.get(f"/api/v1/documents/{absent['doc_id']}/tr2/files/docs/absent.md")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["exists"] is False and body["size"] is None and body["before_text"] is None


@pytest.fixture
def saved(client, tr2):
    """The revision number of the one saved revision of ``tr2``."""
    return delivery_report.save_snapshot(tr2, delivery_report.tr2_body({"group_id": tr2["group_id"]}))


def test_a_saved_revision_is_read_with_its_body(client, tr2, saved):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/revisions/{saved}")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["revision_no"] == saved and body["usable"] is True and body["is_current"] is True
    assert body["body"]["edit_spec"]["termination"] == "needs_more_work"
    assert '"tr2_version":1' in body["content"]


def test_the_recovery_view_offers_the_saved_revision(client, tr2, saved):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/recovery")

    assert response.status_code == 200
    body = response.json()
    assert [item["revision_no"] for item in body["revisions"]] == [saved]
    assert body["recommended_revision_no"] == saved and body["recoverable"] is True


@pytest.mark.parametrize("revision", ["x", "1.5", "-"])
def test_a_revision_number_that_is_not_an_integer_is_a_validation_error(client, tr2, revision):
    response = client.get(f"/api/v1/documents/{tr2['doc_id']}/tr2/revisions/{revision}")

    assert response.status_code == 422
