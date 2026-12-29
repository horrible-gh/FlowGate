"""The Self-check test copy of a worktree lives in the Flow's work folder.

A request captures the worktree for its copy (``{work}/test/flow/``, ``{work}/test/line/NN/``): the whole worktree the
first time, afterwards the files the copy on disk does not hold as the worktree has them. The run applies its capture
when it starts and runs in the copy with its own folder ``{work}/test/run/<run>/``; the capture and the run folder go
when it ends, the copy stays.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
from flowgate.delivery.report.self_check import proof, queue
from flowgate.infra.db.connection import now_iso
from testkit import wait
from testkit.seed import delivery_report

PROBE = """\
import json, os, pathlib
def text(name):
    path = pathlib.Path(name)
    return path.read_text() if path.exists() else None
data = text("data.txt")
print("PROBE" + json.dumps({
    "cwd": os.getcwd(), "home": os.environ["HOME"], "tmp": os.environ["TMP"],
    "files": sorted(p.as_posix() for p in pathlib.Path(".").rglob("*") if p.is_file()),
    "note": text("note.txt"), "data": data}))
pathlib.Path("written-by-run.txt").write_text("left by a run")
if data is not None:
    pathlib.Path("data.txt").write_text(data + " changed by a run")
"""
MINUTE_NS = 60_000_000_000


@pytest.fixture
def work(project, flow, worktree_root):
    """The Flow's work folder, as Self-check finds it."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.storage import paths

    branch = git_service.db_git.get_state(flow["group_id"])["branch"]
    return Path(paths.flow_work_dir(project["project_name"], branch))


@pytest.fixture
def root(worktree_root):
    """The worktree with its checked-out files dated a minute back, long before any request."""
    for path in worktree_root.rglob("*"):
        if ".git" not in path.relative_to(worktree_root).parts and path.is_file() and not path.is_symlink():
            stamp = path.stat().st_mtime_ns - MINUTE_NS
            os.utime(path, ns=(stamp, stamp))
    return worktree_root


