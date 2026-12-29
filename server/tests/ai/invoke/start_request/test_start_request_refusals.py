"""POST /ai-invoke/start refused: input errors are answered together, later checks one at a time, nothing is left."""
import pytest

from testkit import seed
from testkit.fakes.ai_start_request import scene, start_engine  # noqa: F401  (fixtures)

NOT_A_PROVIDER = "no-such-provider"
CHAT_ONLY = "only available for action_scope=chat"
BAD_LOOP = {"review_count": 0, "reviewer_provider_id": " ", "review_criteria": "none", "rework_provider_id": "",
            "rework_timeout_sec": 1, "failure_restart_max_attempts": 99, "total_timeout_sec": 1}


def errors_of(response):
    assert response.status_code == 422, response.json()
    answer = response.json()
    assert answer["code"] == "validation_failed" and answer["message"] == answer["errors"][0]["msg"]
    return [(error["loc"], error["msg"]) for error in answer["errors"]]


def test_all_input_errors_of_a_request_are_answered_in_order(client, scene, provider, provider_process):  # noqa: F811
    request = scene.request(
        "delete", mode="parallel", group=None, doc_ref=None, review_intent="again", document_review_loop=BAD_LOOP,
        provider_id=provider["id"], continuation_reviewer_overrides={}, continuation_step_timeout_sec=1,
        continuation_restart_max_attempts=99, client_request_id="press-refused", client_provider_origin="guess",
        client_device="watch", client_source_access_mode="root", pending_message_seqs=[2])
    before = scene.holdings()

    errors = errors_of(client.post("/api/v1/ai-invoke/start", json=request))

    assert errors == [
        ("document_review_loop", "requires action_scope=review or rework"),
        ("document_review_loop", "requires mode=single"),
        ("doc_ref", "required for document_review_loop"),
        ("document_review_loop", "cannot be combined with continuation review overrides"),
        ("provider_id", "top-level provider selection is not allowed with document_review_loop"),
        ("document_review_loop.review_count", "must be one of [-1, 1, 2, 3]"),
        ("document_review_loop.review_criteria",
         "must be one of ['document_type_default', 'last_rejection_only']"),
        ("document_review_loop.rework_timeout_sec", "must be one of [1800, 3600, 7200]"),
        ("document_review_loop.failure_restart_max_attempts", "must be one of [-1, 0, 1, 2, 3]"),
        ("document_review_loop.total_timeout_sec", "must be one of [14400, 3600, 7200]"),
        ("document_review_loop", "both stage providers are required"),
        ("mode", "must be single or continuous"),
        ("action_scope", "must be one of new, edit, workflow_decide, chat, rework, vr_correction, next_step_message, "
                         "design_handoff, review, failure_origin_review, resolve_conflict, workflow_sequence_edit, "
                         "test_run, resolve_base_dirty"),
        ("review_intent", "must be normal or rerun"),
        ("review_intent", "rerun is only available for review"),
        ("continuation_step_timeout_sec", "must be between 1800 and 14400 seconds"),
        ("continuation_restart_max_attempts", "must be one of (-1, 0, 1, 2, 3)"),
        ("group", "required"),
        ("doc_ref", "required"),
        ("client_request_id", CHAT_ONLY),
        ("client_provider_origin", CHAT_ONLY),
        ("client_device", CHAT_ONLY),
        ("client_source_access_mode", CHAT_ONLY),
        ("pending_message_seqs", CHAT_ONLY),
    ]
    assert scene.holdings() == before and provider_process.calls == []


