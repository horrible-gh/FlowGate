"""The validation commands of a TR2 approval: each has its temp folder in a run folder of the Flow, gone at its end."""
import sys
import threading

import pytest

from flowgate.delivery.report.repository import tr2_approval_attempts as attempts
from flowgate.delivery.report.tr2 import approval_service
from flowgate.infra.process import command_queue, command_runs
from testkit import wait
from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture
from testkit.seed import delivery_gate, interaction_chat


@pytest.fixture
def attempt(edit_tr2, admin_user):
    return attempts.create(doc=edit_tr2, actor_user_id=admin_user["user_id"], spec_fingerprint="s",
                           baseline_fingerprint="b", request_key=None)["attempt_id"]


@pytest.mark.parametrize("exit_code, status", [(0, "passed"), (3, "failed")])
def test_a_validation_command_used_its_own_temp_folder_and_left_nothing(  # noqa: F811
        flow, edit_tr2, worktree_root, attempt, command_controller, exit_code, status):  # noqa: F811
    script = delivery_gate.write_temp_script(worktree_root)
    command = {"command": f"{sys.executable} {script} {exit_code}"}

    answer = approval_service._run_validation(worktree_root, [command], attempt, edit_tr2)

    root = delivery_gate.work_folder(flow) / "runtime"
    assert (answer["status"], answer["commands"][0]["exit_code"]) == (status, exit_code), answer
    assert delivery_gate.reported_temp_dirs(worktree_root) == {str(root / f"tr2-{attempt}")}
    assert list(root.iterdir()) == []


def test_a_cancelled_validation_command_leaves_nothing(flow, edit_tr2, worktree_root, attempt,
                                                       command_controller):  # noqa: F811
    interaction_chat.write_script(worktree_root, "hold.py")
    commands, answers = [{"command": f"{sys.executable} hold.py"}], []
    worker = threading.Thread(daemon=True, target=lambda: answers.append(
        approval_service._run_validation(worktree_root, commands, attempt, edit_tr2)))
    worker.start()
    wait.until((worktree_root / interaction_chat.STARTED_FLAG).exists, timeout=30, message="the command did not start")
    root = delivery_gate.work_folder(flow) / "runtime"
    assert [folder.name for folder in root.iterdir()] == [f"tr2-{attempt}"]
    (request,) = command_runs.by_source(f"tr2:{attempt}")

    command_queue.cancel(request["run_id"])
    worker.join(60)

    assert not worker.is_alive() and command_runs.get(request["run_id"])["status"] == "cancelled"
    assert answers[0]["status"] == "failed"
    assert list(root.iterdir()) == []


def test_a_command_without_a_run_folder_fails_and_never_runs(edit_tr2, worktree_root, attempt):
    script = delivery_gate.write_temp_script(worktree_root)
    nowhere = {**edit_tr2, "project_id": "no-such-project"}

    answer = approval_service._run_validation(worktree_root, [{"command": f"{sys.executable} {script} 0"}], attempt,
                                              nowhere)

    assert answer["status"] == "failed" and answer["commands"][0]["exit_code"] is None
    assert not (worktree_root / delivery_gate.TEMP_REPORT).exists()
