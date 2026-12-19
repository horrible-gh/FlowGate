"""POST /ai-invoke/start: admission of a run, its refusals and the prompt the worker receives."""
import pytest

from testkit import seed, wait
from testkit.seed import ai_invoke as invoke_seed



def test_start_admits_a_run_and_hands_the_prompt_to_the_provider(client, body, document, provider,
                                                                 provider_process, finished):
    response = client.post("/api/v1/ai-invoke/start", json=body())

    assert response.status_code == 200, response.json()
    started = response.json()
    assert started["ok"] is True and started["status"] == "running" and started["run_id"]
    assert started["doc_ref"] == document["doc_id"] and started["action_scope"] == "new"
    assert "raw_token" not in started and "token" not in started
    finished(started["run_id"])
    assert provider_process.provider_ids == [provider["id"]]
    assert document["doc_id"] in provider_process.prompts[0]


def test_start_without_a_session_is_refused(api_client, body, admin_user, document, provider):
    worker = seed.tokens.issue_worker_token(document, admin_user)

    anonymous = api_client().post("/api/v1/ai-invoke/start", json=body())
    by_token = api_client(token=worker["raw_token"]).post("/api/v1/ai-invoke/start", json=body())

    assert anonymous.status_code == 401
    assert by_token.status_code == 403 and by_token.json()["code"] == "user_session_required"


@pytest.mark.parametrize("member", ["outsider", "viewer"])
def test_start_by_a_user_without_run_permission_is_refused(api_client, body, provider, provider_process,
                                                           request, member):
    response = api_client(request.getfixturevalue(member)).post("/api/v1/ai-invoke/start", json=body())

    assert response.status_code == 403
    if member == "viewer":
        assert response.json()["code"] == "permission_denied"
    assert provider_process.calls == []


@pytest.mark.parametrize("fields, loc", [
    ({"mode": "parallel"}, "mode"),
    ({"action_scope": "delete"}, "action_scope"),
    ({"review_intent": "rerun"}, "review_intent"),
    ({"mode": "continuous"}, "continuation_target_seq"),
    ({"group": None}, "group"),
    ({"doc_ref": None}, "doc_ref"),
    ({"continuation_step_timeout_sec": 60}, "continuation_step_timeout_sec"),
    ({"client_request_id": "press-0001"}, "client_request_id"),
    ({"client_provider_origin": "user_pick"}, "client_provider_origin"),
    ({"action_scope": "work_plan_fill"}, "action_scope"),
    ({"action_scope": "work_plan_proposal"}, "action_scope"),
    ({"action_scope": "resolve_conflict"}, "merge_id"),
])
def test_start_with_an_invalid_field_is_refused(client, body, provider, provider_process, fields, loc):
    response = client.post("/api/v1/ai-invoke/start", json=body(**fields))

    assert response.status_code == 422
    answer = response.json()
    assert answer["code"] == "validation_failed"
    assert loc in [error["loc"] for error in answer["errors"]]
    assert provider_process.calls == []


def test_start_with_a_review_loop_outside_review_is_refused(client, body, provider):
    loop = {"review_count": 1, "reviewer_provider_id": provider["id"], "review_criteria": "document_type_default",
            "rework_provider_id": provider["id"], "rework_timeout_sec": 1800,
            "failure_restart_max_attempts": 0, "total_timeout_sec": 3600}

    response = client.post("/api/v1/ai-invoke/start", json=body(document_review_loop=loop))

    assert response.status_code == 422
    assert "document_review_loop" in [error["loc"] for error in response.json()["errors"]]


def test_start_reworker_choice_on_a_single_run_is_refused(client, body, provider):
    response = client.post("/api/v1/ai-invoke/start", json=body(continuation_reworker_provider_id=provider["id"]))

    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"] == "continuation_reworker_provider_id"


@pytest.mark.parametrize("fields", [
    {"project": "nosuchproject", "doc_ref": "nosuchproject.none.0001.0001-N"},
    {"doc_ref": "not a document"},
    {"project": "Bad Project!"},
])
def test_start_naming_no_real_project_or_document_is_not_found(client, body, provider, provider_process, fields):
    response = client.post("/api/v1/ai-invoke/start", json=body(**fields))

    assert response.status_code == 404
    assert provider_process.calls == []


def test_start_with_no_provider_registered_is_refused(client, body, storage_root, provider_process):
    response = client.post("/api/v1/ai-invoke/start", json=body())

    assert response.status_code == 409 and response.json()["code"] == "no_provider_registered"
    assert provider_process.calls == []


def test_start_with_an_unknown_provider_is_refused(client, body, provider, provider_process):
    response = client.post("/api/v1/ai-invoke/start", json=body(provider_id="no-such-provider"))

    assert response.status_code == 422 and response.json()["code"] == "provider_unavailable"
    assert provider_process.calls == []


def test_start_while_the_flow_has_a_live_run_is_refused(client, body, provider, provider_process):
    provider_process.runs_until_cancelled()
    first = client.post("/api/v1/ai-invoke/start", json=body())
    assert first.status_code == 200, first.json()
    wait.until(lambda: provider_process.calls, timeout=10)

    second = client.post("/api/v1/ai-invoke/start", json=body())

    assert second.status_code == 409
    assert second.json()["code"] == "run_in_progress" and second.json()["run_id"] == first.json()["run_id"]
    assert len(provider_process.calls) == 1


def test_start_while_a_lease_is_left_behind_is_refused(client, body, flow, admin_user, provider, provider_process):
    lease = invoke_seed.hold_lease(flow, admin_user)

    response = client.post("/api/v1/ai-invoke/start", json=body())

    assert response.status_code == 409
    assert response.json()["code"] == "run_in_progress" and response.json()["run_id"] == lease["run_id"]
    assert provider_process.calls == []


def test_base_change_resolution_without_changes_is_refused(client, project, provider, provider_process):
    response = client.post("/api/v1/ai-invoke/start", json={"project": project["project_id"], "action_scope": "resolve_base_dirty"})

    assert response.status_code == 409 and response.json()["code"] == "base_dirty_empty"
    assert provider_process.calls == []


def test_edit_prompt_carries_the_persons_messages(client, body, provider, provider_process, finished):
    response = client.post("/api/v1/ai-invoke/start", json=body(action_scope="edit", messages=["Keep the totals in cents."],
                                            continuation_restart_max_attempts=0))

    assert response.status_code == 200, response.json()
    finished(response.json()["run_id"])
    assert "Keep the totals in cents." in provider_process.prompts[0]


def test_rework_prompt_carries_the_rejection_reason(client, body, provider, provider_process, finished):
    response = client.post("/api/v1/ai-invoke/start", json=body(action_scope="rework", reject_reason="The tax rule is missing."))

    assert response.status_code == 200, response.json()
    finished(response.json()["run_id"])
    assert "The tax rule is missing." in provider_process.prompts[0]


def test_next_step_prompt_puts_the_messages_before_the_mention(client, body, document, provider, provider_process,
                                                              finished):
    response = client.post("/api/v1/ai-invoke/start", json=body(action_scope="next_step_message", messages=["Start with the API."]))

    assert response.status_code == 200, response.json()
    finished(response.json()["run_id"])
    prompt = provider_process.prompts[0]
    assert "Start with the API." in prompt
    assert prompt.index("Start with the API.") < prompt.index(document["doc_id"])
