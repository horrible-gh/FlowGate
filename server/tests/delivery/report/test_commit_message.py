"""The commit message every report submission carries: one ASCII line of at most 200 characters."""
import pytest

from flowgate.delivery.gate.merge import review
from flowgate.delivery.report.commit import commit, commit_message
from testkit.seed import flow_workflow


@pytest.mark.parametrize("raw, expected", [
    ("fix(git): use fix/feat", "fix(git): use fix/feat"),
    ("  fix:   spaced \t words  ", "fix: spaced words"),
    ("x" * 200, "x" * 200),
])
def test_a_one_line_ascii_message_is_kept_with_its_spaces_folded(raw, expected):
    assert commit_message.validate(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "   ", "한글 메시지", "first\nsecond", "first\rsecond", "x" * 201])
def test_a_message_that_is_empty_not_ascii_multi_line_or_too_long_is_refused(raw):
    with pytest.raises(ValueError, match="commit_message is required"):
        commit_message.validate(raw)


@pytest.mark.parametrize("old, new, report_kind, flow_kind", [("R", "B", "fix", "fix"), ("B", "R", "feat", "chore")])
def test_a_commit_after_a_kind_change_takes_the_kind_of_the_new_root(client, flow, admin_user, storage_root, old, new,
                                                                     report_kind, flow_kind):
    root = flow_workflow.filed_document(flow, admin_user, type_code=old)
    flow_workflow.convert_root(client, flow, admin_user, root, new)

    report = {"group_id": flow["group_id"], "commit_message": "Save the form"}
    assert commit.commit_subject(report) == f"{report_kind}: Save the form"
    assert review.derive_commit_type(flow["group_id"]) == flow_kind


@pytest.mark.parametrize("status", ["draft", "cancelled"])
@pytest.mark.parametrize("kind, report_kind, flow_kind", [("B", "fix", "fix"), ("R", "feat", "chore")])
def test_a_commit_of_a_flow_with_one_root_takes_its_kind(flow, admin_user, storage_root, kind, report_kind, flow_kind,
                                                         status):
    root = flow_workflow.filed_document(flow, admin_user, type_code=kind)
    flow_workflow.set_document_status(root, status)

    report = {"group_id": flow["group_id"], "commit_message": "Save the form"}
    assert commit.commit_subject(report) == f"{report_kind}: Save the form"
    assert review.derive_commit_type(flow["group_id"]) == flow_kind
