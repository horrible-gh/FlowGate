"""The next-action prompt (``flowgate.flow.workflow.pipeline.prompt_copy.build_prompt``): what it names, the expected output
of each document type, the documents of the same Flow it lists, the steps it offers for each status, and the
``prompt_copied`` event it records."""
import json

import pytest

from flowgate.flow.workflow.pipeline import prompt_copy
from flowgate.flow.workflow.repository import workflow_events
from testkit import seed
from testkit.seed import flow_workflow


def build(document, owner):
    return prompt_copy.build_prompt(doc_id=document["doc_id"], actor_user_id=owner["user_id"])


def test_prompt_of_a_document_that_does_not_exist_is_a_value_error(flow, admin_user):
    with pytest.raises(ValueError, match="Document not found"):
        prompt_copy.build_prompt(doc_id=f"{flow['group_id']}.9999-R", actor_user_id=admin_user["user_id"])


@pytest.mark.parametrize("type_code,types,expected", [
    ("R", ["M", "Q", "DS", "N", "T", "TS"], "Review requirements definition, then write AC/RJ or Q"),
    ("N", ["NR"], "Write investigation report (NR)"),
    ("T", ["TR"], "Write task report (TR)"),
    ("D", [], "Review design document, then AC/RJ"),
])
def test_prompt_names_its_document_and_the_output_its_type_expects(flow, admin_user, type_code, types, expected):
    document = seed.documents.create_document(flow, admin_user, type_code=type_code, title="Prompt subject")

    result = build(document, admin_user)

    assert result["doc_id"] == document["doc_id"]
    assert result["expected_output_types"] == types
    assert f"- Document ID: {document['doc_id']}" in result["prompt_text"]
    assert expected in result["prompt_text"]
    assert (result["context"]["project_id"], result["context"]["group_id"]) == (flow["project_id"], flow["group_id"])


def test_prompt_lists_the_other_documents_of_the_same_flow(flow, admin_user, root):
    other = seed.documents.create_document(flow, admin_user, type_code="N", title="Investigation notes")

    result = build(root, admin_user)

    assert "[Related Documents]" in result["prompt_text"]
    assert other["doc_id"] in result["prompt_text"]
    assert [row["doc_id"] for row in result["context"]["related_docs"]] == [other["doc_id"]]


@pytest.mark.parametrize("status,offered", [
    ("draft", "- submit — publish to transition to open status"),
    ("open", "- approve — approve (requires document.approve permission)"),
    ("rejected", "- resubmit — resubmit (back to open status)"),
    ("approved", "- close — final closure"),
])
def test_prompt_offers_the_next_steps_of_the_document_status(flow, admin_user, root, status, offered):
    flow_workflow.set_document_status(root, status)

    result = build(root, admin_user)

    assert offered in result["prompt_text"]


def test_prompt_is_recorded_as_a_prompt_copied_event_of_its_document(flow, admin_user, root):
    build(root, admin_user)

    document = flow_workflow.stored_document(root["doc_id"])
    copied = [row for row in workflow_events.list_by_document(document["id"]) if row["event_type"] == "prompt_copied"]

    assert len(copied) == 1
    assert json.loads(copied[0]["metadata"])["doc_id"] == root["doc_id"]
    assert json.loads(copied[0]["metadata"])["template"] == "R"
