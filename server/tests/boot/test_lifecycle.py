"""flowgate.app.lifecycle and startup.py: the start-up steps that can run without starting the server."""
import os
import sys

import pytest

import startup
from flowgate.app import lifecycle
from flowgate.ai.evaluation.repository.ai_evaluations import AlreadyRunning
from flowgate.delivery.gate import run_folders
from flowgate.flow.graph.ports import card_document_ports
from flowgate.infra.storage import temp_root
from flowgate.infra.process import command_queue, command_requests
from testkit import seed
from testkit.fakes.temp_folders import no_default_temp  # noqa: F401 -- fixture
from testkit.seed import ai_evaluation as evaluation_seed
from testkit.seed import infra_process


def test_startup_entry_point_is_the_lifecycle_sequence():
    assert startup.run_all is lifecycle.run_all
    assert startup.__all__ == ["run_all"]


def test_console_encoding_is_left_alone_off_windows():
    streams = (sys.stdout, sys.stderr)

    lifecycle.configure_console_encoding()

    assert (sys.stdout, sys.stderr) == streams


# -- retired Source Bundle store ---------------------------------------------------------------

def test_retired_store_is_deleted_with_everything_in_it(tmp_path):
    store = tmp_path / lifecycle.RETIRED_SOURCE_BUNDLE_DIR
    (store / "bundle-1" / "deep").mkdir(parents=True)
    (store / "bundle-1" / "deep" / "file.txt").write_text("x", encoding="utf-8")

    removed = lifecycle.remove_retired_source_bundle_storage([tmp_path])

    assert removed == [store]
    assert not store.exists()


def test_every_given_root_is_cleaned_on_its_own(tmp_path):
    roots = [tmp_path / "one", tmp_path / "two", tmp_path / "three"]
    for root in roots[:2]:
        (root / lifecycle.RETIRED_SOURCE_BUNDLE_DIR).mkdir(parents=True)
    roots[2].mkdir()

    removed = lifecycle.remove_retired_source_bundle_storage(roots)

    assert removed == [root / lifecycle.RETIRED_SOURCE_BUNDLE_DIR for root in roots[:2]]


def test_second_run_finds_nothing_to_do(tmp_path):
    (tmp_path / lifecycle.RETIRED_SOURCE_BUNDLE_DIR).mkdir()

    first = lifecycle.remove_retired_source_bundle_storage([tmp_path])
    again = lifecycle.remove_retired_source_bundle_storage([tmp_path])

    assert len(first) == 1 and again == []


def test_root_that_does_not_exist_is_skipped(tmp_path):
    assert lifecycle.remove_retired_source_bundle_storage([tmp_path / "missing"]) == []


def test_a_file_with_the_retired_name_is_left_alone(tmp_path):
    marker = tmp_path / lifecycle.RETIRED_SOURCE_BUNDLE_DIR
    marker.write_text("not a folder", encoding="utf-8")

    assert lifecycle.remove_retired_source_bundle_storage([tmp_path]) == []
    assert marker.read_text(encoding="utf-8") == "not a folder"


