"""A chat at the level high with a refused source change, the press on its answer and the start it makes."""
import itertools

import pytest

from testkit.seed import chat_edge, flow_workflow, workspace_conversation

WRITE = {"path": "made.txt", "content": "x\n"}
_requests = itertools.count(1)


@pytest.fixture
def talk(worktree_flow, worktree_chat, admin_user):
    """The chat of a Flow without investigation and design, whose first message asks for work; its user is at high."""
    flow_workflow.filed_document(worktree_flow, admin_user, type_code="R")
    workspace_conversation.add_user_turn(worktree_chat, admin_user, "Fix the save button.")
    chat_edge.pick(admin_user, "high")
    return worktree_chat


@pytest.fixture
def blocked(api_client, talk, admin_user):
    """The number of an answer whose edit-mode call was refused a source change."""
    issued = chat_edge.issue(talk, admin_user, "edit")
    worker = api_client(token=issued["raw_token"])
    assert worker.post("/api/v1/remote/write", json=WRITE).status_code == 409
    return chat_edge.answer(worker, talk, issued)


@pytest.fixture
def allowance(client, talk, blocked):
    return chat_edge.press(client, talk, blocked).json()["allowance"]["allowance_id"]


@pytest.fixture
def blocked_run(live_chat, api_client, client, worktree_flow, talk):
    """``blocked_run(mode, around=None, first=None)``: a finished run whose source change was refused and, with
    ``around``, whose AI wrote that file past the server; ``first(worker)`` comes before the refused request. The
    allowance of its answer."""
    def go(mode: str, around: str | None = None, first=None) -> str:
        run = live_chat(worktree_flow, talk, mode=mode)
        worker = api_client(token=run.token)
        if first:
            first(worker)
        assert worker.post("/api/v1/remote/write", json=WRITE).status_code == 409
        if around:
            (worktree_flow["path"] / around).write_text("x\n", encoding="utf-8")
        message = {"commit_message": "chore(chat): leave a file"} if around else {}
        seq = chat_edge.answer(worker, talk, run.record, **message)
        run.finish()
        run.ended()
        return chat_edge.press(client, talk, seq).json()["allowance"]["allowance_id"]

    return go


@pytest.fixture
def start(client, ai_executor, worktree_flow, talk):
    """``start(allowance_id)``: the start request the button sends."""
    def go(allowance_id: str):
        _, module, number = worktree_flow["group_id"].split(".")
        return client.post("/api/v1/ai-invoke/start", json={
            "project": worktree_flow["project_id"], "module": module, "group": number, "doc_ref": talk["doc_id"],
            "action_scope": "chat", "mode": "single", "client_request_id": f"allow-request-{next(_requests):06d}",
            "edge_allowance_id": allowance_id})

    return go
