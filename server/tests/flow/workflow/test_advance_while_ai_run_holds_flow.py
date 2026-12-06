"""``POST /api/v1/workflow/{doc_id}/advance`` while an AI run holds the Flow: refused with 423 under the group lock code and
no token is handed out; once the run lets the Flow go, the same advance hands out the token."""
from testkit.seed import flow_workflow


def test_advance_is_refused_while_an_ai_run_holds_the_flow(client, flow, decided):
    flow_workflow.hold_flow(flow)

    response = client.post(f"/api/v1/workflow/{decided['doc_id']}/advance")

    assert response.status_code == 423, response.text
    assert response.json()["error"]["code"] == "GROUP_AI_RUN_LOCKED"


def test_advance_hands_out_the_token_once_the_ai_run_has_let_the_flow_go(client, flow, decided):
    flow_workflow.hold_flow(flow)
    refused = client.post(f"/api/v1/workflow/{decided['doc_id']}/advance")

    released = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")
    retried = client.post(f"/api/v1/workflow/{decided['doc_id']}/advance")

    assert (refused.status_code, released.status_code, retried.status_code) == (423, 200, 201)
