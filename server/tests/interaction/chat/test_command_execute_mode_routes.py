"""Commands of a live execute-mode chat: an unknown program runs, a refused one stores nothing, and the names unblocked
on the System screen count at the request, at the approval and right before the start.

``php``, ``curl`` and the others are stand-ins in the worktree's ``.venv/bin``, so nothing has to be installed. A live run
costs seconds to prepare, so the cases of one run share one test."""
import os

import pytest

from testkit import wait
from testkit.seed import interaction_chat

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake programs are POSIX scripts")
MODE_DENIED = (403, "chat_command_execute_mode_denied")
PROGRAM_DENIED = (422, "chat_command_program_denied")
INLINE = (422, "chat_command_inline_execution")
REFUSED = {
    "rm x": MODE_DENIED, "git commit -m x": MODE_DENIED, "composer install": MODE_DENIED, "sed -i s/a/b/ x": MODE_DENIED,
    "tee x": MODE_DENIED, "timeout 5 rm x": MODE_DENIED, "dash -c true": MODE_DENIED, "remove x": MODE_DENIED,
    "bash -c true": PROGRAM_DENIED, "curl x": PROGRAM_DENIED, "php -r 1;": INLINE, "python3.12 -c 1": INLINE,
}


@pytest.fixture
def start(api_client, live_chat, worktree_flow, worktree_chat):
    """``start(mode, policy, *programs)`` -> ``ask("php -l x")`` of that run's AI worker: the response."""
    def go(mode: str, policy: str = "user_approval", programs=()):
        run = live_chat(worktree_flow, worktree_chat, mode=mode, policy=policy)
        for name in programs:
            interaction_chat.fake_program(worktree_flow["path"], name)
        worker_client = api_client(token=run.token)

        def ask(command: str, seconds: int = 0):
            program, *args = command.split()
            return worker_client.post("/api/v1/chat-commands",
                                      json={"program": program, "args": args, "wait_seconds": seconds})

        return ask

    return go


def answer(response) -> tuple:
    return response.status_code, response.json()["error"]["code"]


def test_unknown_programs_run_at_once_when_commands_are_always_approved(start):
    ask = start("execute", "always_approve", ("php", "zz-newlang"))

    php = ask("php -l index.php", seconds=30)
    other = ask("zz-newlang build", seconds=30)

    for response, printed in ((php, "php -l index.php"), (other, "zz-newlang build")):
        assert response.status_code == 200, response.text
        request = response.json()["request"]
        assert (request["status"], request["exit_code"], request["category"]) == ("succeeded", 0, "other")
        assert request["stdout_tail"].strip() == printed


def test_an_unknown_program_waits_for_the_user_and_refused_commands_store_nothing(
        client, start, worktree_flow, worktree_chat, commands_of):
    ask = start("execute", programs=("zz-newlang", "rm"))
    interaction_chat.link_program(worktree_flow["path"], "remove", "rm")

    answers = {command: answer(ask(command)) for command in REFUSED}
    assert answers == REFUSED
    assert commands_of(worktree_chat["doc_id"]) == []

    for command in ("zz-newlang x", "sed -n 1p README.md", "git status"):
        assert ask(command).json()["request"]["status"] == "pending_approval", command
    waiting = next(row for row in commands_of(worktree_chat["doc_id"]) if row["command"] == "zz-newlang x")
    client.post(f"/api/v1/chat-commands/{waiting['request_id']}/decision", json={"decision": "approve"})
    wait.until(lambda: any(row["request_id"] == waiting["request_id"] and row["status"] == "succeeded"
                           for row in commands_of(worktree_chat["doc_id"])), timeout=30, message="never succeeded")


def test_an_unblocked_program_runs_until_it_is_blocked_again(client, start, unblock, worktree_chat, commands_of):
    unblock("curl", "rm")
    ask = start("execute", programs=("curl", "rm"))
    first, second = (ask(f"curl {n}").json()["request"]["request_id"] for n in (1, 2))
    assert answer(ask("rm x")) == MODE_DENIED      # unblocked on the screen, refused in execute mode all the same

    def stored(request_id: str) -> dict:
        return next(row for row in commands_of(worktree_chat["doc_id"]) if row["request_id"] == request_id)

    # Still unblocked: the first one passes the approval and the check right before the start, and really runs.
    approved = client.post(f"/api/v1/chat-commands/{first}/decision", json={"decision": "approve"})
    assert approved.status_code == 200, approved.text
    wait.until(lambda: stored(first)["finished_at"], timeout=30, message="the approved curl never ended")
    ran = stored(first)
    assert (ran["status"], ran["exit_code"], ran["error_code"]) == ("succeeded", 0, None), ran
    assert ran["stdout_tail"].strip() == "curl 1"

    unblock()
    refused = client.post(f"/api/v1/chat-commands/{second}/decision", json={"decision": "approve"})

    assert answer(refused) == MODE_DENIED
    assert answer(ask("curl 3")) == PROGRAM_DENIED
    row = stored(second)
    assert (row["status"], row["error_code"], row["started_at"]) == ("cancelled", MODE_DENIED[1], None)
