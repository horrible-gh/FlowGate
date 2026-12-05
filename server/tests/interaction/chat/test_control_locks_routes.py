"""Locks and unavailable features of the chat's card routes: a running card, a done card, a stopped run, a missing table."""
from testkit import seed, wait
from testkit.seed import interaction_chat


def start_card_ai(worker_client, ai_executor, worktree_flow, flow_id, card_key):
    """The card's execution AI is chosen, its instruction written and the Flow's run started; returns the start answer
    once the card's AI has been called. It stays working until the test ends: the chat fixture holds the AI executor."""
    provider = seed.providers.register_provider(name="Card AI")
    read = worker_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles")
    assigned = worker_client.patch(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles", json={
        "roles": {"execution": {"kind": "assigned", "provider_id": provider["id"]}},
        "expected_settings_version": read.json()["settings_version"]})
    assert assigned.status_code == 200, assigned.text
    interaction_chat.write_instruction(worktree_flow, card_key)
    calls = len(ai_executor.calls)
    started = worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={})
    assert started.status_code == 201, started.text
    wait.until(lambda: len(ai_executor.calls) > calls, timeout=30, message=f"the card's AI never started: {started.text}")
    return started.json()


def test_roles_of_a_card_whose_ai_is_working_cannot_change(worker_client, ai_executor, worktree_flow, flow_id, placed, card_key):
    start_card_ai(worker_client, ai_executor, worktree_flow, flow_id, card_key)
    version = worker_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles").json()["settings_version"]

    locked = worker_client.patch(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles", json={
        "roles": {"execution": {"kind": "not_used"}}, "expected_settings_version": version})

    assert locked.status_code == 409, locked.text
    assert locked.json()["error"]["code"] == "node_settings_locked"


def test_roles_of_a_server_without_the_ai_role_tables_are_unavailable(no_ai_role_tables, worker_client, flow_id, placed, card_key):
    read = worker_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles")
    assert read.status_code == 200 and read.json()["roles_available"] is False, read.text

    response = worker_client.patch(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles", json={
        "roles": {"execution": {"kind": "not_used"}}, "expected_settings_version": read.json()["settings_version"]})

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "card_roles_unavailable"


def test_roles_of_a_server_without_the_chat_role_record_are_unavailable(no_chat_role_record, worker_client, flow_id, placed, card_key):
    response = worker_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles")

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "chat_card_roles_unavailable"


def test_a_card_that_is_done_in_the_run_cannot_be_discarded(worker_client, flow_id, placed, card_key):
    started = worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={"allow_instruction_ai": True})
    assert started.status_code == 201, started.text

    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/{placed['root']['node_key']}/discard", json={})

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "graph_discard_done_node"


def test_a_card_can_be_discarded_and_taken_back_once_the_users_stop_has_ended_the_run(client, worker_client, ai_executor,
                                                                                   worktree_flow, flow_id, placed, card_key):
    started = start_card_ai(worker_client, ai_executor, worktree_flow, flow_id, card_key)

    stopped = client.post(f"/api/v1/runs/{started['run']['run_id']}/stop", json={})
    discard = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/discard", json={})
    take_back = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/discard")

    assert stopped.status_code == 200, stopped.text
    assert client.get(f"/api/v1/flows/{flow_id}/runs/current").json()["run"]["status"] == "idle"
    assert discard.status_code == 200 and discard.json()["discarded"] is True, discard.text
    assert take_back.status_code == 200 and take_back.json()["discarded"] is False, take_back.text
