"""Snapshot delete record: written before a delete, finished after a stop, refused when its evidence is lost.

A delete that stops half way (``tree_removal``) leaves the record of ``snapshot`` kind under the storage
folder. Its ``parent`` names the token that owns the folder, so the token row waits for it.
"""
import shutil
from pathlib import Path

import pytest

from flowgate.ai.source.repository import snapshot_requests as snapshots
from flowgate.ai.source.snapshot import materialization
from flowgate.infra.storage import filesystem
from testkit.seed import ai_source

SYSTEM = "u-system"
FILES = ai_source.JOURNAL_FILES


def test_a_stopped_delete_leaves_a_record_with_the_owner_evidence_and_the_row_created(client, run, tree_removal):
    row, _ = ai_source.held_snapshot(client, run, tree_removal)

    record = filesystem.read_journal("snapshot", row["project_id"], row["snapshot_id"])

    assert (record["owner"], record["kind"], record["record_id"]) == ("snapshot", "delete", row["snapshot_id"])
    assert record["parent"] == {"owner": "token", "id": run["token_id"]}
    assert Path(record["managed_root"]) == ai_source.snapshot_dir(row).parent.resolve()
    assert Path(record["target"]) == ai_source.snapshot_dir(row).resolve()
    assert record["manifest"]["snapshot_id"] == row["snapshot_id"]
    eligibility = record["eligibility"]
    assert (eligibility["basis"], eligibility["trigger"], eligibility["status"]) == ("created_cleanup", "explicit", "created")
    assert "manifest_owner" in eligibility["checks"]
    assert snapshots.get(row["snapshot_id"])["status"] == "created"


def test_a_terminal_leftover_stopped_half_way_is_finished_by_the_startup_pass_without_a_manifest(client, run, tree_removal):
    row, first = ai_source.held_snapshot(client, run, tree_removal, partly=True, status="failed")
    final = ai_source.snapshot_dir(row)
    record = filesystem.read_journal("snapshot", row["project_id"], row["snapshot_id"])

    assert first.json()["request"]["status"] == "failed" and "cleanup_warning" in first.json()["request"]
    assert final.is_dir() and not (final / "snapshot.json").exists()
    assert record["eligibility"]["basis"] == "terminal_orphan" and record["manifest"] is not None

    materialization.cleanup_orphans(startup=True)

    assert not final.exists() and not ai_source.delete_record_exists(row)
    assert snapshots.get(row["snapshot_id"])["status"] == "failed"


def test_the_ttl_sweep_finishes_a_half_deleted_snapshot_from_its_record_within_the_retry_policy(client, run, project, tree_removal):
    row, _ = ai_source.held_snapshot(client, run, tree_removal, partly=True)
    assert snapshots.get(row["snapshot_id"])["cleanup_attempts"] == 1
    ai_source.expire(row, attempts=1, next_at=ai_source.past_iso())

    summary = materialization.sweep_expired()

    assert summary["deleted"] == 1 and snapshots.get(row["snapshot_id"])["status"] == "deleted"
    assert not ai_source.snapshot_dir(row).exists() and not ai_source.delete_record_exists(row)
    [event] = ai_source.deleted_events(project)
    assert (event["actor_user_id"], event["metadata"]["trigger"], event["metadata"]["recovery"]) == (
        SYSTEM, "ttl_expired", "delete_record_resumed")


def test_a_half_deleted_snapshot_at_the_retry_limit_is_left_alone_by_every_sweep(client, run, project, tree_removal):
    row, _ = ai_source.held_snapshot(client, run, tree_removal, partly=True)
    final = ai_source.snapshot_dir(row)
    ai_source.expire(row, attempts=materialization.SNAPSHOT_CLEANUP_MAX_ATTEMPTS, next_at=ai_source.past_iso())

    swept = materialization.sweep_expired()
    materialization.cleanup_orphans(startup=True)

    assert swept["skipped"] == 1 and swept["deleted"] == 0
    assert final.is_dir() and ai_source.delete_record_exists(row)
    assert snapshots.get(row["snapshot_id"])["status"] == "created" and ai_source.deleted_events(project) == []


