"""POST /ai-invoke/start: every scope the route allows starts a run whose token has the scope's own grant, and the
start is handed every value of the request."""
from flowgate.ai.invoke import routes_support
from testkit.fakes.ai_start_request import scene, start_engine  # noqa: F401  (fixtures)
from testkit.seed import flow_workflow

TOKEN_SCOPES = {
    "new": "new",
    "edit": "edit",
    "workflow_decide": "workflow_decide",
    "chat": "chat",
    "rework": "edit",
    "vr_correction": "edit",
    "next_step_message": "new",
    "design_handoff": "new",
    "review": "review",
    "failure_origin_review": "failure_origin_review",
    "resolve_conflict": "resolve_conflict",
    "workflow_sequence_edit": "workflow_sequence_edit",
    "test_run": "test_run",
    "resolve_base_dirty": "resolve_base_dirty",
}
NEEDS_GIT = ("resolve_conflict", "resolve_base_dirty")
ENGLISH = {"X-Locale": "en"}
API_BASE = "http://testserver/flowgate/api/v1"
BUILDERS = ("mention_builder", "issue_builder")
# What a start is handed for the values its request does not name.
UNNAMED = {
    **dict.fromkeys((
        "continuation_target_seq", "continuation_instruction_mode", "continuation_locale", "provider_id",
        "requested_ai_group_id", "provider_pinned", "continuation_reworker_provider_id", "merge_id",
        "continuation_provider_overrides", "continuation_default_note", "continuation_note_overrides",
        "continuation_step_timeout_sec", "continuation_restart_max_attempts", "continuation_review_count_overrides",
        "continuation_reviewer_overrides", "graph_exec_id", "document_review_loop", "review_intent",
        "capability_warning_ack", "client_provider_origin", "client_device", "client_source_access_mode")),
    "mode": "single", "continuation_review_mode": False, "continuation_auto_approve_item_seqs": [],
}


def shown(answer):
    assert answer["ok"] is True and answer["run_id"] and "raw_token" not in answer and "token" not in answer
    return {name: answer[name] for name in ("status", "mode", "action_scope", "group_id", "doc_ref")}


def without_builders(call):
    return {name: value for name, value in call.items() if name not in BUILDERS}


def test_start_of_each_flow_scope_admits_a_run_with_the_scopes_token(client, scene, admin_user, provider,  # noqa: F811
                                                                     provider_process):
    scopes = [scope for scope in TOKEN_SCOPES if scope not in NEEDS_GIT]
    answers, tokens, expected = {}, {}, {}
    for scope in scopes:
        place = scene.beside()
        request = place.request(scope)
        answer, token = place.start(client, provider_process, request)
        answers[scope] = shown(answer)
        tokens[scope] = (token["action_scope"], token["doc_ref"], token["issued_to"])
        expected[scope] = {"status": "running", "mode": "single", "action_scope": TOKEN_SCOPES[scope],
                           "group_id": place.flow["group_id"], "doc_ref": request["doc_ref"]}

    assert answers == expected
    assert tokens == {scope: (TOKEN_SCOPES[scope], expected[scope]["doc_ref"], admin_user["user_id"])
                      for scope in scopes}
    assert set(provider_process.provider_ids) == {provider["id"]}


def test_start_on_a_merge_conflict_admits_a_run_bound_to_the_merge(client, scene, admin_user, provider,  # noqa: F811
                                                                   provider_process):
    """The merge keeps what the server needs to go on with the person's resolve when this run leaves conflicts."""
    request = scene.request("resolve_conflict", provider_id=provider["id"], messages=["Keep both lines."])

    answer, token = scene.start(client, provider_process, request, headers=ENGLISH)

    assert shown(answer) == {"status": "running", "mode": "single", "action_scope": "resolve_conflict",
                             "group_id": scene.flow["group_id"], "doc_ref": ""}
    assert (token["action_scope"], token["merge_id"]) == ("resolve_conflict", request["merge_id"])
    kept = scene.merge_context(request["merge_id"])["resolver_continue"]
    assert {name: kept[name] for name in ("run_id", "provider_id", "user_id", "locale", "messages", "stalls",
                                          "api_base_url")} == {
        "run_id": answer["run_id"], "provider_id": provider["id"], "user_id": admin_user["user_id"], "locale": "en",
        "messages": ["Keep both lines."], "stalls": 0, "api_base_url": API_BASE}


def test_start_on_a_conflict_records_the_automatic_choice_before_its_run(client, scene, start_engine):  # noqa: F811
    merge_id, recorded = scene.finalize_merge(), []
    for choice in ({"auto": True}, {"auto": False}, {"auto": True}, {}):
        start_engine.meanwhile(lambda: recorded.append(scene.merge_context(merge_id)["auto_authority"]))
        request = scene.request("edit", action_scope="resolve_conflict", doc_ref=None, merge_id=merge_id, **choice)
        assert client.post("/api/v1/ai-invoke/start", json=request).status_code == 200

    assert recorded == [True, False, True, False]


def test_start_on_base_changes_admits_a_run_of_the_project(client, scene, provider, provider_process):  # noqa: F811
    answer, token = scene.start(client, provider_process, scene.request("resolve_base_dirty"))

    assert shown(answer) == {"status": "running", "mode": "single", "action_scope": "resolve_base_dirty",
                             "group_id": None, "doc_ref": ""}
    assert answer["docs_target"] == 0
    assert (token["action_scope"], token["group_id"]) == ("resolve_base_dirty", None)


