"""POST /api/v1/conversations/{doc_id}/auto-title: the one AI title a new chat owes."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow, interaction_chat

STATUS = "[account 1] 5h=?, weekly=17%"
BAD_BODIES = [
    pytest.param({}, id="no-provider"),
    pytest.param({"provider_id": ""}, id="provider-empty"),
    pytest.param({"provider_id": 5}, id="provider-not-text"),
    pytest.param(["provider"], id="not-an-object"),
]


def make_chat(client, flow, *, owes=True, message="Fix the invoice rounding bug", title="New chat"):
    created = client.post("/api/v1/conversations", json={
        "project_id": flow["project_id"], "group_id": flow["group_id"], "title": title, "auto_title": owes})
    assert created.status_code == 201, created.text
    doc_id = created.json()["doc_id"]
    if message:
        said = client.post(f"/api/v1/documents/{doc_id}/conversation/turn",
                           json={"body": message, "idempotency_key": f"title-turn-{doc_id[-12:]}"})
        assert said.status_code == 201, said.text
    return doc_id


def test_title_is_made_by_a_provider_that_answers_and_is_paid_once(client, flow, storage_root):
    provider = interaction_chat.title_provider(storage_root, "{mark}: Billing review\n")
    doc_id = make_chat(client, flow)

    response = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": provider["id"]})
    again = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": provider["id"]})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["doc_id"] == doc_id and body["title"] == "Billing review"
    assert again.status_code == 409 and again.json()["error"]["code"] == "conversation_auto_title_not_owed"


@pytest.mark.parametrize("kind, reply", [
    ("custom", f"{STATUS}\n{{mark}}: Billing review\n"),
    ("custom", f"{{mark}}: Billing review\n{STATUS}\n"),
    ("custom", f"{STATUS}\n\n{{mark}}: Billing review\n"),
    ("custom", f"{{mark}}: Billing review\n\n{STATUS}\n"),
    ("claude", f"{STATUS}\n{{mark}}: Billing review\n"),
    ("claude", f"{{mark}}: Billing review\n\n{STATUS}\n"),
    ("custom", f"{{asked}}\n{{mark}}: Billing review\n\n{STATUS}\n"),
], ids=["status-first", "status-last", "status-blank-title", "title-blank-status", "claude-status-first",
        "claude-status-last", "request-echoed"])
def test_title_line_is_saved_wherever_the_executor_prints_its_own_lines(client, flow, storage_root, kind, reply):
    provider = interaction_chat.title_provider(storage_root, reply, kind=kind)
    doc_id = make_chat(client, flow, message="TITLE: Something else\nFix the invoice rounding bug")

    response = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": provider["id"]})

    assert response.status_code == 200, response.text
    assert response.json()["title"] == "Billing review"
    assert flow_workflow.stored_document(doc_id)["title"] == "Billing review"


@pytest.mark.parametrize("reply", [f"{STATUS}\n", "Billing review\n", "{asked}\nBilling review\n"],
                         ids=["status-only", "no-label", "request-echoed"])
def test_answer_without_the_title_line_fails_and_keeps_the_chat_title(client, flow, storage_root, reply):
    provider = interaction_chat.title_provider(storage_root, reply)
    doc_id = make_chat(client, flow, message="TITLE: Something else\nFix the invoice rounding bug")

    response = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": provider["id"]})

    assert response.status_code == 502, response.text
    assert response.json()["error"]["code"] == "conversation_auto_title_failed"
    assert flow_workflow.stored_document(doc_id)["title"] == "New chat"


def test_title_of_a_provider_that_cannot_start_fails_and_settles_the_debt(client, flow):
    broken = seed.providers.register_provider(cli_command="testkit-missing-title-cli --print")
    doc_id = make_chat(client, flow)

    response = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": broken["id"]})
    again = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": broken["id"]})

    assert response.status_code == 502, response.text
    assert response.json()["error"]["code"] == "conversation_auto_title_failed"
    assert again.status_code == 409 and again.json()["error"]["code"] == "conversation_auto_title_not_owed"


def test_title_of_a_provider_nobody_can_use_is_unavailable_and_stays_owed(client, flow):
    doc_id = make_chat(client, flow)

    first = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": "no-such-provider"})
    second = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": "no-such-provider"})

    assert first.status_code == second.status_code == 409, first.text
    assert first.json()["error"]["code"] == second.json()["error"]["code"] == "conversation_auto_title_unavailable"


@pytest.mark.parametrize("state, code", [("not_owed", "conversation_auto_title_not_owed"),
                                         ("changed", "conversation_title_changed"),
                                         ("no_message", "conversation_auto_title_no_message")])
def test_title_of_a_chat_in_the_wrong_state_is_a_conflict(client, flow, state, code):
    if state == "not_owed":
        doc_id = make_chat(client, flow, owes=False)
    elif state == "changed":
        doc_id = make_chat(client, flow)
        interaction_chat.retitle_chat(doc_id, "Renamed by hand")
    else:
        doc_id = make_chat(client, flow, message=None)

    response = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": "anything"})

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == code


@pytest.mark.parametrize("body", BAD_BODIES)
def test_title_request_with_a_bad_body_is_a_422(client, flow, body):
    doc_id = make_chat(client, flow)

    response = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json=body)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "conversation_invalid_request"


@pytest.mark.parametrize("who, status", [("anonymous_client", 401), ("outsider_client", 403)])
def test_title_request_of_a_caller_without_the_right_is_refused(request, client, flow, who, status):
    doc_id = make_chat(client, flow)
    caller = request.getfixturevalue(who)

    response = caller.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": "anything"})

    assert response.status_code == status, response.text


def test_title_of_a_chat_or_document_that_is_not_there_is_a_404(client, flow, admin_user):
    note = seed.documents.create_document(flow, admin_user, type_code="N")

    missing = client.post(f"/api/v1/conversations/{flow['group_id']}.0099-CH/auto-title", json={"provider_id": "anything"})
    not_a_chat = client.post(f"/api/v1/conversations/{note['doc_id']}/auto-title", json={"provider_id": "anything"})

    assert missing.status_code == 404 and not_a_chat.status_code == 404, (missing.text, not_a_chat.text)


def test_title_in_a_disposed_flow_is_a_conflict(client, flow):
    doc_id = make_chat(client, flow)
    interaction_chat.dispose_flow(flow)

    response = client.post(f"/api/v1/conversations/{doc_id}/auto-title", json={"provider_id": "anything"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conversation_group_disposed"
