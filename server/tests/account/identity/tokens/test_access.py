"""Who may issue a worker token: project roles, denied callers by scope, worker tokens as callers and the token states."""
import pytest
from fastapi import HTTPException

from flowgate.account.identity.tokens import service as token_service
from testkit import seed

ISSUE_SCOPES = [None, "new", "edit", "chat", "resolve_conflict"]
WORKER_SCOPES = ["new", "edit", "review", "test_run", "workflow_decide", "resolve_conflict"]


def request_for(flow, **changes) -> dict:
    """The request body naming ``flow`` the way the client does: project, module and the short group name."""
    return {"project": flow["project_id"], "module": flow.get("module") or "none", "group": flow["group_id"].split(".")[-1], **changes}


def issue_body(flow, document, scope) -> dict:
    """A request that is valid for every scope, so that a refusal can only come from who is asking."""
    extra = {"merge_id": 1} if scope == "resolve_conflict" else {}
    return request_for(flow, doc_ref=document["doc_id"], action_scope=scope, **extra)


def holder_of(project, role_id) -> dict:
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": role_id}])


@pytest.mark.parametrize("scope", ["new", "edit"])
@pytest.mark.parametrize("role", ["role_admin", "role_developer", "role_reviewer", "role_viewer"])
def test_every_project_role_may_issue_a_token_of_either_document_scope(api_client, project, flow, document, role, scope):
    response = api_client(holder_of(project, role)).post("/api/v1/token/issue", json=issue_body(flow, document, scope))

    assert response.status_code == 200
    assert response.json()["action_scope"] == scope


@pytest.mark.parametrize("access", ["review", "dev"])
def test_workspace_access_alone_lets_a_member_issue_a_token(client, api_client, project, flow, document, member, workspace_id, change, access):
    change(client, "PUT", f"/api/v1/workspaces/{workspace_id}/access/defaults", {"member": access})

    response = api_client(member).post("/api/v1/token/issue", json=issue_body(flow, document, "edit"))

    assert response.status_code == 200


def test_a_member_without_workspace_access_to_the_project_is_refused(api_client, flow, document, member):
    response = api_client(member).post("/api/v1/token/issue", json=issue_body(flow, document, "edit"))

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


@pytest.mark.parametrize("scope", ISSUE_SCOPES, ids=[str(scope) for scope in ISSUE_SCOPES])
@pytest.mark.parametrize("actor,status,details", [
    ("anonymous", 401, ["Not authenticated"]),
    ("no-role", 403, ["Forbidden"]),
    ("role-on-another-project", 403, ["Forbidden"]),
    ("deactivated", 401, ["User account is inactive", "session_revoked"]),
])
def test_a_refused_caller_is_stopped_whatever_scope_it_asks_for(api_client, client, admin_user, project, flow, document, actor, status, details, scope):
    if actor == "anonymous":
        caller = api_client()
    elif actor == "no-role":
        caller = api_client(seed.users.create_user())
    elif actor == "role-on-another-project":
        caller = api_client(holder_of(seed.projects.create_project(admin_user), "role_developer"))
    else:
        holder = holder_of(project, "role_developer")
        caller = api_client(holder)
        client.patch(f"/api/v1/users/{holder['user_id']}", json={"is_active": 0})

    response = caller.post("/api/v1/token/issue", json=issue_body(flow, document, scope))

    assert response.status_code == status
    assert response.json()["detail"] in details


@pytest.mark.parametrize("scope", WORKER_SCOPES)
def test_a_worker_token_of_any_scope_cannot_issue_another_token(api_client, admin_user, flow, document, scope):
    worker = seed.tokens.issue_worker_token(document, admin_user, action_scope=scope)

    response = api_client(token=worker["raw_token"]).post("/api/v1/token/issue", json=request_for(flow, action_scope="new"))

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid authentication credentials"}


@pytest.mark.parametrize("operations,detail", [
    ([], "Invalid authentication credentials"),
    (["revoke"], "Token has been revoked"),
    (["revoke", "revoke"], "Token has been revoked"),
    (["consume"], "Token has already been used"),
    (["consume", "consume"], "Token has already been used"),
    (["consume", "revoke"], "Token has already been used"),
    (["revoke", "consume"], "Token has been revoked"),
], ids=["issued", "revoked", "revoked-twice", "consumed", "consumed-twice", "revoked-after-consume", "consumed-after-revoke"])
def test_a_worker_token_is_judged_by_its_state_before_anything_else(api_client, admin_user, flow, document, operations, detail):
    worker = seed.tokens.issue_worker_token(document, admin_user)
    for operation in operations:
        if operation == "revoke":
            token_service.revoke(worker["token_id"])
        else:
            token_service.consume(worker["token_id"], flow["project_id"])

    response = api_client(token=worker["raw_token"]).post("/api/v1/token/issue", json=request_for(flow, action_scope="new"))

    assert response.status_code == 401
    assert response.json() == {"detail": detail}


@pytest.mark.parametrize("bearer,detail", [("not-a-real-token", "Token is invalid"), ("a.b.c", "Invalid authentication credentials")],
                         ids=["unknown-token", "malformed-session-token"])
def test_a_bearer_that_is_no_token_at_all_is_refused(api_client, flow, bearer, detail):
    response = api_client(token=bearer).post("/api/v1/token/issue", json=request_for(flow, action_scope="new"))

    assert response.status_code == 401
    assert response.json() == {"detail": detail}


def test_revoking_an_unknown_token_is_not_found(store):
    with pytest.raises(HTTPException) as refused:
        token_service.revoke("tok_never_issued")

    assert refused.value.status_code == 404
    assert refused.value.detail == "Token not found: tok_never_issued"


def test_a_worker_token_of_another_project_is_refused(api_client, admin_user, flow, document):
    other_flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    other_document = seed.documents.create_document(other_flow, admin_user)
    worker = seed.tokens.issue_worker_token(other_document, admin_user)

    response = api_client(token=worker["raw_token"]).post("/api/v1/token/issue", json=request_for(flow, action_scope="new"))

    assert response.status_code == 403
    assert response.json() == {"detail": "Worker project mismatch"}


def test_a_document_of_another_project_cannot_be_paired_with_the_project_in_the_request(client, admin_user, flow):
    other_flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    other_document = seed.documents.create_document(other_flow, admin_user)

    response = client.post("/api/v1/token/issue", json=request_for(flow, doc_ref=other_document["doc_id"]))

    assert response.status_code == 403
    assert response.json() == {"detail": "Project/resource mismatch"}
