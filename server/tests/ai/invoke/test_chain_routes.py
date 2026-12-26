"""Group-keyed control of a paused chain (resume, release) and the stop of a chat press wherever it is."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from testkit import seed, wait
from testkit.seed import ai_invoke as invoke_seed, flow_card

START = "/api/v1/ai-invoke/start"


@pytest.fixture
def worker(project):
    """A project member who may run AI but did not pause the chain."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


@pytest.fixture
def conversation(flow, admin_user):
    """A conversation (CH document) of the Flow: what a chat press calls AI on."""
    return seed.conversations.create_conversation(flow, admin_user)


def test_release_of_a_paused_chain_removes_it_once(client, flow, document, admin_user):
    invoke_seed.pause_chain(document, admin_user)

    first = client.delete(f"/api/v1/ai-invoke/paused/{flow['group_id']}")
    again = client.delete(f"/api/v1/ai-invoke/paused/{flow['group_id']}")

    assert first.status_code == 200
    assert first.json() == {"ok": True, "group_id": flow["group_id"], "released": True, "already_released": False}
    assert again.status_code == 200 and again.json()["already_released"] is True
    assert client.get("/api/v1/ai-invoke/active-all").json()["paused"] == []


def test_paused_chain_is_listed_for_the_user_who_paused_it(client, flow, document, admin_user):
    invoke_seed.pause_chain(document, admin_user)

    response = client.get("/api/v1/ai-invoke/active-all")

    assert response.status_code == 200
    assert [row["group_id"] for row in response.json()["paused"]] == [flow["group_id"]]


def test_release_by_another_member_is_refused(api_client, flow, document, admin_user, worker):
    invoke_seed.pause_chain(document, admin_user)

    response = api_client(worker).delete(f"/api/v1/ai-invoke/paused/{flow['group_id']}")

    assert response.status_code == 403 and response.json()["code"] == "paused_chain_forbidden"


def test_release_while_a_lease_is_held_is_refused(client, flow, document, admin_user):
    invoke_seed.pause_chain(document, admin_user)
    invoke_seed.hold_lease(flow, admin_user)

    response = client.delete(f"/api/v1/ai-invoke/paused/{flow['group_id']}")

    assert response.status_code == 409 and response.json()["code"] == "group_lease_active"


def test_release_while_a_run_is_live_is_refused(client, body, flow, document, admin_user, provider, provider_process):
    invoke_seed.pause_chain(document, admin_user)
    provider_process.runs_until_cancelled()
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    wait.until(lambda: provider_process.calls, timeout=10)

    response = client.delete(f"/api/v1/ai-invoke/paused/{flow['group_id']}")

    assert response.status_code == 409 and response.json()["code"] == "run_already_active"


def test_release_refuses_unknown_flows_and_readers(api_client, client, flow, viewer):
    bad = client.delete("/api/v1/ai-invoke/paused/bad")
    refused = api_client(viewer).delete(f"/api/v1/ai-invoke/paused/{flow['group_id']}")
    unknown = client.delete("/api/v1/ai-invoke/paused/nosuchproject.none.0001")

    assert bad.status_code == 404 and unknown.status_code == 404
    assert refused.status_code == 403 and refused.json()["code"] == "permission_denied"


def test_resume_without_a_paused_chain_is_a_conflict(client, flow):
    response = client.post("/api/v1/ai-invoke/resume", json={"group_id": flow["group_id"]})

    assert response.status_code == 409 and response.json()["code"] == "resume_conflict"


def test_resume_by_another_member_is_refused(api_client, flow, document, admin_user, worker):
    invoke_seed.pause_chain(document, admin_user)

    response = api_client(worker).post("/api/v1/ai-invoke/resume", json={"group_id": flow["group_id"]})

    assert response.status_code == 403 and response.json()["code"] == "paused_chain_forbidden"


def test_resume_without_a_decided_sequence_is_refused_and_keeps_the_pause(client, flow, document, admin_user,
                                                                          provider, provider_process):
    invoke_seed.pause_chain(document, admin_user)

    response = client.post("/api/v1/ai-invoke/resume", json={"group_id": flow["group_id"]})

    assert response.status_code == 422 and response.json()["code"] == "sequence_unavailable"
    assert provider_process.calls == []
    assert [row["group_id"] for row in client.get("/api/v1/ai-invoke/active-all").json()["paused"]] == [
        flow["group_id"]]


def test_resume_while_a_run_is_live_is_refused(client, body, flow, document, admin_user, provider, provider_process):
    invoke_seed.pause_chain(document, admin_user)
    provider_process.runs_until_cancelled()
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    wait.until(lambda: provider_process.calls, timeout=10)

    response = client.post("/api/v1/ai-invoke/resume", json={"group_id": flow["group_id"]})

    assert response.status_code == 409 and response.json()["code"] == "run_already_active"