CONTINUOUS_ERRORS = {
    "chat": ({"action_scope": "chat", "client_request_id": "short", "client_provider_origin": "guess",
              "client_device": "watch", "client_source_access_mode": "root", "pending_message_seqs": [3, 0]}, [
        ("mode", "continuous mode is not available for this action_scope"),
        ("continuation_target_seq", "required for continuous mode"),
        ("client_request_id", "must be 8..200 letters, digits, '.', '_', ':' or '-'"),
        ("client_provider_origin", "must be one of default_fallback, last_answered, stored, user_pick"),
        ("client_device", "must be one of desktop, mobile"),
        ("client_source_access_mode", "must be one of edit, edit_once, execute, read_only"),
        ("pending_message_seqs", "must be at most 100 message numbers of 1 or more")]),
    "undecided": ({"action_scope": "workflow_decide", "continuation_target_seq": 2,
                   "continuation_review_count_overrides": {"x": 1}, "continuation_reviewer_overrides": {"1": "ai"}}, [
        ("continuation_target_seq", "must be -1 for a pre-decision run"),
        ("continuation_reviewer_overrides", "workflow_decide accepts only the default reviewer key")]),
    "review maps": ({"action_scope": "new", "continuation_target_seq": 2,
                     "continuation_review_count_overrides": {"1": 99}, "continuation_reviewer_overrides": {"1": ""}}, [
        ("continuation_review_count_overrides",
         "invalid_review_count_value:99 \u2014 must be one of -1, 0, 1, 2, 3"),
        ("continuation_reviewer_overrides", "invalid_reviewer_provider_id:''")]),
    "base changes": ({"action_scope": "resolve_base_dirty", "group": None, "doc_ref": None,
                      "continuation_target_seq": 1}, [
        ("mode", "continuous mode is not available for this action_scope"),
        ("mode", "resolve_base_dirty must be single")]),
    "conflict": ({"action_scope": "resolve_conflict", "doc_ref": None, "continuation_target_seq": 1}, [
        ("mode", "continuous mode is not available for this action_scope"),
        ("merge_id", "required for resolve_conflict"),
        ("mode", "resolve_conflict must be single")]),
}


def test_input_errors_of_continuous_requests_are_answered_together(client, scene, provider,  # noqa: F811
                                                                   provider_process):
    request = scene.request("new", mode="continuous")
    before = scene.holdings()

    answers = {name: errors_of(client.post("/api/v1/ai-invoke/start", json={**request, **fields}))
               for name, (fields, _errors) in CONTINUOUS_ERRORS.items()}

    assert answers == {name: errors for name, (_fields, errors) in CONTINUOUS_ERRORS.items()}
    assert scene.holdings() == before and provider_process.calls == []


def test_later_checks_answer_only_the_first_problem(client, api_client, scene, project, provider,  # noqa: F811
                                                    provider_process):
    viewer = seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])
    viewer_client = api_client(viewer)
    request = scene.chain(
        continuation_target_seq=9, continuation_reworker_provider_id=NOT_A_PROVIDER,
        requested_ai_group_id="no-such-group", continuation_auto_approve_item_seqs=[1],
        continuation_review_count_overrides={"8": 1}, continuation_reviewer_overrides={"1": NOT_A_PROVIDER})
    repairs = [
        ("continuation_reworker_provider_id", None, (422, "reworker_unavailable")),
        ("requested_ai_group_id", None, (404, "ai_group_not_found")),
        ("continuation_target_seq", 2, (422, "continuation_target_seq",
                                        "step 9 does not exist in this workflow sequence")),
        ("continuation_auto_approve_item_seqs", None, (422, "continuation_auto_approve_item_seqs",
                                                       "ineligible_auto_approve_item_seq:1")),
        ("continuation_review_count_overrides", None, (
            422, "continuation_review_count_overrides",
            "ineligible_review_item_seq:8 \u2014 this step has no worker output to review")),
        ("continuation_reviewer_overrides", None, (422, "reviewer_unavailable")),
    ]
    before = scene.holdings()
    refused = viewer_client.post("/api/v1/ai-invoke/start", json=request)
    assert (refused.status_code, refused.json()["code"]) == (403, "permission_denied")

    answers = []
    for field, repaired, _expected in repairs:
        response = client.post("/api/v1/ai-invoke/start", json=request)
        answer = response.json()
        errors = [value for error in answer.get("errors", []) for value in (error["loc"], error["msg"])]
        answers.append((response.status_code, *(errors or [answer["code"]])))
        request[field] = repaired

    assert answers == [expected for _field, _repaired, expected in repairs]
    assert scene.holdings() == before and provider_process.calls == []


