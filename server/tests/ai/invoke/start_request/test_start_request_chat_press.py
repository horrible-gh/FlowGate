"""POST /ai-invoke/start with ``client_request_id``: one chat press is one run, however often it is sent."""
from fastapi import HTTPException

from flowgate.interaction.chat.runtime import start_requests
from testkit.fakes.ai_start_request import scene, start_engine  # noqa: F401  (fixtures)

LOGGER = "flowgate.ai.invoke.routes"


def test_press_sent_again_answers_with_its_run(client, scene, provider, provider_process):  # noqa: F811
    provider_process.runs_until_cancelled()
    request = scene.request("chat", client_request_id="press-again")

    first = client.post("/api/v1/ai-invoke/start", json=request)
    again = client.post("/api/v1/ai-invoke/start", json=request)

    assert first.status_code == 200 and "replayed" not in first.json(), first.json()
    assert again.status_code == 200 and again.json() == {
        "ok": True, "run_id": first.json()["run_id"], "status": "running", "replayed": True, "mode": "single",
        "project_id": request["project"], "group_id": scene.flow["group_id"], "action_scope": "chat",
        "doc_ref": request["doc_ref"]}


def test_only_a_new_press_starts_another_run(client, scene, start_engine):  # noqa: F811
    """The played run is not in the server's memory, so the press sent again is answered without a status."""
    answers = [client.post("/api/v1/ai-invoke/start", json=scene.request("chat", client_request_id=press)).json()
               for press in ("press-one", "press-one", "press-two")]

    assert (answers[1]["run_id"], answers[1]["status"], answers[1]["replayed"]) == (answers[0]["run_id"], None, True)
    assert "replayed" not in answers[0] and "replayed" not in answers[2]
    assert len(start_engine.calls) == 2


def test_press_sent_again_after_a_failed_start_starts_a_run(client, scene, start_engine):  # noqa: F811
    failures = [(HTTPException(status_code=409, detail={"code": "run_in_progress", "message": "busy"}), 409),
                (LookupError("gone"), 404), (ValueError("bad"), 409), (RuntimeError("boom"), 500)]
    for number, (error, status) in enumerate(failures):
        request = scene.request("chat", client_request_id=f"press-failed-{number}")
        start_engine.fails(error)
        assert client.post("/api/v1/ai-invoke/start", json=request).status_code == status

        start_engine.admits()
        again = client.post("/api/v1/ai-invoke/start", json=request)

        assert again.status_code == 200 and "replayed" not in again.json(), again.json()

    start_engine.calls.clear()
    request = scene.request("chat", client_request_id="press-without-a-run")
    start_engine.admits(run_id="")
    assert client.post("/api/v1/ai-invoke/start", json=request).status_code == 200

    start_engine.admits()
    again = client.post("/api/v1/ai-invoke/start", json=request)

    assert "replayed" not in again.json() and len(start_engine.calls) == 2


def test_press_still_being_admitted_is_answered_pending(client, scene, admin_user, start_engine):  # noqa: F811
    request = scene.request("chat", client_request_id="press-pending")
    start_requests.claim(admin_user["user_id"], request["doc_ref"], request["client_request_id"])

    response = client.post("/api/v1/ai-invoke/start", json=request)

    assert response.status_code == 409 and response.json() == {
        "code": "start_pending", "message": "This AI call is still starting; ask again shortly."}
    assert start_engine.calls == []


def test_press_stopped_while_its_run_is_admitted_cancels_the_run(client, scene, admin_user,  # noqa: F811
                                                                start_engine, caplog):  # noqa: F811
    """The answer is the same when the cancel fails; that is only logged."""
    warned = [("WARNING", "chat start: cancel after admission failed run_id=aiv2_not_cancelled")]
    for run_id, error, warnings in (("aiv2_cancelled", None, []),
                                    ("aiv2_not_cancelled", RuntimeError("no process"), warned)):
        request = scene.request("chat", client_request_id=f"press-{run_id}")
        start_engine.cancel_error = error
        start_engine.admits(run_id).meanwhile(lambda sent=request: start_requests.cancel(
            admin_user["user_id"], sent["doc_ref"], sent["client_request_id"]))

        response = client.post("/api/v1/ai-invoke/start", json=request)

        assert response.status_code == 200 and response.json() == {
            "ok": True, "run_id": run_id, "status": "cancelling", "start_cancelled": True}
        assert start_engine.cancelled[-1] == run_id
        assert [(record.levelname, record.getMessage()) for record in caplog.records
                if record.name == LOGGER] == warnings


def test_press_stopped_while_its_start_fails_starts_nothing_later(client, scene, admin_user,  # noqa: F811
                                                                  start_engine):  # noqa: F811
    request = scene.request("chat", client_request_id="press-stopped-failed")
    start_engine.fails(LookupError("gone")).meanwhile(lambda: start_requests.cancel(
        admin_user["user_id"], request["doc_ref"], request["client_request_id"]))
    assert client.post("/api/v1/ai-invoke/start", json=request).status_code == 404

    start_engine.admits()
    again = client.post("/api/v1/ai-invoke/start", json=request)

    assert again.status_code == 409 and again.json() == {
        "code": "start_cancelled", "message": "This AI call was stopped before it started."}
    assert len(start_engine.calls) == 1 and start_engine.cancelled == []
