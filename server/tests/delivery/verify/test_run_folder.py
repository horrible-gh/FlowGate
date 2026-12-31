"""The folder of a test card run: in its Flow's work folder, the temp folder of its commands inside, gone at the end."""
import sys
import threading
from pathlib import Path

import pytest

from flowgate.delivery.verify.repository import ts_runs
from flowgate.delivery.verify.runs import service as runs
from flowgate.infra.storage import paths
from testkit import wait
from testkit.seed import delivery_gate, delivery_verify, interaction_chat

BODY = """---
title: Legacy scenario
---

# Legacy scenario

## Test Cases

### TC-1: the command ends
- cmd: `{command}`
- expect: exit 0
"""


@pytest.fixture
def card_root(project, flow, source_mirror):
    """Where the run folders of ``flow`` (no Flow branch) are."""
    number = flow["group_id"].rsplit(".", 1)[-1]
    return paths.get_storage_root() / "src" / project["project_name"] / "flows" / "none" / number / "work/test/card"


def queue(client, flow, owner, command):
    ts = delivery_verify.create_ts(flow, owner, BODY.format(command=command))
    response = client.post("/api/v1/documents/test-run", json={"doc_id": ts["doc_id"]})
    assert response.status_code in (200, 202), response.text
    return ts_runs.pick_next_running()


@pytest.mark.parametrize("exit_code, status", [(0, "passed"), (1, "failed")])
def test_an_ended_run_used_its_own_temp_folder_and_left_nothing(client, flow, admin_user, source_mirror, card_root,
                                                                command_controller, exit_code, status):
    script = delivery_gate.write_temp_script(source_mirror)
    run = queue(client, flow, admin_user, f"{sys.executable} {script} {exit_code}")

    runs.execute_run(run)

    assert ts_runs.get_run(run["run_id"])["status"] == status
    assert delivery_gate.reported_temp_dirs(source_mirror) == {str(card_root / run["run_id"] / "tmp")}
    assert list(card_root.iterdir()) == []


def test_a_cancelled_run_leaves_nothing(client, flow, admin_user, source_mirror, card_root, command_controller):
    interaction_chat.write_script(source_mirror, "hold.py")
    run = queue(client, flow, admin_user, f"{sys.executable} hold.py")
    worker = threading.Thread(target=runs.execute_run, args=(run,), daemon=True)
    worker.start()
    wait.until((source_mirror / interaction_chat.STARTED_FLAG).exists, timeout=30, message="the command did not start")
    assert (card_root / run["run_id"] / "tmp").is_dir()

    client.post(f"/api/v1/documents/test-run/{run['run_id']}/cancel")
    worker.join(60)

    assert not worker.is_alive() and ts_runs.get_run(run["run_id"])["status"] == "cancelled"
    assert list(card_root.iterdir()) == []


def test_a_run_whose_temp_folder_cannot_be_made_fails_and_leaves_nothing(client, flow, admin_user, source_mirror,
                                                                         card_root):
    run = queue(client, flow, admin_user, f"{sys.executable} -V")
    folder = card_root / run["run_id"]
    folder.mkdir(parents=True)
    (folder / "tmp").write_text("a file where the temp folder goes", encoding="utf-8")

    with pytest.raises(FileExistsError):
        runs.execute_run(run)

    assert ts_runs.get_run(run["run_id"])["status"] == "failed"
    assert list(card_root.iterdir()) == []


def test_a_specification_run_uses_the_work_folder_of_the_flow_branch(client, auto_ts, auto_root, worktree_flow, tmp_path,
                                                                     command_controller):
    report = tmp_path / "temp.txt"
    (auto_root / "tests").mkdir(exist_ok=True)
    (auto_root / "tests" / "test_sample.py").write_text(
        "import pathlib, tempfile\n\n\ndef test_it():\n"
        f"    pathlib.Path({str(report)!r}).write_text(tempfile.gettempdir())\n", encoding="utf-8")
    assert client.post(f"/api/v1/documents/{auto_ts['doc_id']}/test-spec/runs").status_code == 202
    run = ts_runs.pick_next_running()

    runs.execute_run(run)

    root = delivery_gate.work_folder(worktree_flow) / "test" / "card"
    assert ts_runs.get_run(run["run_id"])["status"] == "passed"
    assert Path(report.read_text()) == root / run["run_id"] / "tmp"
    assert list(root.iterdir()) == []


def test_a_document_without_a_flow_keeps_the_storage_folder_with_a_temp_folder_inside(project, storage_root):
    scratch = runs._scratch_dir({"project_id": project["project_id"], "group_id": None}, "trun_20260101_000001")
    env = runs._execution_env(1234, scratch)

    root = paths.get_storage_root(project["project_id"])
    assert scratch == root / "runtime" / "test" / "trun_20260101_000001" and not (root / "test_runs").exists()
    assert {env[name] for name in ("TMPDIR", "TMP", "TEMP")} == {str(scratch / "tmp")} and (scratch / "tmp").is_dir()


def test_start_still_removes_the_old_folder_of_an_interrupted_run(client, project, auto_ts):
    client.post(f"/api/v1/documents/{auto_ts['doc_id']}/test-spec/runs")
    run = ts_runs.pick_next_running()
    root = paths.get_storage_root(project["project_id"])
    old, new = root / "test_runs" / run["run_id"], root / "runtime" / "test" / run["run_id"]
    (old / "source").mkdir(parents=True)
    (new / "source").mkdir(parents=True)

    try:
        runs.startup()
    finally:
        runs.get_worker().stop()

    assert not new.exists() and not (root / "test_runs").exists()
    assert not old.exists() and ts_runs.get_run(run["run_id"])["status"] != "running"