def test_ai_group_start_needs_a_concrete_available_ai(client, scene, provider):  # noqa: F811
    group = client.post("/api/v1/ai-groups", json={"name": "Reviewers"}).json()
    request = scene.chain(requested_ai_group_id=group.get("ai_group_id") or group.get("group", {}).get("ai_group_id"))
    before = scene.holdings()

    without = client.post("/api/v1/ai-invoke/start", json=request)
    unknown = client.post("/api/v1/ai-invoke/start", json={
        **request, "provider_id": provider["id"], "continuation_provider_overrides": {"1": NOT_A_PROVIDER}})

    assert (without.status_code, without.json()["code"]) == (422, "ai_group_work_executor_required")
    assert (unknown.status_code, unknown.json()["code"]) == (422, "ai_group_provider_unavailable")
    assert scene.holdings() == before


def test_default_reviewer_of_an_undecided_run_must_be_available(client, scene, provider):  # noqa: F811
    request = scene.request("workflow_decide", mode="continuous", continuation_target_seq=-1,
                            continuation_reviewer_overrides={"*": NOT_A_PROVIDER})
    before = scene.holdings()

    response = client.post("/api/v1/ai-invoke/start", json=request)

    assert response.status_code == 422 and response.json() == {
        "code": "reviewer_unavailable", "message": "The selected reviewer is not enabled for this project.",
        "reviewer_provider_ids": [NOT_A_PROVIDER]}
    assert scene.holdings() == before


def test_base_changes_of_a_stopped_merge_are_refused(client, scene, provider):  # noqa: F811
    scene.merging_base()
    request = {"project": scene.project["project_id"], "action_scope": "resolve_base_dirty"}
    before = scene.holdings()

    response = client.post("/api/v1/ai-invoke/start", json=request)

    assert response.status_code == 409 and response.json() == {
        "code": "base_dirty_merge_in_progress",
        "message": "The base checkout is mid-merge; resolve the conflict instead."}
    assert scene.holdings() == before


def test_base_changes_without_a_document_are_refused_and_give_the_project_back(client, scene, provider,  # noqa: F811
                                                                               provider_process):
    """This refusal comes after the token was issued: the token is revoked, its folder stays."""
    request = scene.request("resolve_base_dirty", doc_ref=None, group=None)
    before, folders_before = scene.holdings(), scene.tokens_with_folder()

    answers = [client.post("/api/v1/ai-invoke/start", json=request) for _press in range(2)]

    assert [(answer.status_code, answer.json()["code"]) for answer in answers] == [(409, "mention_unavailable")] * 2
    after = scene.holdings()
    assert (after["project_lease"], after["group_lease"]) == (before["project_lease"], before["group_lease"])
    left = [token for token_id, token in scene.tokens_with_folder().items() if token_id not in folders_before]
    assert after["tokens"] - before["tokens"] == len(left) == 2
    assert [(token["action_scope"], bool(token["revoked_at"]), token["consumed_at"]) for token in left] == [
        ("resolve_base_dirty", True, None)] * 2
    assert provider_process.calls == []


def test_conflict_of_an_unknown_merge_is_refused(client, scene, start_engine):  # noqa: F811
    request = scene.request("edit", action_scope="resolve_conflict", merge_id=999)
    before = scene.holdings()

    response = client.post("/api/v1/ai-invoke/start", json=request)

    assert response.status_code == 404 and response.json() == {
        "code": "review_not_found", "message": "merge session 999 not found"}
    assert start_engine.calls == [] and scene.holdings() == before
