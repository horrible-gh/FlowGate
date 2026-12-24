"""POST /ai-invoke/start whose run could not be started: the answer, the execution told of it, the lease given back."""
from fastapi import HTTPException

from flowgate.account.identity.tokens.scratch import TokenScratchStorageUnsafe
from testkit.fakes.ai_start_request import recovery_hooks, scene, start_engine  # noqa: F401  (fixtures)

EXEC_ID = "exec-recovery"
TOLD = [(EXEC_ID, "RuntimeError", "explicit_review_start_failed")]
BUSY = {"code": "run_in_progress", "message": "An AI run is already in progress for this group.", "run_id": "aiv2_x"}
FAILURES = {
    "refused": (HTTPException(status_code=409, detail=BUSY), 409, BUSY),
    "refused without a code": (HTTPException(status_code=404, detail="doc_not_found"), 404,
                               {"code": "error", "message": "doc_not_found"}),
    "missing": (LookupError("doc_not_found:x"), 404,
                {"code": "workflow_decision_unavailable", "message": "doc_not_found:x"}),
    "unsafe storage": (TokenScratchStorageUnsafe("symlink"), 409, {
        "code": "token_scratch_storage_unsafe",
        "message": "The configured storage root is unsafe. Ask an administrator to correct it, then retry."}),
    "invalid": (ValueError("group_not_found:x"), 409,
                {"code": "workflow_decision_conflict", "message": "group_not_found:x"}),
    "defect": (RuntimeError("boom"), 500, None),
}
# A start that ends in one of these does not tell the execution made for it.
UNTOLD = ("invalid", "defect")


def answer_of(response):
    return response.status_code, None if response.status_code == 500 else response.json()


def test_failed_loop_start_tells_its_execution_only_of_expected_failures(client, scene, provider,  # noqa: F811
                                                                         start_engine, recovery_hooks):  # noqa: F811
    recovery_hooks.exec_id = EXEC_ID
    request = scene.review_loop(provider)
    answers, told = {}, {}
    for name, (error, _status, _body) in FAILURES.items():
        recovery_hooks.failed.clear()
        start_engine.fails(error)
        answers[name] = answer_of(client.post("/api/v1/ai-invoke/start", json=request))
        told[name] = list(recovery_hooks.failed)

    assert answers == {name: (status, body) for name, (_error, status, body) in FAILURES.items()}
    assert told == {name: [] if name in UNTOLD else TOLD for name in FAILURES}
    assert {call["graph_exec_id"] for call in start_engine.calls} == {EXEC_ID}


def test_failed_start_without_an_execution_tells_nobody(client, scene, provider, start_engine,  # noqa: F811
                                                        recovery_hooks):  # noqa: F811
    recovery_hooks.exec_id = EXEC_ID
    start_engine.fails(HTTPException(status_code=409, detail=BUSY))

    for request in (scene.request("review"), scene.review_loop(provider, scope="rework")):
        assert client.post("/api/v1/ai-invoke/start", json=request).status_code == 409

    assert recovery_hooks.failed == []
    assert [call["graph_exec_id"] for call in start_engine.calls] == [None, None]


def test_failed_base_change_start_gives_the_project_back(client, scene, start_engine):  # noqa: F811
    request = scene.request("resolve_base_dirty")
    held, answers, left = [], {}, {}
    for name, (error, _status, _body) in FAILURES.items():
        start_engine.fails(error).meanwhile(lambda: held.append(scene.project_lease()["state"]))
        answers[name] = answer_of(client.post("/api/v1/ai-invoke/start", json=request))
        left[name] = scene.project_lease()

    assert held == ["acquiring"] * len(FAILURES)
    assert answers == {name: (status, body) for name, (_error, status, body) in FAILURES.items()}
    assert left == dict.fromkeys(FAILURES)


def test_base_change_start_holds_the_project_for_its_run(client, scene, start_engine):  # noqa: F811
    request = scene.request("resolve_base_dirty")

    first = client.post("/api/v1/ai-invoke/start", json=request)
    second = client.post("/api/v1/ai-invoke/start", json=request)

    run_id = first.json()["run_id"]
    assert first.status_code == 200 and first.json() == {
        "ok": True, "run_id": run_id, "status": "running", "group_id": None, "doc_ref": "", "docs_target": 0}
    assert (scene.project_lease()["run_id"], scene.project_lease()["state"]) == (run_id, "active")
    assert second.status_code == 409 and second.json() == {
        "code": "base_dirty_run_in_progress", "message": "A base-dirty AI run is already active for this project.",
        "run_id": run_id}
    assert len(start_engine.calls) == 1


def test_base_change_start_that_lost_the_project_is_not_cancelled(client, scene, start_engine):  # noqa: F811
    """Without a run id the lease is given back. When another start took the project meanwhile, the route hands
    ``cancel_run`` arguments it does not take: the answer is a server error and the run goes on."""
    request = scene.request("resolve_base_dirty")
    start_engine.admits(run_id="")
    without_run = client.post("/api/v1/ai-invoke/start", json=request)
    given_back = scene.project_lease()

    start_engine.admits().meanwhile(lambda: scene.replace_project_lease("acquiring:other"))
    replaced = client.post("/api/v1/ai-invoke/start", json=request)

    assert without_run.status_code == 409 and without_run.json() == {
        "code": "run_lease_lost", "message": "Project run lease was lost."}
    assert given_back is None
    assert replaced.status_code == 500 and start_engine.cancelled == []
    assert scene.project_lease()["run_id"] == "acquiring:other"


def test_chain_that_starts_at_an_instruction_review_starts_no_first_step(client, scene, start_engine):  # noqa: F811
    started = {"ok": True, "run_id": "aiv2_review"}
    request, answers = scene.chain(), []
    for start_engine.review_start in (started, HTTPException(status_code=409, detail=BUSY), ValueError("head_moved")):
        answers.append(answer_of(client.post("/api/v1/ai-invoke/start", json=request)))

    assert answers == [(200, started), (409, BUSY),
                       (409, {"code": "workflow_decision_conflict", "message": "head_moved"})]
    assert start_engine.calls == []
