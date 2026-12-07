"""Who may call /api/v2/chat/flows/...: a live chat run of that Flow, in the mode the route needs."""
from testkit import seed


def test_requests_without_any_token_are_refused_on_every_route(anonymous_client, flow):
    flow_id = flow["group_id"]
    statuses = [
        anonymous_client.get(f"/api/v2/chat/flows/{flow_id}/ai-options").status_code,
        anonymous_client.get(f"/api/v2/chat/flows/{flow_id}/recovery-basis").status_code,
        anonymous_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/n1/basis").status_code,
        anonymous_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/n1/roles").status_code,
        anonymous_client.patch(f"/api/v2/chat/flows/{flow_id}/nodes/n1/roles", json={}).status_code,
        anonymous_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"cards": [{}]}).status_code,
        anonymous_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={}).status_code,
        anonymous_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/n1/retry", json={}).status_code,
        anonymous_client.post(f"/api/v2/chat/flows/{flow_id}/restart", json={}).status_code,
        anonymous_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/n1/discard", json={}).status_code,
        anonymous_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/n1/discard").status_code,
    ]

    assert statuses == [401] * 11, statuses


def test_a_signed_in_user_is_not_a_chat_run(client, flow):
    flow_id = flow["group_id"]
    statuses = [client.get(f"/api/v2/chat/flows/{flow_id}/ai-options").status_code,
                client.get(f"/api/v2/chat/flows/{flow_id}/recovery-basis").status_code,
                client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"cards": [{}]}).status_code]

    assert statuses == [401] * 3, statuses


def test_a_card_workers_token_is_not_a_chat_run(api_client, flow, chat, admin_user):
    flow_id = flow["group_id"]
    card_client = api_client(token=seed.tokens.issue_worker_token(chat, admin_user)["raw_token"])

    statuses = [card_client.get(f"/api/v2/chat/flows/{flow_id}/ai-options").status_code,
                card_client.get(f"/api/v2/chat/flows/{flow_id}/recovery-basis").status_code,
                card_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={}).status_code,
                card_client.post(f"/api/v2/chat/flows/{flow_id}/restart", json={}).status_code]

    assert set(statuses) <= {401, 403}, statuses


def test_a_reading_mode_run_reads_and_stays_inside_its_flow(api_client, read_run, flow_id, project):
    reader_client = api_client(token=read_run.token)
    other_id = seed.flows.create_flow(project)["group_id"]

    options = reader_client.get(f"/api/v2/chat/flows/{flow_id}/ai-options")
    basis = reader_client.get(f"/api/v2/chat/flows/{flow_id}/recovery-basis")
    unknown_card = reader_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/n1/basis")
    unowned_card = reader_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/n1/roles")

    assert options.status_code == 200 and options.json()["ok"] is True, options.text
    assert basis.status_code == 200 and basis.json()["context"]["flow_id"] == flow_id, basis.text
    assert unknown_card.status_code == 404 and unknown_card.json()["error"]["code"] == "node_not_found"
    assert unowned_card.status_code == 403 and unowned_card.json()["error"]["code"] == "chat_card_not_owned"
    assert reader_client.get(f"/api/v2/chat/flows/{other_id}/ai-options").status_code == 403
    assert reader_client.get(f"/api/v2/chat/flows/{other_id}/recovery-basis").status_code == 403
    assert reader_client.post(f"/api/v2/chat/flows/{other_id}/cards", json={"cards": [{"label": "x"}]}).status_code == 403


def test_a_reading_mode_run_changes_nothing(api_client, read_run, flow_id):
    reader_client = api_client(token=read_run.token)

    refused = [reader_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"cards": [{"label": "x"}]}),
               reader_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={}),
               reader_client.post(f"/api/v2/chat/flows/{flow_id}/restart", json={}),
               reader_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/n1/retry", json={}),
               reader_client.patch(f"/api/v2/chat/flows/{flow_id}/nodes/n1/roles", json={})]
    discard = reader_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/n1/discard", json={})
    take_back = reader_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/n1/discard")

    assert [r.status_code for r in refused] == [403] * 5
    assert {r.json()["error"]["code"] for r in refused} == {"chat_edit_mode_required"}
    assert discard.status_code == take_back.status_code == 403
    assert discard.json()["error"]["code"] == take_back.json()["error"]["code"] == "chat_read_mode_forbidden"


def test_a_run_that_finished_loses_its_access(api_client, edit_run, flow_id):
    worker_client = api_client(token=edit_run.token)
    edit_run.finish()

    options = worker_client.get(f"/api/v2/chat/flows/{flow_id}/ai-options")
    basis = worker_client.get(f"/api/v2/chat/flows/{flow_id}/recovery-basis")
    placed = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"cards": [{"label": "x"}]})

    assert [options.status_code in (401, 409), basis.status_code in (401, 409), placed.status_code in (401, 409)] == [True] * 3
