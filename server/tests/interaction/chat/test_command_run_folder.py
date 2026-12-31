"""The run folder of a chat command, in both command services: the command's temp folder is in it, it goes at the end."""
import pytest

from flowgate.interaction.chat.repository import chat_command_requests as requests
from flowgate.interaction.chat.runtime import command as runtime_commands
from flowgate.interaction.chat.session import commands as session_commands
from testkit import wait
from testkit.seed import delivery_gate, interaction_chat


@pytest.fixture(params=[session_commands, runtime_commands], ids=["session", "runtime"])
def service(request):
    return request.param


@pytest.fixture
def approved_run(live_chat, worktree_flow, worktree_chat):
    """A live chat AI run whose commands run without asking."""
    return live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")


@pytest.fixture
def tmp_root(worktree_flow):
    return delivery_gate.work_folder(worktree_flow) / "runtime"


@pytest.mark.parametrize("exit_code, status", [(0, "succeeded"), (3, "failed")])
def test_an_ended_command_used_its_own_temp_folder_and_left_nothing(service, approved_run, worktree_flow, tmp_root,
                                                                    exit_code, status):
    script = delivery_gate.write_temp_script(worktree_flow["path"])

    row = service.create_request(approved_run.record, {"program": "python", "args": [script, str(exit_code)]})
    ended = wait.until(lambda: next((found for found in [requests.get(row["request_id"])]
                                     if found["status"] in requests.TERMINAL_STATUSES), None),
                       timeout=60, interval=0.05, message="the command did not end")

    assert (ended["status"], ended["exit_code"]) == (status, exit_code)
    assert delivery_gate.reported_temp_dirs(worktree_flow["path"]) == {
        str(tmp_root / f"chat-{row['request_id']}" / "tmp")}
    wait.until(lambda: not list(tmp_root.iterdir()), timeout=30, message="the run folder was left")


def test_a_cancelled_command_leaves_nothing(service, approved_run, admin_user, worktree_flow, script, tmp_root):
    script("hold.py")
    row = service.create_request(approved_run.record, {"program": "python", "args": ["hold.py"]})
    started = worktree_flow["path"] / interaction_chat.STARTED_FLAG
    wait.until(started.exists, timeout=30, message="the command did not start")
    assert [folder.name for folder in tmp_root.iterdir()] == [f"chat-{row['request_id']}"]

    cancelled = service.decide(row["request_id"], {**admin_user, "is_admin": True}, "cancel")

    assert cancelled["status"] == "cancelled"
    assert list(tmp_root.iterdir()) == []
