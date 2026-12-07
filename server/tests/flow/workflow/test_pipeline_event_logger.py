"""The workflow event logger (``flowgate.flow.workflow.pipeline.event_logger``): each helper stores one ``workflow_events``
row with the event type, the states and the metadata it names; an empty metadata is stored as no metadata at all."""
import json

from flowgate.flow.workflow.pipeline import event_logger
from testkit.seed import flow_workflow


def metadata_of(row):
    return json.loads(row["metadata"]) if row["metadata"] else None


def test_state_change_event_keeps_both_states_the_action_and_the_group(flow, admin_user):
    row = event_logger.log_state_changed(project_id=flow["project_id"], actor_user_id=admin_user["user_id"],
                                         from_state="draft", to_state="open", group_id=flow["group_id"],
                                         action_code="submit")

    assert (row["event_type"], row["from_state"], row["to_state"], row["group_id"]) == (
        "state_changed", "draft", "open", flow["group_id"])
    assert metadata_of(row) == {"from": "draft", "to": "open", "action": "submit"}


def test_event_without_metadata_is_stored_with_no_metadata_and_no_document(flow, admin_user):
    row = event_logger.log_event(event_type="action_taken", project_id=flow["project_id"],
                                 actor_user_id=admin_user["user_id"], metadata={})

    assert (row["event_type"], row["metadata"], row["document_id"], row["group_id"]) == ("action_taken", None, None, None)


def test_group_approved_event_says_approved_for_its_group(flow, admin_user):
    row = event_logger.log_group_approved(project_id=flow["project_id"], actor_user_id=admin_user["user_id"],
                                          group_id=flow["group_id"])

    assert (row["event_type"], row["group_id"]) == ("group_approved", flow["group_id"])
    assert metadata_of(row) == {"status": "approved"}


def test_work_started_event_names_its_document_and_the_present_state(flow, admin_user, root):
    document = flow_workflow.stored_document(root["doc_id"])
    row = event_logger.log_work_started(project_id=flow["project_id"], actor_user_id=admin_user["user_id"],
                                        document_id=document["id"], doc_id=root["doc_id"], group_id=flow["group_id"])

    assert (row["event_type"], row["to_state"], row["document_id"]) == ("work_started", "wf_in_progress", document["id"])
    assert metadata_of(row) == {"to_state": "wf_in_progress", "doc_id": root["doc_id"]}


def test_continuous_work_ended_event_has_no_metadata_until_it_names_a_target(flow, admin_user, root):
    document = flow_workflow.stored_document(root["doc_id"])
    bare = event_logger.log_continuous_work_ended(project_id=flow["project_id"], actor_user_id=admin_user["user_id"],
                                                  document_id=document["id"])
    with_target = event_logger.log_continuous_work_ended(project_id=flow["project_id"],
                                                         actor_user_id=admin_user["user_id"],
                                                         document_id=document["id"], doc_id=root["doc_id"],
                                                         target_seq=3)

    assert (bare["event_type"], metadata_of(bare)) == ("continuous_work_ended", None)
    assert metadata_of(with_target) == {"doc_id": root["doc_id"], "target_seq": 3}


def test_continuous_work_failed_drops_the_empty_extras_and_keeps_zero_counts(flow, admin_user):
    row = event_logger.log_continuous_work_failed(
        project_id=flow["project_id"], actor_user_id=admin_user["user_id"], document_id=None,
        group_id=flow["group_id"], run_id="run_1", case_passed=0, case_failed=2,
        extra={"stop_code": "red", "token_id": None})

    assert row["event_type"] == "continuous_work_failed"
    assert metadata_of(row) == {"run_id": "run_1", "case_passed": 0, "case_failed": 2, "stop_code": "red"}


def test_continuation_head_auto_handled_lists_its_items_and_whether_the_mode_fell_back(flow, admin_user, root):
    document = flow_workflow.stored_document(root["doc_id"])
    row = event_logger.log_continuation_head_auto_handled(
        project_id=flow["project_id"], actor_user_id=admin_user["user_id"], group_id=flow["group_id"],
        document_id=document["id"], doc_id=root["doc_id"], auto_handled_item_seqs=[2, 4],
        instruction_mode="auto_approved", mode_requested=None, mode_fallback_applied=1)

    assert row["event_type"] == "continuation_head_auto_handled"
    assert metadata_of(row) == {
        "doc_id": root["doc_id"], "auto_handled_item_seqs": [2, 4], "instruction_mode": "auto_approved",
        "instruction_mode_requested": None, "instruction_mode_fallback_applied": True}


def test_question_responder_event_that_needs_a_person_keeps_only_the_fields_it_was_given(flow, admin_user, root):
    document = flow_workflow.stored_document(root["doc_id"])
    row = event_logger.log_question_responder_event(
        event_type=event_logger.EVT_QNA_USER_DECISION_REQUIRED, project_id=flow["project_id"],
        actor_user_id=admin_user["user_id"], group_id=flow["group_id"], document_id=document["id"],
        doc_id=root["doc_id"], item_id=None, item_seq=3, run_id=None, error_code=None,
        message="a person must decide", requested_provider_id=None)

    assert row["event_type"] == "qna_user_decision_required"
    assert metadata_of(row) == {"doc_id": root["doc_id"], "item_seq": 3, "message": "a person must decide"}