def test_single_start_is_handed_every_value_of_its_request(client, scene, admin_user, provider,  # noqa: F811
                                                           start_engine):  # noqa: F811
    base_changes = scene.request("resolve_base_dirty", continuation_step_timeout_sec=1800)
    chat = {"provider_id": provider["id"], "provider_pinned": True, "capability_warning_ack": True,
            "client_provider_origin": "user_pick", "client_device": "mobile", "client_source_access_mode": "read_only",
            "continuation_step_timeout_sec": 3600, "continuation_restart_max_attempts": 1}
    loop = scene.review_loop(provider, scope="rework", status="rejected")
    loop["document_review_loop"]["rework_message"] = "Keep the table."
    merge_id = scene.finalize_merge()
    # Each request, the values handed over beside the common ones, and whether the scope issues its own token.
    starts = [
        (scene.request("chat", client_request_id="press-values", **chat), chat, False),
        (scene.request("review", review_intent="rerun"), {"review_intent": "rerun"}, True),
        (loop, {"action_scope": "edit", "document_review_loop": loop["document_review_loop"]}, True),
        (scene.request("edit", action_scope="resolve_conflict", doc_ref=None, merge_id=merge_id),
         {"doc_ref": "", "merge_id": merge_id}, False),
        (base_changes, {"doc_ref": scene.project["project_id"], "continuation_step_timeout_sec": 1800}, False),
    ]

    for request, _handed, _issues in starts:
        response = client.post("/api/v1/ai-invoke/start", json=request, headers=ENGLISH)
        assert response.status_code == 200, response.json()

    common = {**UNNAMED, "project_id": scene.project["project_id"], "module": scene.flow.get("module") or "none",
              "group_id": scene.flow["group_id"], "issued_to": admin_user["user_id"], "api_base_url": API_BASE}
    assert [without_builders(call) for call in start_engine.calls] == [
        {**common, "doc_ref": request["doc_ref"], "action_scope": request["action_scope"], **handed}
        for request, handed, _issues in starts]
    assert [(callable(call["mention_builder"]), callable(call["issue_builder"])) for call in start_engine.calls] == [
        (True, issues) for _request, _handed, issues in starts]


def test_continuous_start_is_handed_every_value_of_its_request(client, scene, admin_user, provider,  # noqa: F811
                                                               start_engine):  # noqa: F811
    """The steps are an instruction (1) and its report (2). A start of the steps first looks for an instruction that
    waits for its review, with the same choices; a question phase and an undecided workflow do not."""
    ai = provider["id"]
    assert flow_workflow.decide(client, scene.root, ("N",)).status_code == 201
    group = client.post("/api/v1/ai-groups", json={"name": "Reviewers"}).json()
    steps = {
        "doc_ref": scene.root["doc_id"], "mode": "continuous", "continuation_target_seq": 2,
        "continuation_instruction_mode": "ai_direct", "continuation_auto_approve_item_seqs": [1],
        "provider_id": ai, "provider_pinned": True, "continuation_reworker_provider_id": ai,
        "requested_ai_group_id": group.get("ai_group_id") or group.get("group", {}).get("ai_group_id"),
        "continuation_provider_overrides": {"2": ai}, "continuation_default_note": "Keep it short.",
        "continuation_note_overrides": {"2": "List the files."}, "continuation_step_timeout_sec": 3600,
        "continuation_restart_max_attempts": 2, "continuation_review_count_overrides": {"2": 1},
        "continuation_reviewer_overrides": {"2": ai}}
    undecided = {"doc_ref": scene.root["doc_id"], "mode": "continuous", "continuation_target_seq": -1,
                 "continuation_instruction_mode": "auto_approved", "continuation_reviewer_overrides": {"*": ai}}
    starts = [("new", steps), ("new", {**steps, "continuation_review_mode": True}), ("workflow_decide", undecided)]

    for scope, fields in starts:
        response = client.post("/api/v1/ai-invoke/start", json=scene.request(scope, **fields), headers=ENGLISH)
        assert response.status_code == 200, response.json()

    common = {"project_id": scene.project["project_id"], "group_id": scene.flow["group_id"],
              "issued_to": admin_user["user_id"], "api_base_url": API_BASE}
    assert [without_builders(call) for call in start_engine.calls] == [
        {**UNNAMED, **common, "module": scene.flow.get("module") or "none", "action_scope": scope,
         "continuation_locale": "en", **fields} for scope, fields in starts]
    assert [callable(call["issue_builder"]) for call in start_engine.calls] == [True, False, True]
    assert start_engine.review_calls == [{
        **common, "doc_ref": steps["doc_ref"], "locale": "en", "target_seq": 2, "instruction_mode": "ai_direct",
        "auto_approve_item_seqs": [1], "review_count_overrides": {"2": 1}, "reviewer_overrides": {"2": ai},
        "provider_overrides": {"2": ai}, "base_provider_id": ai, "provider_pinned": True,
        "note_overrides": {"2": "List the files."}, "default_note": "Keep it short.", "step_timeout_sec": 3600,
        "restart_max_attempts": 2}]


def test_every_allowed_scope_is_listed_here():
    assert sorted(routes_support._ALLOWED_SCOPES) == sorted(TOKEN_SCOPES)