def test_a_link_with_the_retired_name_is_not_followed(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_text("keep", encoding="utf-8")
    root = tmp_path / "root"
    root.mkdir()
    try:
        os.symlink(elsewhere, root / lifecycle.RETIRED_SOURCE_BUNDLE_DIR, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available on this host")

    removed = lifecycle.remove_retired_source_bundle_storage([root])

    assert removed == []
    assert (elsewhere / "keep.txt").read_text(encoding="utf-8") == "keep"


# -- evaluations a dead process left running ---------------------------------------------------

@pytest.fixture
def pair(store):
    """A target and a judge AI connection."""
    return seed.providers.register_provider(name="Target AI"), seed.providers.register_provider(name="Judge AI")


def evaluation_detail(client, evaluation_id: str) -> dict:
    response = client.get(f"/api/v1/ai-evaluations/{evaluation_id}")
    assert response.status_code == 200
    return response.json()


def test_active_evaluation_of_a_dead_process_is_failed(client, pair):
    row = evaluation_seed.create_evaluation(*pair, stage="running")

    lifecycle.recover_ai_evaluations()

    body = evaluation_detail(client, row["evaluation_id"])
    assert body["lifecycle"] == "failed"
    assert body["reason_code"] == "internal_error"
    assert body["diagnostic_summary"] == "Evaluation interrupted by server restart."


def test_every_active_stage_is_failed(client, pair):
    stages = ("pending", "preparing", "running", "reviewing")
    rows = []
    for stage in stages:
        # One active evaluation per pair: recover after each so that the next stage can start.
        row = evaluation_seed.create_evaluation(*pair, stage=stage)
        lifecycle.recover_ai_evaluations()
        rows.append(row)

    assert [evaluation_detail(client, row["evaluation_id"])["lifecycle"] for row in rows] == ["failed"] * len(stages)


def test_finished_evaluation_is_not_touched(client, pair):
    cancelled = evaluation_seed.create_evaluation(*pair, stage="cancelled")
    completed = evaluation_seed.create_evaluation(*pair, stage="completed")

    lifecycle.recover_ai_evaluations()

    first = evaluation_detail(client, cancelled["evaluation_id"])
    second = evaluation_detail(client, completed["evaluation_id"])
    assert (first["lifecycle"], first["reason_code"]) == ("cancelled", "cancelled_by_user")
    assert (second["lifecycle"], second["reason_code"]) == ("completed", None)


def test_recovery_frees_the_pair_for_a_new_evaluation(pair):
    first = evaluation_seed.create_evaluation(*pair, stage="pending")
    with pytest.raises(AlreadyRunning):
        evaluation_seed.create_evaluation(*pair, stage="pending")

    lifecycle.recover_ai_evaluations()

    second = evaluation_seed.create_evaluation(*pair, stage="pending")
    assert second["evaluation_id"] != first["evaluation_id"]


# -- scratch sweeps off the lifespan -----------------------------------------------------------

def test_scratch_sweeps_run_on_their_own_daemon_thread_and_finish(store, storage_root):
    thread = lifecycle.start_scratch_sweeps()

    assert thread is not None and thread.daemon and thread.name == "startup-scratch-sweep"
    thread.join(60)
    assert not thread.is_alive()


def test_left_run_folders_are_listed_before_any_run_and_deleted_off_the_lifespan(project, storage_root,
                                                                                 held_run_folder_cleanup):
    flow = seed.flows.create_flow(project)
    left = run_folders.make(flow["project_id"], flow["group_id"], "chat", "ccr_1")

    listed = lifecycle.list_left_run_folders()
    new = run_folders.make(flow["project_id"], flow["group_id"], "chat", "ccr_2")
    thread = lifecycle.start_left_run_folder_cleanup(listed)

    assert held_run_folder_cleanup.entered.wait(30)
    assert listed == [left] and thread.daemon and thread.is_alive() and left.is_dir()
    held_run_folder_cleanup.release.set()
    thread.join(60)
    assert not left.exists() and new.is_dir()


def test_no_cleanup_thread_starts_when_nothing_was_left(store, storage_root):
    assert lifecycle.start_left_run_folder_cleanup(lifecycle.list_left_run_folders()) is None


@pytest.fixture
def left_command(project, storage_root):
    """``(folder, env reference)``: a chat command's run folder and its queue request's reference to that folder."""
    flow = seed.flows.create_flow(project)
    folder = run_folders.make(flow["project_id"], flow["group_id"], "chat", "ccr_1")
    return folder, command_requests.env_ref("scrubbed", worktree=str(folder.parent), runtime=str(folder),
                                            git_prompt=False)


@pytest.mark.parametrize("claimed", [
    pytest.param(False, id="waiting"),
    pytest.param(True, id="claimed-before-its-start", marks=pytest.mark.skipif(
        not sys.platform.startswith("linux"), reason="a dead server is proved from /proc"))])
def test_a_request_of_the_earlier_server_never_starts_again_in_the_folder_the_cleanup_deletes(left_command, tmp_path,
                                                                                              claimed):
    folder, env_ref = left_command
    started = tmp_path / "started.flag"
    argv = infra_process.python_argv("import pathlib, sys; pathlib.Path(sys.argv[1]).touch()", str(started))
    left = (infra_process.claimed_run("ai", infra_process.owner("dead"), tmp_path, argv=argv, env_ref=env_ref)
            if claimed else command_queue.enqueue("ai", argv, tmp_path, env_ref=env_ref))

    free = lifecycle.end_left_run_requests(lifecycle.list_left_run_folders())
    command_queue.maintain()             # what puts a claimed request that never started back in the queue
    command_queue.start()
    try:
        # queued after the left one on the same line: the queue would have started that one first
        later = command_queue.run("ai", infra_process.python_argv("print('new')"), tmp_path, timeout_seconds=30)
        lifecycle.start_left_run_folder_cleanup(free).join(60)
    finally:
        command_queue.shutdown()

    assert free == [folder] and later["status"] == "completed"
    assert command_queue.db.get(left["run_id"])["status"] == "cancelled"
    assert not started.exists() and not folder.exists()


def test_the_folder_of_a_command_that_is_not_proved_ended_stays(left_command, tmp_path):
    folder, env_ref = left_command
    left = infra_process.claimed_run("ai", infra_process.owner("live"), tmp_path, env_ref=env_ref, lease_offset=600)

    assert lifecycle.end_left_run_requests(lifecycle.list_left_run_folders()) == []

    row = command_queue.db.get(left["run_id"])
    assert folder.is_dir() and (row["status"], row["cancel_requested"]) == ("running", True)


def test_left_temp_folders_of_the_storage_are_removed_on_their_own_daemon_thread(store, storage_root,
                                                                                no_default_temp):
    owner = temp_root.run_dir() / ("own_" + "0" * 32)
    (owner / "merge-left").mkdir(parents=True)
    (owner.parent / f"{owner.name}.lock").touch()   # nobody holds it: its process is gone

    thread = lifecycle.start_left_temp_folder_cleanup()

    assert thread.daemon and thread.name == "startup-temp-folder-cleanup"
    thread.join(60)
    assert not thread.is_alive() and not owner.exists() and list(owner.parent.iterdir()) == []


def test_start_does_not_wait_for_the_attempt_cleanup_of_the_graph_recovery(store, storage_root,
                                                                           held_attempt_cleanup):
    thread = lifecycle.recover_graph_runs()

    assert held_attempt_cleanup.entered.wait(30)
    assert thread is not None and thread.daemon and thread.is_alive() and thread.name == "graph-recovery-cleanup"

    held_attempt_cleanup.release.set()
    thread.join(60)
    assert not thread.is_alive()


def test_start_opens_the_write_gate_before_any_step_that_deletes_folders():
    steps = ["register_document_write_gate", "start_left_temp_folder_cleanup", "preload_singletons",
             "start_scratch_sweeps", "recover_git_sessions", "start_left_run_folder_cleanup"]

    assert [name for name in lifecycle.run_all.__code__.co_names if name in steps] == steps


def test_the_registered_write_gate_answers_a_delete(store, storage_root):
    lifecycle.register_document_write_gate()

    assert card_document_ports.registered(card_document_ports.DOCUMENT_WRITE_GATE)
    with card_document_ports.write_paths([], trees=[storage_root / "scratch" / "none"]):
        pass


def test_start_ends_the_left_requests_after_the_listing_and_before_the_command_queue_starts():
    steps = ["list_left_run_folders", "preload_singletons", "register_server_instance", "end_left_run_requests",
             "recover_git_sessions", "start_left_run_folder_cleanup"]

    assert [name for name in lifecycle.run_all.__code__.co_names if name in steps] == steps


def test_start_returns_while_a_sweep_is_still_deleting(store, storage_root, held_scratch_sweep):
    thread = lifecycle.start_scratch_sweeps()

    assert held_scratch_sweep.entered.wait(30)
    assert thread is not None and thread.is_alive()

    held_scratch_sweep.release.set()
    thread.join(60)
    assert not thread.is_alive()