def test_a_record_that_names_another_token_never_finishes_the_row_or_touches_that_tokens_snapshot(
        client, admin_user, run, flow, project, tree_removal):
    other_run = ai_source.create_cli_run(flow, admin_user)
    other = ai_source.publish_snapshot(other_run, {"o.txt": b"o\n"})
    row, _ = ai_source.held_snapshot(client, run, tree_removal, partly=True)
    ai_source.edit_delete_record(row, lambda record: record.update(parent={"owner": "token", "id": other_run["token_id"]}))

    ai_source.cleanup_snapshot(client, row)
    materialization.cleanup_orphans(startup=True)

    after = snapshots.get(row["snapshot_id"])
    assert after["status"] == "created" and after["cleanup_failed"] is True
    assert ai_source.snapshot_dir(row).is_dir() and ai_source.delete_record_exists(row)
    assert (ai_source.snapshot_dir(other) / "source/o.txt").read_bytes() == b"o\n"
    assert snapshots.get(other["snapshot_id"])["status"] == "created" and ai_source.deleted_events(project) == []


@pytest.mark.parametrize("edit", [ai_source.lose_basis, ai_source.unknown_basis], ids=["basis lost", "basis unknown"])
def test_a_terminal_leftover_with_a_lost_or_unknown_basis_is_kept_with_its_record(client, run, tree_removal, edit):
    row, _ = ai_source.held_snapshot(client, run, tree_removal, partly=True, status="failed")
    ai_source.edit_delete_record(row, edit)
    final = ai_source.snapshot_dir(row)

    materialization.cleanup_orphans(startup=True)

    assert (final / "source/a.txt").is_file() and ai_source.delete_record_exists(row)
    shutil.rmtree(final)
    materialization.cleanup_orphans(startup=True)
    assert ai_source.delete_record_exists(row)
    assert snapshots.get(row["snapshot_id"])["status"] == "failed"


@pytest.mark.parametrize("edit, code", [
    (ai_source.lose_basis, "eligibility_missing"), (ai_source.unknown_basis, "basis_unknown")])
def test_an_explicit_cleanup_with_a_lost_or_unknown_basis_deletes_nothing_and_counts_a_failure(
        client, run, project, tree_removal, edit, code):
    row, _ = ai_source.held_snapshot(client, run, tree_removal, partly=True)
    ai_source.edit_delete_record(row, edit)

    response = ai_source.cleanup_snapshot(client, row)

    after = snapshots.get(row["snapshot_id"])
    assert response.status_code == 200 and after["status"] == "created" and after["cleanup_failed"] is True
    assert code in after["cleanup_last_error"] and after["cleanup_attempts"] == 2
    assert (ai_source.snapshot_dir(row) / "source/a.txt").is_file() and ai_source.delete_record_exists(row)
    assert ai_source.deleted_events(project) == []


def test_a_pending_record_holds_only_the_token_row_of_its_own_snapshot_until_the_delete_is_finished(
        client, admin_user, run, flow, tree_removal):
    other_run = ai_source.create_cli_run(flow, admin_user)
    first, _ = ai_source.held_snapshot(client, run, tree_removal)
    second, _ = ai_source.held_snapshot(client, other_run, tree_removal)
    assert ai_source.holding_records(first) == [first["snapshot_id"]] and ai_source.holding_records(second) == [second["snapshot_id"]]

    finished = ai_source.cleanup_snapshot(client, first)

    assert finished.json()["request"]["status"] == "deleted"
    assert ai_source.holding_records(first) == [] and ai_source.holding_records(second) == [second["snapshot_id"]]


def test_a_record_outlives_the_token_folder_that_took_the_snapshot_until_the_startup_pass_finishes_the_row(
        client, run, project, tree_removal):
    row, _ = ai_source.held_snapshot(client, run, tree_removal)
    shutil.rmtree(ai_source.snapshot_dir(row).parent.parent)
    assert ai_source.holding_records(row) == [row["snapshot_id"]] and snapshots.get(row["snapshot_id"])["status"] == "created"

    materialization.cleanup_orphans()

    assert snapshots.get(row["snapshot_id"])["status"] == "deleted"
    assert not ai_source.delete_record_exists(row) and ai_source.holding_records(row) == []
    [event] = ai_source.deleted_events(project)
    assert (event["actor_user_id"], event["metadata"]["recovery"], event["metadata"]["source"]) == (
        SYSTEM, "delete_record_resumed", "snapshot_recovery")


def test_cleanup_of_a_created_snapshot_whose_token_folder_is_gone_stays_created_and_is_audited(client, run, project):
    row = ai_source.publish_snapshot(run, FILES)
    shutil.rmtree(ai_source.snapshot_dir(row).parent.parent)

    response = ai_source.cleanup_snapshot(client, row)

    request = response.json()["request"]
    assert response.status_code == 200 and request["status"] == "created" and request["cleanup_failed"] is True
    assert request["cleanup_last_error"] == "token scratch directory is unavailable"
    [event] = ai_source.events(project["project_id"], "snapshot_delete_failed")
    assert event["metadata"]["remaining_path_count"] is None
    assert ai_source.deleted_events(project) == []