def test_resume_refuses_bad_ids_readers_and_unknown_projects(api_client, client, flow, viewer):
    bad = client.post("/api/v1/ai-invoke/resume", json={})
    refused = api_client(viewer).post("/api/v1/ai-invoke/resume", json={"group_id": flow["group_id"]})
    unknown = client.post("/api/v1/ai-invoke/resume", json={"group_id": "nosuchproject.none.0001"})

    assert bad.status_code == 422 and bad.json()["code"] == "validation_failed"
    assert refused.status_code == 403 and refused.json()["code"] == "permission_denied"
    assert unknown.status_code == 404
    assert api_client().post("/api/v1/ai-invoke/resume", json={"group_id": flow["group_id"]}).status_code == 401


def test_chat_press_stopped_before_it_started_is_never_started(client, body, document, provider, provider_process):
    stop = client.post("/api/v1/ai-invoke/start/cancel",
                       json={"doc_ref": document["doc_id"], "client_request_id": "press-stop-1"})

    start = client.post(START, json=body(action_scope="chat", client_request_id="press-stop-1"))

    assert stop.status_code == 200 and stop.json() == {"ok": True, "run_id": None, "state": "cancelled"}
    assert start.status_code == 409 and start.json()["code"] == "start_cancelled"
    assert provider_process.calls == []


def test_chat_press_stopped_while_it_is_admitted_cancels_its_run(client, body, conversation, provider,
                                                                 provider_process, chat_press_hold, finished):
    provider_process.runs_until_cancelled()
    press = body(action_scope="chat", doc_ref=conversation["doc_id"], client_request_id="press-stop-2")
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, START, json=press)
        wait.until(chat_press_hold.reached.is_set, timeout=10, message="the chat press was never admitted")
        stop = client.post("/api/v1/ai-invoke/start/cancel",
                           json={"doc_ref": conversation["doc_id"], "client_request_id": "press-stop-2"})
        chat_press_hold.release.set()
        start = pending.result(timeout=20)

    assert stop.status_code == 200 and stop.json() == {"ok": True, "run_id": None, "state": "cancel_pending"}
    assert start.status_code == 200, start.json()
    assert start.json()["start_cancelled"] is True and start.json()["status"] == "cancelling"
    assert finished(start.json()["run_id"])["end_reason"] == "cancelled"


def test_chat_press_stopped_mid_admission_ends_at_the_next_check(client, body, conversation, flow, provider,
                                                                 provider_process, finished, stop_check_hold):
    """A stop during admission (here after the token is issued) ends it early and leaves nothing behind."""
    from flowgate.ai.invoke.repository import chat_ai_leases, group_ai_leases

    # before/after the worktree, after the first sync, token, then this one: before scratch
    hold = stop_check_hold.hold_at(5)
    payload = {"doc_ref": conversation["doc_id"], "client_request_id": "press-stop-mid"}
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, START, json=body(action_scope="chat", **payload))
        wait.until(hold.reached.is_set, timeout=10, message="admission never reached the check before scratch")
        stop = client.post("/api/v1/ai-invoke/start/cancel", json=payload)
        hold.release.set()
        start = pending.result(timeout=20)
    again = client.post(START, json=body(action_scope="chat", **payload))

    assert stop.json() == {"ok": True, "run_id": None, "state": "cancel_pending"}
    assert start.status_code == 409 and start.json()["code"] == "start_cancelled"
    assert len(hold.calls) == 5 and provider_process.calls == []
    assert group_ai_leases.get_active(flow["group_id"]) is None
    assert chat_ai_leases.get_active(conversation["doc_id"]) is None
    assert again.status_code == 409 and again.json()["code"] == "start_cancelled"
    fresh = client.post(START, json=body(action_scope="chat", doc_ref=conversation["doc_id"],
                                         client_request_id="press-after-mid"))
    assert fresh.status_code == 200, fresh.json()
    finished(fresh.json()["run_id"])


def test_an_edit_once_press_stopped_mid_admission_leaves_the_mode_read(client, body, conversation, flow, admin_user,
                                                                       provider, provider_process, stop_check_hold):
    """Its token had already taken the edit-once; undoing that token does not give the one time back to the button."""
    flow_card.chat_mode(admin_user, flow, "edit_once")
    hold = stop_check_hold.hold_at(5)
    payload = {"doc_ref": conversation["doc_id"], "client_request_id": "press-stop-once"}
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, START, json=body(action_scope="chat", **payload))
        wait.until(hold.reached.is_set, timeout=10, message="admission never reached the check before scratch")
        client.post("/api/v1/ai-invoke/start/cancel", json=payload)
        hold.release.set()
        start = pending.result(timeout=20)

    shown = client.get("/api/v1/me/chat-settings",
                       params={"project_id": flow["project_id"], "group_id": flow["group_id"]}).json()["settings"]
    assert start.status_code == 409 and start.json()["code"] == "start_cancelled"
    assert shown["source_access_mode"] == "read_only" and provider_process.calls == []


