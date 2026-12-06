"""flowgate.app.lifecycle and startup.py: the start-up steps that can run without starting the server."""
import os
import sys

import pytest

import startup
from flowgate.app import lifecycle
from flowgate.ai.evaluation.repository.ai_evaluations import AlreadyRunning
from testkit import seed
from testkit.fakes.boot import held_scratch_sweep  # noqa: F401  (fixture)
from testkit.seed import ai_evaluation as evaluation_seed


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


def test_start_returns_while_a_sweep_is_still_deleting(store, storage_root, held_scratch_sweep):
    thread = lifecycle.start_scratch_sweeps()

    assert held_scratch_sweep.entered.wait(30)
    assert thread is not None and thread.is_alive()

    held_scratch_sweep.release.set()
    thread.join(60)
    assert not thread.is_alive()
