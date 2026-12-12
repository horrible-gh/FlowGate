"""F186-4: one Self-check run at a time per worktree.

"The same worktree" is the same test copy (F186-3: ``{work}/test/flow/``, ``{work}/test/line/NN/``). A queued request
whose copy a pending or running run is using is skipped and the next request is taken; it is taken once that run ends.
Requests of the Flow worktree and of a line worktree, or of two lines, run side by side.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
from flowgate.delivery.report.self_check import proof, queue
from flowgate.infra.db.connection import now_iso
from testkit import wait
from testkit.seed import delivery_report

#: Room for every claim below: the rule under test is the worktree, not the processors.
CAPACITY = (8, 0)


@pytest.fixture
def work(project, flow, worktree_root):
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.storage import paths

    branch = git_service.db_git.get_state(flow["group_id"])["branch"]
    return Path(paths.flow_work_dir(project["project_name"], branch))


@pytest.fixture
def program(worktree_root):
    (worktree_root / "ok.py").write_text("print('ok')\n", encoding="utf-8")
    return worktree_root


def start(client, tr):
    response = client.post(f"/api/v1/documents/{tr['doc_id']}/self-check/runs",
                           json={"program": "python", "args": ["ok.py"], "timeout_seconds": 60})
    assert response.status_code == 202, response.json()
    return response.json()["self_check_run_id"]


def claim():
    """One claim as a queue worker makes it (``queue.dispatch_once``), the run left pending."""
    row = db_runs.claim_next_queued("inst_f186_4", queue._stamp(queue.lease_sec()), None, CAPACITY,
                                    copy_of=queue.copy_of)
    return row["self_check_run_id"] if row else None


def end(run_id):
    row = db_runs.get_run(run_id)
    assert db_runs.finish_failed(run_id, error_code="test_ended", claim=row["queue_lease_owner"]) is not None


def to_line(flow, root, number):
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.git.worktree import service as worktree

    line = worktree.line_branch_name(git_service.db_git.get_state(flow["group_id"])["branch"], number)
    subprocess.run(["git", "-C", str(root), "checkout", "-q", "-b", line], check=True)


def same(path, expected):
    return os.path.normcase(str(Path(path).resolve())) == os.path.normcase(str(Path(expected).resolve()))


def write_meta(run_id, meta):
    (Path(db_runs.get_run(run_id)["snapshot_path"]) / queue.META_FILE).write_text(json.dumps(meta), encoding="utf-8")


def test_a_request_of_a_worktree_in_use_is_skipped_and_the_next_request_is_taken(client, flow, admin_user, worktree_tr,
                                                                                program, work):
    second_tr = delivery_report.create_tr(flow, admin_user, title="Second report")
    line_tr = delivery_report.create_tr(flow, admin_user, title="Line report")
    first = start(client, worktree_tr)
    second = start(client, second_tr)                                       # the Flow worktree again
    to_line(flow, program, 2)
    on_line = start(client, line_tr)                                        # the line worktree
    assert same(queue.copy_of(db_runs.get_run(second)), work / "test" / "flow")
    assert same(queue.copy_of(db_runs.get_run(on_line)), work / "test" / "line" / "02")

    assert claim() == first
    assert claim() == on_line                                               # `second` waits for `first`
    assert claim() is None
    assert db_runs.get_run(second)["status"] == "queued"

    end(first)
    assert claim() == second
    for run_id in (second, on_line):
        end(run_id)


def test_two_requests_of_one_line_run_one_after_the_other(client, flow, admin_user, worktree_tr, program):
    other_tr = delivery_report.create_tr(flow, admin_user, title="Other report")
    to_line(flow, program, 3)
    first = start(client, worktree_tr)
    second = start(client, other_tr)

    assert claim() == first
    assert claim() is None

    end(first)
    assert claim() == second
    end(second)


def test_a_request_without_a_readable_copy_is_not_held_back(client, flow, admin_user, worktree_tr, program):
    other_tr = delivery_report.create_tr(flow, admin_user, title="Other report")
    first = start(client, worktree_tr)
    second = start(client, other_tr)
    (Path(db_runs.get_run(second)["snapshot_path"]) / queue.META_FILE).unlink()

    assert queue.copy_of(db_runs.get_run(second)) is None
    assert claim() == first
    assert claim() == second                                                # it fails on its own when it starts
    for run_id in (first, second):
        end(run_id)


def test_the_queue_worker_takes_the_waiting_request_once_the_worktree_is_free(client, flow, admin_user, worktree_tr,
                                                                              program):
    other_tr = delivery_report.create_tr(flow, admin_user, title="Other report")
    first = start(client, worktree_tr)
    second = start(client, other_tr)
    assert claim() == first

    assert queue.dispatch_once() is False
    assert db_runs.get_run(second)["status"] == "queued"

    end(first)
    wait.until(lambda: proof.marker_scan("scr_quiet_probe", now_iso())[0] == proof.ABSENT, timeout=30, interval=0.25,
               message="the host keeps starting processes the run proof cannot read")
    assert queue.dispatch_once() is True
    done = db_runs.get_run(second)
    assert done["status"] == "completed" and done["exit_code"] == 0, done


@pytest.mark.parametrize("meta", [
    [], "flow", None,
    {"work": 5, "copy": "flow"},
    {"copy": "flow"},
    {"work": "relative/work", "copy": "flow"},
    {"work": os.path.abspath("work"), "copy": ["flow"]},
    {"work": os.path.abspath("work"), "copy": "other"},
    {"work": os.path.abspath("work"), "copy": "line/.."},
    {"work": os.path.abspath("work"), "copy": "line/02/x"},
])
def test_a_meta_that_names_no_copy_of_the_known_shape_names_no_test_copy(meta):
    with pytest.raises(queue.QueueError) as raised:
        queue._meta_place(meta)
    assert raised.value.code == queue.SNAPSHOT_MISSING


def test_a_request_whose_meta_names_no_copy_fails_alone_and_the_next_request_is_taken(client, flow, admin_user,
                                                                                      worktree_tr, program):
    reports = [delivery_report.create_tr(flow, admin_user, title=f"Report {n}") for n in range(3)]
    first = start(client, worktree_tr)
    not_an_object = start(client, reports[0])
    wrong_types = start(client, reports[1])
    to_line(flow, program, 2)
    on_line = start(client, reports[2])
    write_meta(not_an_object, [])
    write_meta(wrong_types, {"work": 5, "copy": ["flow"]})
    assert queue.copy_of(db_runs.get_run(not_an_object)) is None
    assert queue.copy_of(db_runs.get_run(wrong_types)) is None

    assert claim() == first                                                 # the Flow copy is in use from here on
    for broken in (not_an_object, wrong_types):
        assert claim() == broken                                            # the claim does not stop on it
        failed = queue.execute(db_runs.get_run(broken), "inst_f186_4")
        assert failed["status"] == "failed" and failed["error_code"] == queue.SNAPSHOT_MISSING, failed
    assert claim() == on_line
    assert claim() is None
    for run_id in (first, on_line):
        end(run_id)


def test_a_started_run_holds_its_copy_for_every_worker_while_its_request_cannot_be_read(client, flow, admin_user,
                                                                                        worktree_tr, program, work):
    other_tr = delivery_report.create_tr(flow, admin_user, title="Other report")
    first = start(client, worktree_tr)
    second = start(client, other_tr)
    assert claim() == first
    assert same(db_runs.get_run(first)["copy_key"], work / "test" / "flow")  # stored by the claim, in the store

    (Path(db_runs.get_run(first)["snapshot_path"]) / queue.META_FILE).unlink()  # another worker cannot read it
    queue._copy_places.clear()                                              # and never read it before
    assert claim() is None
    assert db_runs.get_run(second)["status"] == "queued"

    end(first)
    assert claim() == second
    end(second)


def test_a_work_folder_reached_through_a_link_is_the_same_copy(client, flow, admin_user, worktree_tr, program, work,
                                                               tmp_path):
    other_tr = delivery_report.create_tr(flow, admin_user, title="Other report")
    first = start(client, worktree_tr)
    second = start(client, other_tr)
    alias = tmp_path / "work-link"
    try:
        os.symlink(work, alias, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this host cannot make a directory symlink")
    write_meta(second, dict(queue.read_meta(db_runs.get_run(second)), work=str(alias)))  # the work setting names the link

    assert claim() == first
    assert claim() is None                                                  # the same test/flow through the link
    assert db_runs.get_run(second)["status"] == "queued"

    end(first)
    assert claim() == second
    assert db_runs.get_run(second)["copy_key"] == db_runs.get_run(first)["copy_key"]
    end(second)
