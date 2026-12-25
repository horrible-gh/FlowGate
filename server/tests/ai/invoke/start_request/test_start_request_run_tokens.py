"""POST /ai-invoke/start: the token of every start that issues its own names the run it was issued for."""
from testkit.fakes.ai_start_request import scene, start_engine  # noqa: F401  (fixtures)

OWN_TOKEN_SCOPES = ("review", "failure_origin_review", "workflow_decide", "workflow_sequence_edit", "test_run")
FIRST_STAGE = {"pending_review": "review", "rejected": "edit"}


def test_token_of_each_scope_with_its_own_issuer_names_its_run(client, scene, provider,  # noqa: F811
                                                               provider_process):
    named, runs = {}, {}
    for scope in OWN_TOKEN_SCOPES:
        place = scene.beside()
        answer, token = place.start(client, provider_process, place.request(scope))
        named[scope], runs[scope] = (token["ai_run_id"], token["action_scope"]), (answer["run_id"], scope)

    assert named == runs


def test_token_of_a_continuous_first_step_names_its_run(client, scene, provider, provider_process):  # noqa: F811
    answer, token = scene.start(client, provider_process, scene.chain())

    assert (token["ai_run_id"], token["action_scope"]) == (answer["run_id"], "new")
    assert token["continuation_target_seq"] == 2


def test_first_token_of_a_review_loop_fits_its_stage_and_names_its_run(client, scene, provider,  # noqa: F811
                                                                       provider_process):
    named, runs = {}, {}
    for scope in ("review", "rework"):
        for status, first_stage in FIRST_STAGE.items():
            place = scene.beside()
            request = place.review_loop(provider, scope=scope, status=status)
            answer, token = place.start(client, provider_process, request)
            named[scope, status] = (token["ai_run_id"], token["action_scope"])
            runs[scope, status] = (answer["run_id"], first_stage)

    assert named == runs


def test_stage_of_one_review_start_does_not_reach_the_next(client, scene, provider, start_engine):  # noqa: F811
    for request in (scene.review_loop(provider, status="rejected"), scene.request("review")):
        assert client.post("/api/v1/ai-invoke/start", json=request).status_code == 200
    first, second = (call["issue_builder"] for call in start_engine.calls)

    first.loop_stage = "rework"

    assert getattr(second, "loop_stage", None) is None