def write(root, name, text, *, age_ns=MINUTE_NS):
    """Write a worktree file whose time is ``age_ns`` in the past (a file written well before the request)."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    stamp = path.stat().st_mtime_ns - age_ns
    os.utime(path, ns=(stamp, stamp))
    return path


def take_next():
    wait.until(lambda: proof.marker_scan("scr_quiet_probe", now_iso())[0] == proof.ABSENT, timeout=30, interval=0.25,
               message="the host keeps starting processes the run proof cannot read")
    return queue.dispatch_once()


def start(client, tr):
    response = client.post(f"/api/v1/documents/{tr['doc_id']}/self-check/runs",
                           json={"program": "python", "args": ["probe.py"], "timeout_seconds": 60})
    assert response.status_code == 202, response.json()
    return response.json()["self_check_run_id"]


def finished(client, tr, run_id):
    body = client.get(f"/api/v1/documents/{tr['doc_id']}/self-check/runs/{run_id}").json()
    assert body["status"] == "completed" and body["exit_code"] == 0, body
    line = next(text for text in body["stdout_tail"].splitlines() if text.startswith("PROBE"))
    return json.loads(line[len("PROBE"):])


def run_once(client, tr):
    run_id = start(client, tr)
    assert take_next() is True
    return finished(client, tr, run_id)


def stored_files(run_id):
    capture = Path(db_runs.get_run(run_id)["snapshot_path"]) / "files"
    return sorted(p.relative_to(capture).as_posix() for p in capture.rglob("*") if p.is_file())


def apply(run_id):
    row = db_runs.get_run(run_id)
    return queue.apply_snapshot(row, queue.read_meta(row))


def test_the_first_run_copies_the_whole_worktree_into_work_test_flow_and_runs_there(client, worktree_tr, root, work):
    write(root, ".gitignore", ".env\n")
    write(root, ".env", "SECRET=1\n")
    write(root, "probe.py", PROBE)
    run_id = start(client, worktree_tr)
    capture = Path(db_runs.get_run(run_id)["snapshot_path"])
    meta = queue.read_meta(db_runs.get_run(run_id))
    assert capture == work / "test" / "req" / run_id
    assert (Path(meta["work"]).resolve(), meta["copy"]) == (work.resolve(), "flow")

    assert take_next() is True

    seen = finished(client, worktree_tr, run_id)
    copy = work / "test" / "flow"
    run_dir = work / "test" / "run" / run_id
    assert Path(seen["cwd"]).resolve() == copy.resolve()
    assert Path(seen["home"]).resolve() == (run_dir / "home").resolve()
    assert Path(seen["tmp"]).resolve() == (run_dir / "tmp").resolve()
    assert ".env" in seen["files"] and "probe.py" in seen["files"]
    assert not (copy / ".git").exists()
    assert (copy / "probe.py").is_file()
    assert not capture.exists() and not run_dir.exists()


def test_a_later_request_takes_only_its_changes_and_the_run_sees_the_worktree_of_the_request(client, worktree_tr, root,
                                                                                             work):
    for name, text in (("probe.py", PROBE), ("keep.txt", "keep"), ("old-name.txt", "moved"), ("gone.txt", "gone")):
        write(root, name, text)
    run_once(client, worktree_tr)
    (root / "note.txt").write_text("at the request", encoding="utf-8")
    (root / "old-name.txt").rename(root / "new-name.txt")
    (root / "gone.txt").unlink()

    second = start(client, worktree_tr)
    assert stored_files(second) == ["new-name.txt", "note.txt"]
    (root / "note.txt").write_text("after the request", encoding="utf-8")
    assert take_next() is True

    seen = finished(client, worktree_tr, second)
    assert seen["note"] == "at the request"
    assert {"keep.txt", "new-name.txt", "probe.py"} <= set(seen["files"])
    assert not {"old-name.txt", "gone.txt", "written-by-run.txt"} & set(seen["files"])


def test_a_change_that_keeps_the_size_and_a_close_time_reaches_the_run(client, worktree_tr, root):
    write(root, "probe.py", PROBE)
    note = write(root, "note.txt", "one", age_ns=-MINUTE_NS)        # a time ahead of every capture
    later = note.stat().st_mtime_ns + 1_000_000_000
    run_once(client, worktree_tr)

    note.write_text("two", encoding="utf-8")
    os.utime(note, ns=(later, later))                                        # one second later, same size
    assert run_once(client, worktree_tr)["note"] == "two"
    note.write_text("six", encoding="utf-8")
    os.utime(note, ns=(later, later))                                        # the very same signature

    assert run_once(client, worktree_tr)["note"] == "six"


def test_a_file_an_earlier_run_changed_in_the_copy_is_taken_with_the_next_request(client, worktree_tr, root):
    write(root, "probe.py", PROBE)
    data = write(root, "data.txt", "v1")
    assert run_once(client, worktree_tr)["data"] == "v1"                     # the run changes the copy's data.txt

    second = start(client, worktree_tr)                                     # the worktree's data.txt is unchanged
    assert "data.txt" in stored_files(second)
    data.write_text("v2 written while the request waits", encoding="utf-8")
    assert take_next() is True

    assert finished(client, worktree_tr, second)["data"] == "v1"


def test_a_waiting_request_keeps_what_it_saw_when_a_later_one_is_applied_first(client, flow, admin_user, worktree_tr,
                                                                               root):
    other = delivery_report.create_tr(flow, admin_user, title="Other report")
    write(root, "probe.py", PROBE)
    note = write(root, "note.txt", "one")
    run_once(client, worktree_tr)
    older = start(client, worktree_tr)
    assert "note.txt" not in stored_files(older)                            # the copy holds it as it is
    note.write_text("two!", encoding="utf-8")
    newer = start(client, other)
    note.write_text("three!!", encoding="utf-8")                            # the worktree moved on

    assert (apply(newer) / "note.txt").read_text(encoding="utf-8") == "two!"
    assert (apply(older) / "note.txt").read_text(encoding="utf-8") == "one"


def test_an_apply_done_again_after_its_worker_stopped_brings_the_copy_back_to_its_request(client, worktree_tr, root):
    write(root, "probe.py", PROBE)
    note = write(root, "note.txt", "at the first request")
    first = start(client, worktree_tr)
    tree = apply(first)                                                     # the worker stops after the apply
    (tree / "probe.py").write_text("raise SystemExit('a half applied copy')", encoding="utf-8")
    assert apply(first) == tree                                             # the worker the run is handed to
    assert take_next() is True
    assert finished(client, worktree_tr, first)["note"] == "at the first request"

    note.write_text("at the second request", encoding="utf-8")
    second = start(client, worktree_tr)
    note.write_text("after the second request", encoding="utf-8")
    (apply(second) / "note.txt").write_text("cut short", encoding="utf-8")
    assert stored_files(second) == ["note.txt"]                             # the apply used nothing up
    assert take_next() is True

    assert finished(client, worktree_tr, second)["note"] == "at the second request"


def test_a_capture_of_changes_whose_copy_is_gone_is_refused_and_the_next_request_copies_everything(
        client, worktree_tr, root, work):
    write(root, "probe.py", PROBE)
    run_once(client, worktree_tr)
    changes = start(client, worktree_tr)
    shutil.rmtree(work / "test" / "flow")

    assert take_next() is True

    assert db_runs.get_run(changes)["error_code"] == queue.SNAPSHOT_MISSING
    again = start(client, worktree_tr)
    listed = json.loads((Path(db_runs.get_run(again)["snapshot_path"]) / "list.json").read_text(encoding="utf-8"))
    assert listed["full"] is True
    assert take_next() is True
    assert "probe.py" in finished(client, worktree_tr, again)["files"]


def test_dependency_folders_are_linked_whether_ignored_or_not_and_when_they_appear_later(client, worktree_tr, root,
                                                                                         work):
    write(root, ".gitignore", "build/\n")
    write(root, "probe.py", PROBE)
    write(root, "node_modules/pkg/index.js", "not ignored")
    write(root, "build/app/out.txt", "ignored")
    copy = work / "test" / "flow"
    run_once(client, worktree_tr)
    assert (copy / "node_modules").resolve() == (root / "node_modules").resolve()
    assert (copy / "build" / "app" / "out.txt").is_file()

    write(root, "build/app/.venv/lib/site.py", "added after the full copy")
    write(root, "venv/bin/tool", "not ignored either")
    run_once(client, worktree_tr)

    assert (copy / "build" / "app" / ".venv").resolve() == (root / "build" / "app" / ".venv").resolve()
    assert (copy / "venv").resolve() == (root / "venv").resolve()
    assert (copy / "node_modules").resolve() == (root / "node_modules").resolve()


def test_a_line_worktree_runs_in_its_line_copy(client, flow, worktree_tr, root, work):
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.git.worktree import service as worktree

    line = worktree.line_branch_name(git_service.db_git.get_state(flow["group_id"])["branch"], 2)
    subprocess.run(["git", "-C", str(root), "checkout", "-q", "-b", line], check=True)
    write(root, "probe.py", PROBE)
    run_id = start(client, worktree_tr)
    meta = queue.read_meta(db_runs.get_run(run_id))
    assert (Path(meta["work"]).resolve(), meta["copy"]) == (work.resolve(), "line/02")

    assert take_next() is True

    assert Path(finished(client, worktree_tr, run_id)["cwd"]).resolve() == (work / "test" / "line" / "02").resolve()


@pytest.mark.parametrize("line_no, name", [(3, "line/03"), (1, "flow"), (None, "flow")])
def test_a_graph_attempt_takes_the_copy_of_its_line(flow, work, tmp_path, line_no, name):
    (tmp_path / "owner.json").write_text(json.dumps({"line_no": line_no}), encoding="utf-8")
    target = {"project_id": flow["project_id"], "group_id": flow["group_id"], "attempt_id": "att_1"}

    place = queue.copy_place(target, tmp_path / "tree", None)

    assert place.tree.resolve() == (work / "test" / name).resolve()


def test_a_capture_that_cannot_be_removed_is_logged_once_per_error(client, worktree_tr, root, tmp_path, caplog):
    write(root, "probe.py", PROBE)
    run_id = start(client, worktree_tr)
    row = db_runs.get_run(run_id)
    refused = {**row, "snapshot_path": str(tmp_path / "elsewhere" / run_id)}
    caplog.clear()

    assert queue.cleanup_snapshot(refused) is False
    recorded = db_runs.get_run(run_id)
    assert recorded["cleanup_pending"] is True
    assert queue.cleanup_snapshot({**refused, "cleanup_error": recorded["cleanup_error"]}) is False
    assert queue.cleanup_snapshot({**refused, "cleanup_error": "another error"}) is False

    logged = [entry.getMessage() for entry in caplog.records if "snapshot_cleanup_failed" in entry.getMessage()]
    assert logged == [f"selfcheck {run_id}: {recorded['cleanup_error']}"] * 2


def test_one_maintenance_pass_at_a_time_removes_the_pending_folders(client, worktree_tr, root):
    write(root, "probe.py", PROBE)
    run_id = start(client, worktree_tr)
    assert take_next() is True
    finished(client, worktree_tr, run_id)
    db_runs.set_cleanup_result(run_id, cleanup_pending=True, cleanup_error="left")

    with queue._cleanup_pass:            # the other caller's pass is running
        assert queue.maintain()["cleaned"] == 0
    assert db_runs.get_run(run_id)["cleanup_pending"] is True

    assert queue.maintain()["cleaned"] == 1
    assert db_runs.get_run(run_id)["cleanup_pending"] is False


def test_only_a_request_or_an_old_snapshot_folder_is_removed(tmp_path):
    elsewhere = tmp_path / "elsewhere" / "scr_x"
    elsewhere.mkdir(parents=True)

    with pytest.raises(OSError):
        queue.remove_snapshot_dir(elsewhere)

    assert elsewhere.is_dir()
    os.rmdir(elsewhere)


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
def test_a_run_folder_that_a_failed_flow_cleanup_left_without_access_is_removed(store, tmp_path):
    work = tmp_path / "work"
    run = work / "test" / "run" / "scr_x"
    (run / "home").mkdir(parents=True)
    for folder in (run / "home", run, run.parent, work / "test", work):
        folder.chmod(0o200)

    queue.remove_snapshot_dir(work / "test" / "req" / "scr_x")

    assert (work / "test" / "run").is_dir() and not run.exists()
