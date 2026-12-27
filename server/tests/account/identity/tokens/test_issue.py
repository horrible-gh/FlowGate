"""Worker token issuance: POST /api/v1/token/issue, the stored token record and its scope vocabulary."""
from pathlib import Path

import pytest

from flowgate.account.identity.repository import tokens as stored_tokens
from flowgate.account.identity.tokens import service as token_service
from testkit import seed

# Every action scope the tokens table accepts, except chat (it needs a conversation; see test_conditions.py).
STORED_SCOPES = ["new", "edit", "workflow_decide", "review", "test_run", "workflow_sequence_edit",
                 "resolve_conflict", "failure_origin_review", "resolve_base_dirty"]


def request_for(flow, **changes) -> dict:
    """The request body naming ``flow`` the way the client does: project, module and the short group name."""
    return {"project": flow["project_id"], "module": flow.get("module") or "none", "group": flow["group_id"].split(".")[-1], **changes}


def test_edit_token_is_issued_for_an_existing_document(client, admin_user, flow, document):
    response = client.post("/api/v1/token/issue", json=request_for(flow, doc_ref=document["doc_id"], action_scope="edit"))

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is True and body["raw_token"] and body["token_id"] and body["expires_at"] and body["scratch_dir"]
    assert (body["action_scope"], body["doc_ref"], body["group_id"]) == ("edit", document["doc_id"], flow["group_id"])
    assert isinstance(body["mention"], str) and body["mention"]
    record = token_service.verify(body["raw_token"])
    assert (record["project"], record["group_id"], record["doc_ref"], record["action_scope"]) == (
        flow["project_id"], flow["group_id"], document["doc_id"], "edit")
    assert record["issued_to"] == admin_user["user_id"] and record["token_id"] == body["token_id"]


def test_the_scratch_folder_exists_under_the_storage_root_and_is_named_after_the_project(client, project, flow, document, storage_root):
    response = client.post("/api/v1/token/issue", json=request_for(flow, doc_ref=document["doc_id"]))

    scratch = Path(response.json()["scratch_dir"])
    assert response.status_code == 200
    assert scratch.is_dir() and scratch.resolve().is_relative_to(Path(storage_root).resolve())
    assert scratch.name == response.json()["token_id"] and scratch.parent.name == project["project_name"].replace(" ", "_")


def test_scope_is_edit_when_the_document_exists_and_nothing_is_asked(client, flow, document):
    response = client.post("/api/v1/token/issue", json=request_for(flow, doc_ref=document["doc_id"]))

    assert response.status_code == 200
    assert response.json()["action_scope"] == "edit"


def test_explicit_new_scope_is_issued_for_a_flow_without_a_pending_slot(client, flow):
    response = client.post("/api/v1/token/issue", json=request_for(flow, action_scope="new"))

    assert response.status_code == 200
    assert response.json()["action_scope"] == "new"


def test_without_a_document_the_token_is_for_a_new_one(client, flow):
    response = client.post("/api/v1/token/issue", json=request_for(flow))

    assert response.status_code == 200
    assert response.json()["action_scope"] == "new" and response.json()["doc_ref"] is None


def test_a_token_without_a_document_is_not_found_by_a_missing_document(flow, document, admin_user):
    unnamed = {**document, "doc_id": None}
    seed.tokens.issue_worker_token(unnamed, admin_user, action_scope="new")
    stored_tokens.consume(seed.tokens.issue_worker_token(unnamed, admin_user, action_scope="test_run")["token_id"])
    active = seed.tokens.issue_worker_token(document, admin_user, action_scope="new")["token_id"]
    used = seed.tokens.issue_worker_token(document, admin_user, action_scope="test_run")["token_id"]
    stored_tokens.consume(used)

    assert stored_tokens.get_unconsumed_by_doc_ref(None) is None
    assert stored_tokens.get_latest_consumed_by_scope_doc_ref("test_run", None) is None
    assert stored_tokens.get_unconsumed_by_doc_ref(document["doc_id"])["token_id"] == active
    assert stored_tokens.get_latest_consumed_by_scope_doc_ref("test_run", document["doc_id"])["token_id"] == used


def test_a_group_name_that_is_not_a_valid_identifier_is_refused(client, flow):
    response = client.post("/api/v1/token/issue", json={"project": flow["project_id"], "group": flow["title"]})

    assert response.status_code == 422


def test_two_issues_give_two_different_tokens(client, flow, document):
    body = request_for(flow, doc_ref=document["doc_id"])

    first = client.post("/api/v1/token/issue", json=body).json()
    second = client.post("/api/v1/token/issue", json=body).json()

    assert first["raw_token"] != second["raw_token"] and first["token_id"] != second["token_id"]


@pytest.mark.parametrize("changes,status,detail", [
    ({"action_scope": "admin"}, 400, "action_scope must be one of new, edit, chat, resolve_conflict"),
    ({"action_scope": "chat"}, 422, "doc_ref is required for chat"),
    ({"action_scope": "resolve_conflict"}, 422, "merge_id is required for resolve_conflict"),
], ids=["unknown-scope", "chat-without-document", "conflict-without-merge"])
def test_scope_rules_are_enforced(client, flow, changes, status, detail):
    response = client.post("/api/v1/token/issue", json=request_for(flow, **changes))

    assert response.status_code == status
    assert response.json() == {"detail": detail}


def test_a_conflict_token_needs_an_existing_group(client, project):
    response = client.post("/api/v1/token/issue", json={"project": project["project_id"], "module": "none", "group": "0999",
                                                         "action_scope": "resolve_conflict", "merge_id": 1})

    assert response.status_code == 404
    assert response.json() == {"detail": f"Group not found: {project['project_id']}.none.0999"}


@pytest.mark.parametrize("changes", [{"project": "no-such-project"}, {"project": "Not A Project!"}, {"doc_ref": "not-a-document-id"},
                                     {"doc_ref": "proj1.none.0099-N"}, {"doc_ref": "proj1-none-0001-N0001"}],
                         ids=["unknown-project", "malformed-project", "malformed-document", "unknown-document", "retired-dash-document"])
def test_unknown_project_or_document_is_stopped_before_the_handler(client, flow, changes):
    response = client.post("/api/v1/token/issue", json=request_for(flow, **changes))

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


@pytest.mark.parametrize("body", [{}, {"group": "0001"}], ids=["empty", "no-project"])
def test_issue_without_the_required_fields_is_a_validation_error(client, body):
    response = client.post("/api/v1/token/issue", json=body)

    assert response.status_code == 422


def test_issue_without_a_group_is_a_validation_error(client, project):
    response = client.post("/api/v1/token/issue", json={"project": project["project_id"]})

    assert response.status_code == 422


@pytest.mark.parametrize("scope", STORED_SCOPES)
def test_every_scope_the_server_issues_is_stored_and_verifies(document, admin_user, scope):
    issued = seed.tokens.issue_worker_token(document, admin_user, action_scope=scope)

    record = token_service.verify(issued["raw_token"])

    assert (record["action_scope"], record["doc_ref"], record["issued_to"]) == (scope, document["doc_id"], admin_user["user_id"])


def test_a_scope_the_tokens_table_does_not_know_is_refused(document, admin_user):
    with pytest.raises(Exception):
        seed.tokens.issue_worker_token(document, admin_user, action_scope="definitely_not_a_scope")


def test_the_token_remembers_the_run_it_was_issued_for(document, admin_user):
    issued = seed.tokens.issue_worker_token(document, admin_user, ai_run_id="aiv_run_0001")

    assert token_service.verify(issued["raw_token"])["ai_run_id"] == "aiv_run_0001"
