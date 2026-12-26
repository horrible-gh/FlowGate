"""Chat card routes: roles, AI options, recovery basis, retry, restart and discard of the cards a chat placed."""
from testkit import seed
from testkit.seed import interaction_chat


def basis_of(worker_client, flow_id, key=None):
    if key is None:
        response = worker_client.get(f"/api/v2/chat/flows/{flow_id}/recovery-basis")
    else:
        response = worker_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/{key}/basis")
    assert response.status_code == 200, response.text
    return response.json()


def test_roles_are_read_and_changed_with_the_version_the_read_gave(worker_client, flow_id, placed, card_key, worktree_chat):
    provider = seed.providers.register_provider(name="Roles AI")

    read = worker_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles")
    assert read.status_code == 200, read.text
    body = read.json()
    version = body["settings_version"]
    assert body["node_key"] == card_key and body["flow_id"] == flow_id and body["chat_can_change"] is True
    assert "execution" in body["applicable_roles"] and isinstance(version, int)
    assert body["placed"]["chat_doc_id"] == worktree_chat["doc_id"]

    changed = worker_client.patch(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles", json={
        "roles": {"execution": {"kind": "assigned", "provider_id": provider["id"]}}, "expected_settings_version": version})

    assert changed.status_code == 200, changed.text
    assert changed.json()["changed_roles"] == ["execution"] and changed.json()["settings_version"] == version + 1
    again = worker_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles")
    assert again.json()["settings_version"] == version + 1
    start_card = worker_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/{placed['root']['node_key']}/roles")
    assert start_card.status_code == 403 and start_card.json()["error"]["code"] == "chat_card_not_owned"


def test_a_counted_review_with_no_review_ai_is_told_as_no_review(worker_client, flow_id, placed, card_key):
    provider = seed.providers.register_provider(name="Review AI")
    url = f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles"

    def change(**body):
        version = worker_client.get(url).json()["settings_version"]
        response = worker_client.patch(url, json={**body, "expected_settings_version": version})
        assert response.status_code == 200, response.text
        return response.json()

    uncounted = change(roles={"review": {"kind": "not_used"}}, settings={"review_count": 0})
    counted = change(settings={"review_count": 1})
    chosen = change(roles={"review": {"kind": "assigned", "provider_id": provider["id"]}})

    assert uncounted["roles"]["review"]["outcome"] == "no_review" and uncounted["facts"] == []
    assert counted["roles"]["review"]["outcome"] == "no_review" and counted["settings"]["review_count"]["value"] == 1
    assert len(counted["facts"]) == 1 and "no review runs" in counted["facts"][0]
    assert worker_client.get(url).json()["roles"]["review"]["outcome"] != "no_review" and chosen["facts"] == []


def test_the_instruction_ai_of_a_written_instruction_is_told_as_not_used(worker_client, worktree_flow, flow_id, placed,
                                                                         card_key):
    provider = seed.providers.register_provider(name="Instruction AI")
    url = f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles"
    version = worker_client.get(url).json()["settings_version"]
    chosen = worker_client.patch(url, json={"roles": {"instruction": {"kind": "assigned", "provider_id": provider["id"]}},
                                            "expected_settings_version": version})
    assert chosen.status_code == 200, chosen.text
    before = chosen.json()

    interaction_chat.write_instruction(worktree_flow, card_key)
    after = worker_client.get(url).json()

    assert before["roles"]["instruction"]["provider_id"] == provider["id"] and before["facts"] == []
    told = after["roles"]["instruction"]
    assert (told["state"], told["outcome"]) == ("not_used", "already_written")
    assert told.get("provider_id") is None and told.get("display_name") is None
    assert before["roles"]["instruction"]["selected"] and told["selected"] is None
    assert len(after["facts"]) == 1 and "no instruction AI is used" in after["facts"][0]


def test_roles_changed_with_a_stale_version_or_an_ai_nobody_may_pick_are_refused(worker_client, flow_id, placed, card_key):
    provider = seed.providers.register_provider(name="Roles AI")
    version = worker_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles").json()["settings_version"]

    stale = worker_client.patch(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles", json={
        "roles": {"execution": {"kind": "assigned", "provider_id": provider["id"]}}, "expected_settings_version": version + 98})
    unselectable = worker_client.patch(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles", json={
        "roles": {"execution": {"kind": "assigned", "provider_id": "no-such-ai"}}, "expected_settings_version": version})

    assert stale.status_code == 409 and stale.json()["error"]["code"] == "gate_context_changed", stale.text
    assert unselectable.status_code == 422 and unselectable.json()["error"]["code"] == "invalid_request", unselectable.text
    assert [e["reason"] for e in unselectable.json()["error"]["params"]["errors"]] == ["ai_not_selectable"], unselectable.text


