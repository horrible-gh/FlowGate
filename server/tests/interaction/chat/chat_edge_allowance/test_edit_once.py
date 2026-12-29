"""[Allow this time]: a press on a blocked answer lets the one call it starts do what the level high refused, and
an edit-once whose refused call changed nothing goes on in it."""
import pytest

from testkit import wait
from testkit.seed import flow_workflow
from testkit.seed.chat_edge_allowance import run_id_of, state

WRITE = {"path": "made.txt", "content": "x\n"}


def access_of(token_id: str) -> str:
    from flowgate.account.identity.repository import tokens

    return tokens.get_by_id(token_id)["source_access"]


@pytest.mark.parametrize("around, picked, access", [
    (None, None, "read_write"), ("around.txt", None, "read"), (None, "read_only", "read")])
def test_an_edit_once_that_changed_nothing_goes_on_in_the_allowed_call(
        client, ai_executor, blocked_run, start, worktree_flow, around, picked, access):
    allowance = blocked_run("edit_once", around)
    if picked:
        scope = {"project_id": worktree_flow["project_id"], "group_id": worktree_flow["group_id"]}
        assert client.patch("/api/v1/me/chat-settings", params=scope, json={"source_access_mode": picked}).status_code == 200
    calls = len(ai_executor.calls)

    run_id_of(start(allowance))

    wait.until(lambda: len(ai_executor.calls) > calls, timeout=10, message="no provider call")
    assert access_of(ai_executor.calls[-1]["run"]["token_id"]) == access
    wait.until(lambda: state(allowance) == "used", timeout=10, message="the allowed call did not end")


def test_a_patch_that_failed_before_the_refusal_keeps_the_edit_once(
        ai_executor, blocked_run, start, worktree_flow, admin_user):
    _, design = [flow_workflow.filed_document(worktree_flow, admin_user, type_code=kind, doc_review_status="approved")
                 for kind in ("NR", "D")]

    def first(worker):
        failed = worker.post("/api/v1/remote/patch", json={
            "path": "README.md", "old_string": "not in the file", "new_string": "x"})
        assert failed.status_code == 404, failed.text
        flow_workflow.set_review_status(design, "rejected")

    allowance = blocked_run("edit_once", first=first)
    calls = len(ai_executor.calls)

    run_id_of(start(allowance))

    wait.until(lambda: len(ai_executor.calls) > calls, timeout=10, message="no provider call")
    assert access_of(ai_executor.calls[-1]["run"]["token_id"]) == "read_write"
    wait.until(lambda: state(allowance) == "used", timeout=10, message="the allowed call did not end")


@pytest.mark.parametrize("ending", ["spawn_failed", "cancelled"])
def test_an_edit_once_whose_allowed_call_never_started_edits_in_the_next_one(
        client, api_client, ai_executor, blocked_run, start, stop_when_held, ending):
    allowance = blocked_run("edit_once")
    if ending == "cancelled":
        calls = len(ai_executor.calls)
        stop_when_held()
        stopped = start(allowance)
        assert (stopped.status_code, stopped.json()["code"], len(ai_executor.calls)) == (409, "start_cancelled", calls)
    else:
        ai_executor.answer("spawn_failed", "no command")
        run_id = run_id_of(start(allowance))
        wait.until(lambda: client.get(f"/api/v1/ai-invoke/{run_id}").json()["status"] == "finished", timeout=10,
                   message="the failed call did not end")
    assert state(allowance) == "ready"
    calls = len(ai_executor.calls)

    ai_executor.hold()
    run_id_of(start(allowance))
    wait.until(lambda: len(ai_executor.calls) > calls, timeout=10, message="no provider call")
    written = api_client(token=ai_executor.calls[-1]["run"]["raw_token"]).post("/api/v1/remote/write", json=WRITE)
    ai_executor.release()

    assert (written.status_code, state(allowance)) == (200, "used"), written.text