def test_chat_press_stopped_while_its_worktree_is_prepared_skips_the_first_sync(client, body, conversation, flow,
                                                                               admin_user, provider,
                                                                               provider_process,
                                                                               worktree_prepare_hold):
    """A stop that comes while the worktree is prepared ends admission before the first source sync runs."""
    from flowgate.ai.invoke.repository import chat_ai_leases, group_ai_leases
    from testkit.seed import flow_card

    flow_card.chat_mode(admin_user, flow, "edit")  # an edit chat prepares the worktree and syncs; a read chat skips both
    hold = worktree_prepare_hold
    payload = {"doc_ref": conversation["doc_id"], "client_request_id": "press-stop-tree"}
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, START, json=body(action_scope="chat", **payload))
        wait.until(hold.reached.is_set, timeout=10, message="admission never prepared the group worktree")
        stop = client.post("/api/v1/ai-invoke/start/cancel", json=payload)
        hold.release.set()
        start = pending.result(timeout=20)

    assert stop.json() == {"ok": True, "run_id": None, "state": "cancel_pending"}
    assert start.status_code == 409 and start.json()["code"] == "start_cancelled"
    assert hold.synced == [] and provider_process.calls == []
    assert group_ai_leases.get_active(flow["group_id"]) is None
    assert chat_ai_leases.get_active(conversation["doc_id"]) is None


def test_a_stop_seen_once_the_base_checkout_is_ready_ends_admission_before_the_provision_job(git_remote, store):
    """A stop seen once the shared base checkout is made ends admission with 409 start_cancelled before the
    Group's provision job runs; the next admission makes the worktree."""
    from fastapi import HTTPException
    from flowgate.ai.invoke.engine import admission_guards
    from testkit.seed import infra_git

    slot = infra_git.integrated_slot(git_remote("main"))
    args = (slot.project_id, infra_git.MODULE, slot.group_id, "main")
    with pytest.raises(HTTPException) as stopped:
        admission_guards._require_group_worktree(*args, should_stop=lambda: True)

    assert stopped.value.status_code == 409 and stopped.value.detail["code"] == "start_cancelled"
    assert (slot.base_root / ".git").is_dir() and not slot.path.exists()
    assert not (slot.ledger() or {}).get("provision_error")
    admission_guards._require_group_worktree(*args, should_stop=lambda: False)
    assert slot.ledger()["worktree_registered"] and slot.path.is_dir()


def test_a_stop_seen_inside_the_first_sync_ends_admission_with_start_cancelled_and_the_next_one_syncs(git_remote,
                                                                                                      store):
    """The sync's ``cancelled`` ends admission with 409 start_cancelled and leaves no marker; the next
    admission syncs."""
    from fastapi import HTTPException
    from flowgate.ai.invoke.engine import admission_guards
    from testkit.seed import infra_git

    slot = infra_git.provision(infra_git.integrated_slot(git_remote("main")))
    args = (slot.project_id, infra_git.MODULE, slot.group_id, "chat", "doc")
    with pytest.raises(HTTPException) as stopped:
        admission_guards._ensure_initial_source_sync(*args, should_stop=lambda: True)

    assert stopped.value.status_code == 409 and stopped.value.detail["code"] == "start_cancelled"
    assert not slot.ledger()["initial_source_sync_at"]
    admission_guards._ensure_initial_source_sync(*args)
    assert slot.ledger()["initial_source_sync_at"]


def test_chat_press_stopped_after_its_run_started_cancels_that_run(client, body, conversation, provider,
                                                                  provider_process, finished):
    provider_process.runs_until_cancelled()
    payload = {"doc_ref": conversation["doc_id"], "client_request_id": "press-stop-3"}
    started = client.post(START, json=body(action_scope="chat", **payload))
    assert started.status_code == 200, started.json()
    run_id = started.json()["run_id"]
    wait.until(lambda: provider_process.calls, timeout=10)

    stop = client.post("/api/v1/ai-invoke/start/cancel", json=payload)
    detail = finished(run_id)
    again = client.post("/api/v1/ai-invoke/start/cancel", json=payload)

    assert stop.status_code == 200 and stop.json() == {"ok": True, "run_id": run_id, "state": "cancelling"}
    assert detail["end_reason"] == "cancelled"
    assert again.status_code == 200 and again.json() == {"ok": True, "run_id": run_id, "state": "finished"}


@pytest.mark.parametrize("payload, loc", [
    ({"doc_ref": " ", "client_request_id": "press-stop-1"}, "doc_ref"),
    ({"client_request_id": "short"}, "client_request_id"),
])
def test_chat_press_stop_with_a_bad_field_is_refused(client, document, payload, loc):
    response = client.post("/api/v1/ai-invoke/start/cancel", json={"doc_ref": document["doc_id"], **payload})

    assert response.status_code == 422 and response.json()["errors"][0]["loc"] == loc


def test_chat_press_stop_refuses_readers_and_anonymous_callers(api_client, document, viewer):
    payload = {"doc_ref": document["doc_id"], "client_request_id": "press-stop-1"}

    refused = api_client(viewer).post("/api/v1/ai-invoke/start/cancel", json=payload)
    anonymous = api_client().post("/api/v1/ai-invoke/start/cancel", json=payload)

    assert refused.status_code == 403 and refused.json()["code"] == "permission_denied"
    assert anonymous.status_code == 401