def test_ai_options_and_the_recovery_basis_name_what_the_chat_may_pick_and_rely_on(worker_client, flow_id, card_key):
    seed.providers.register_provider(name="Optional AI")

    options = worker_client.get(f"/api/v2/chat/flows/{flow_id}/ai-options")
    flow_basis = basis_of(worker_client, flow_id)
    card_basis = basis_of(worker_client, flow_id, card_key)
    unknown = worker_client.get(f"/api/v2/chat/flows/{flow_id}/nodes/n99/basis")

    assert options.status_code == 200, options.text
    assert options.json()["ok"] is True and "Optional AI" in options.text
    assert flow_basis["context"]["flow_id"] == flow_id and flow_basis["context"]["node_key"] is None
    assert card_basis["context"]["node_key"] == card_key and card_basis["context_digest"]
    assert flow_basis["group_head"] is not None and "new_attempt" in card_basis
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "node_not_found"


def test_retry_of_a_card_in_a_running_flow_needs_a_current_context(worker_client, flow_id, card_key, started):
    context = basis_of(worker_client, flow_id, card_key)["context"]

    stale = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/retry",
                               json={"request_id": "retry-request-0002", "expected_context": {**context, "run_id": "old"}})
    retried = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/retry",
                                 json={"request_id": "retry-request-0001", "expected_context": context})

    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "recovery_context_changed"
    assert retried.status_code == 200, retried.text
    assert retried.json()["ok"] is True and "followup" in retried.json()


def test_retry_supersedes_the_report_draft_the_card_made_so_it_is_not_left_as_a_free_card(worker_client, flow_id, card_key,
                                                                                           started):
    from flowgate.flow.card.documents import document_access, repository

    def report_line():
        return next(r for r in repository.rows(flow_id, [card_key]) if r["slot"] == "report")

    before = report_line()
    context = basis_of(worker_client, flow_id, card_key)["context"]

    retried = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/retry",
                                 json={"request_id": "retry-request-0003", "expected_context": context})

    assert retried.status_code == 200, retried.text
    after = report_line()
    assert before["owned"] and after["owned"] and after["doc_id"] != before["doc_id"]
    old = document_access.document(before["doc_id"])
    assert old["superseded_by"] == after["doc_id"]
    assert not document_access.is_alive(old, flow_id)
    assert document_access.is_alive(document_access.document(after["doc_id"]), flow_id)


def test_discard_of_a_card_in_a_running_flow_can_be_taken_back(worker_client, flow_id, card_key, started):
    discarded = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/discard", json={"reason": "not needed"})
    restored = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/discard")

    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["node_key"] == card_key and discarded.json()["discarded"] is True
    assert discarded.json()["discard_reason"] == "not needed"
    assert restored.status_code == 200, restored.text
    assert restored.json()["discarded"] is False


def test_restart_is_refused_on_a_stale_context_and_on_a_card_without_instruction(worker_client, flow_id, card_key, started):
    stale = worker_client.post(f"/api/v2/chat/flows/{flow_id}/restart", json={
        "request_id": "restart-request-0002", "expected_context": {**basis_of(worker_client, flow_id)["context"], "run_id": "old"}})
    context = basis_of(worker_client, flow_id)["context"]

    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/restart",
                                  json={"request_id": "restart-request-0001", "expected_context": context})

    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "recovery_context_changed"
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "chat_run_instruction_missing"
    assert response.json()["error"]["params"]["node_keys"]


def test_restart_with_the_instructions_written_stops_the_run_and_starts_a_new_one(client, worker_client, worktree_flow, flow_id,
                                                                                card_key, started):
    interaction_chat.write_instruction(worktree_flow, card_key)
    context = basis_of(worker_client, flow_id)["context"]

    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/restart",
                                  json={"request_id": "restart-request-0001", "expected_context": context})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["created"] is True and body["pending"] is False, body
    assert body["previous_run_id"] == started["run"]["run_id"] and body["new_run_id"] != body["previous_run_id"], body
    assert body["run"]["run_id"] == body["new_run_id"] and "followup" in body
    current = client.get(f"/api/v1/flows/{flow_id}/runs/current")
    assert current.status_code == 200 and current.json()["run"]["run_id"] == body["new_run_id"], current.text
    again = worker_client.post(f"/api/v2/chat/flows/{flow_id}/restart",
                               json={"request_id": "restart-request-0001", "expected_context": context})
    assert again.status_code == 200 and again.json()["new_run_id"] == body["new_run_id"], again.text
