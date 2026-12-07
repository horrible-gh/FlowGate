"""Conditions on issuing a worker token: AI-run lease, server-assembled head, chat grant, continuation and the mention."""
import pytest

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke.repository import group_ai_leases
from testkit import seed
from testkit.seed import account_identity as identity_seed


def request_for(flow, **changes) -> dict:
    """The request body naming ``flow`` the way the client does: project, module and the short group name."""
    return {"project": flow["project_id"], "module": flow.get("module") or "none", "group": flow["group_id"].split(".")[-1], **changes}


def hold_lease(flow, run_id="aiv_lease_0001", scope="new"):
    """An AI run that holds the Flow's lease (it is still acquiring, which counts as active)."""
    held = group_ai_leases.acquire(group_id=flow["group_id"], project_id=flow["project_id"], run_id=run_id,
                                   chain_id=None, action_scope=scope, worker_identity=None)
    assert held["run_id"] == run_id
    return run_id


@pytest.mark.parametrize("lease_scope", ["new", "resolve_conflict"])
def test_a_conflict_token_is_refused_while_an_ai_run_holds_the_flow(client, flow, lease_scope):
    run_id = hold_lease(flow, scope=lease_scope)

    response = client.post("/api/v1/token/issue", json=request_for(flow, action_scope="resolve_conflict", merge_id=1))

    assert response.status_code == 403
    assert response.json() == {"detail": f"Cannot issue a resolve_conflict token while group '{flow['group_id']}' has an active "
                                         f"AI-run lease (run_id={run_id})."}


def test_a_conflict_token_for_a_missing_merge_session_answers_the_git_envelope(client, flow):
    run_id = hold_lease(flow)
    group_ai_leases.release(flow["group_id"], run_id)

    response = client.post("/api/v1/token/issue", json=request_for(flow, action_scope="resolve_conflict", merge_id=1))

    body = response.json()
    assert response.status_code == 404
    assert body["ok"] is False and body["error"]["code"] == "not_found" and "merge session 1" in body["error"]["message"]


@pytest.mark.parametrize("scope", ["new", "edit"])
def test_an_ai_run_lease_also_locks_the_group_against_new_and_edit_tokens(client, flow, document, scope):
    hold_lease(flow)

    response = client.post("/api/v1/token/issue", json=request_for(flow, doc_ref=document["doc_id"], action_scope=scope))

    assert response.status_code == 423
    assert "GROUP_AI_RUN_LOCKED" in response.text


@pytest.mark.parametrize("head_type,extra,status", [
    ("TSR", {}, 409), ("TSR", {"continuation_target_seq": 9}, 409),
    ("DS", {}, 200), ("DS", {"continuation_target_seq": 9}, 200),
], ids=["assembled-head", "assembled-head-with-continuation", "ordinary-head", "ordinary-head-with-continuation"])
def test_a_new_token_is_refused_while_the_head_is_assembled_by_the_server(client, flow, document, head_type, extra, status):
    identity_seed.workflow_head(document, head_type)

    response = client.post("/api/v1/token/issue", json=request_for(flow, action_scope="new", **extra))

    assert response.status_code == status
    if status == 409:
        assert "TSR" in response.json()["detail"] and "cannot be written by hand" in response.json()["detail"]
    else:
        assert response.json()["action_scope"] == "new"


def test_a_chat_token_is_refused_for_a_document_that_is_not_a_conversation(client, flow, document):
    response = client.post("/api/v1/token/issue", json=request_for(flow, doc_ref=document["doc_id"], action_scope="chat"))

    assert response.status_code == 403
    assert response.json() == {"detail": "Chat token scope does not match its document."}


def test_a_chat_token_for_a_conversation_is_its_own_append_only_grant(client, flow, admin_user, storage_root):
    conversation = seed.conversations.create_conversation(flow, admin_user)

    response = client.post("/api/v1/token/issue", json=request_for(flow, doc_ref=conversation["doc_id"], action_scope="chat"))

    body = response.json()
    assert response.status_code == 200
    assert body["action_scope"] == "chat" and body["doc_ref"] == conversation["doc_id"] and body["mention"]
    assert token_service.verify(body["raw_token"])["action_scope"] == "chat"


def test_a_continuation_request_stores_the_unmanned_chain_settings_on_the_token(client, flow):
    response = client.post("/api/v1/token/issue", headers={"x-locale": "en"}, json=request_for(
        flow, action_scope="new", continuation_target_seq=6, continuation_review_mode=True,
        continuation_instruction_mode="ai_direct", continuation_auto_approve_item_seqs=[3]))

    assert response.status_code == 200
    record = token_service.verify(response.json()["raw_token"])
    assert record["continuation_target_seq"] == 6 and bool(record["continuation_review_mode"]) is True
    assert record["continuation_instruction_mode"] == "ai_direct" and record["continuation_locale"] == "en"
    assert record["continuation_auto_approve_item_seqs"] == [3]


def test_an_ordinary_request_stores_no_continuation_settings(client, flow):
    response = client.post("/api/v1/token/issue", json=request_for(flow, action_scope="new"))

    assert response.status_code == 200
    record = token_service.verify(response.json()["raw_token"])
    assert record["continuation_target_seq"] is None and not record["continuation_review_mode"]
    assert record["continuation_locale"] is None and not record["continuation_auto_approve_item_seqs"]


@pytest.mark.parametrize("seqs", [[0], [-1]], ids=["zero", "negative"])
def test_a_continuation_with_a_non_positive_item_number_is_refused(client, flow, seqs):
    response = client.post("/api/v1/token/issue", json=request_for(
        flow, action_scope="new", continuation_target_seq=6, continuation_auto_approve_item_seqs=seqs))

    assert response.status_code == 422


@pytest.mark.parametrize("state,next_type", [("none", "<Sequence undecided>"), ("pending", "D"), ("running", "<In progress: D>")])
def test_the_mention_names_the_workflow_head_and_carries_the_issued_token(client, flow, document, admin_user, state, next_type):
    if state != "none":
        running = seed.documents.create_document(flow, admin_user, type_code="D") if state == "running" else None
        identity_seed.workflow_head(document, "D", result_doc_id=running["doc_id"] if running else None)

    response = client.post("/api/v1/token/issue", json=request_for(flow, doc_ref=document["doc_id"], action_scope="new"))

    body = response.json()
    lines = [line for line in body["mention"].splitlines() if line.startswith("next_type:")]
    assert response.status_code == 200
    assert lines and lines[0].removeprefix("next_type:").split("#")[0].strip() == next_type
    assert f"Authorization: Bearer {body['raw_token']}" in body["mention"]
