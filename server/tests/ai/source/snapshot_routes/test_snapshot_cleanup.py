"""Snapshot cleanup: the cleanup route, failed and partial deletes, the time-to-live sweep, run and group close."""
import shutil
from datetime import datetime, timedelta, timezone

import pytest

from flowgate.ai.source.repository import snapshot_requests as snapshots
from flowgate.ai.source.snapshot import materialization
from testkit import seed
from testkit.fakes.ai_source import in_background
from testkit.seed import ai_source

SYSTEM = "u-system"
FILES = {"a.txt": b"a\n", "node_modules/pkg/index.js": b"x\n"}


def cleanup(client, row):
    return client.post(f"/api/v1/snapshots/{row['snapshot_id']}/cleanup")


def deleted_events(project_id):
    return ai_source.events(project_id, "snapshot_deleted")


def test_cleanup_deletes_the_folder_and_records_who_and_how(client, admin_user, run, project):
    row = ai_source.publish_snapshot(run, FILES)

    response = cleanup(client, row)

    assert response.status_code == 200 and response.json()["ok"] is True
    assert response.json()["request"]["status"] == "deleted" and response.json()["request"]["deleted_at"]
    assert not ai_source.snapshot_dir(row).exists() and not ai_source.delete_record_exists(row)
    [event] = deleted_events(project["project_id"])
    assert (event["actor_user_id"], event["from_state"], event["to_state"]) == (admin_user["user_id"], "created", "deleted")
    assert event["metadata"]["trigger"] == "explicit" and event["metadata"]["garbage"]["categories"] == ["node_modules"]


def test_cleanup_of_a_created_snapshot_without_a_folder_still_ends_deleted(client, run, project):
    row = ai_source.create_snapshot(run, status="created")

    response = cleanup(client, row)

    assert response.json()["request"]["status"] == "deleted"
    assert deleted_events(project["project_id"])[0]["metadata"]["recovery"] == "directory_already_absent"


def test_cleanup_is_refused_without_a_session_or_project_role_and_for_an_unknown_id(api_client, outsider, run):
    row = ai_source.publish_snapshot(run, FILES)

    assert cleanup(api_client(), row).status_code == 401
    assert cleanup(api_client(outsider), row).status_code == 403
    unknown = api_client(outsider).post(f"/api/v1/snapshots/snap_missing/cleanup")
    assert unknown.status_code == 404 and unknown.json() == {"detail": "Resource not found"}
    assert ai_source.snapshot_dir(row).exists() and snapshots.get(row["snapshot_id"])["status"] == "created"


@pytest.mark.parametrize("state", ["requested", "approved", "rejected", "failed", "deleted"])
def test_cleanup_changes_no_state_other_than_created(client, run, project, state):
    row = ai_source.create_snapshot(run, status=state)

    response = cleanup(client, row)

    assert response.status_code == 200 and response.json()["request"]["status"] == state
    assert snapshots.get(row["snapshot_id"])["status"] == state
    assert deleted_events(project["project_id"]) == []


def test_cleanup_twice_deletes_once(client, run, project):
    row = ai_source.publish_snapshot(run, FILES)

    first, second = cleanup(client, row), cleanup(client, row)

    assert first.json()["request"]["status"] == second.json()["request"]["status"] == "deleted"
    assert len(deleted_events(project["project_id"])) == 1


def test_leftover_folder_of_a_terminal_request_is_removed_and_the_state_kept(client, run):
    row = ai_source.create_snapshot(run, status="rejected", reason="not needed")
    ai_source.place_files(snapshots.get(row["snapshot_id"]), FILES)

    response = cleanup(client, row)

    assert response.status_code == 200 and response.json()["request"]["status"] == "rejected"
    assert not ai_source.snapshot_dir(row).exists()


def test_failed_delete_keeps_the_snapshot_created_and_counts_the_attempt(client, run, project, tree_removal):
    row = ai_source.publish_snapshot(run, FILES)
    tree_removal.fails()

    response = cleanup(client, row)

    assert response.status_code == 200
    after = snapshots.get(row["snapshot_id"])
    assert (after["status"], after["cleanup_failed"], after["cleanup_attempts"]) == ("created", True, 1)
    assert "access denied" in after["cleanup_last_error"] and after["cleanup_next_at"]
    assert ai_source.snapshot_dir(row).exists() and ai_source.delete_record_exists(row)
    [failure] = ai_source.events(project["project_id"], "snapshot_delete_failed")
    assert failure["metadata"]["retry_attempt"] == 1 and failure["metadata"]["trigger"] == "explicit"


def test_retry_after_a_failed_delete_finishes_it_and_clears_the_failure(client, run, tree_removal):
    row = ai_source.publish_snapshot(run, FILES)
    tree_removal.fails()
    cleanup(client, row)
    tree_removal.works()

    response = cleanup(client, row)

    assert response.json()["request"]["status"] == "deleted"
    after = snapshots.get(row["snapshot_id"])
    assert (after["cleanup_failed"], after["cleanup_last_error"], after["cleanup_next_at"]) == (False, None, None)
    assert not ai_source.snapshot_dir(row).exists() and not ai_source.delete_record_exists(row)


def test_a_cleanup_during_a_running_one_answers_busy_at_once_and_never_deletes_twice(
        client, admin_user, run, project, tree_removal):
    row = ai_source.publish_snapshot(run, FILES)
    tree_removal.holds()
    running = in_background(materialization.cleanup, row["snapshot_id"], admin_user["user_id"])
    tree_removal.wait_entered()

    second = cleanup(client, row)

    answer = second.json()["request"]
    assert second.status_code == 200 and answer["cleanup_busy"] is True
    assert answer["status"] == "created" and "retry later" in answer["cleanup_warning"]
    assert snapshots.get(row["snapshot_id"])["status"] == "created" and len(tree_removal.targets) == 1
    tree_removal.release()
    assert running.join()["status"] == "deleted"
    assert len(tree_removal.targets) == 1 and len(deleted_events(project["project_id"])) == 1
    assert cleanup(client, row).json()["request"]["status"] == "deleted"


def test_a_cleanup_retried_after_a_busy_answer_deletes_once_the_running_one_has_failed(
        client, admin_user, run, project, tree_removal):
    row = ai_source.publish_snapshot(run, FILES)
    tree_removal.holds().fails()
    running = in_background(materialization.cleanup, row["snapshot_id"], admin_user["user_id"])
    tree_removal.wait_entered()
    busy = cleanup(client, row)
    tree_removal.release()
    failed = running.join()
    tree_removal.works()

    retried = cleanup(client, row)

    assert busy.json()["request"]["cleanup_busy"] is True and failed["cleanup_failed"] is True
    assert failed["status"] == "created" and "cleanup_busy" not in retried.json()["request"]
    assert retried.json()["request"]["status"] == "deleted" and not ai_source.snapshot_dir(row).exists()
    assert len(deleted_events(project["project_id"])) == 1


def test_partial_delete_is_finished_from_its_delete_record_without_the_manifest(client, run, project, tree_removal):
    row = ai_source.publish_snapshot(run, FILES)
    tree_removal.fails(partly=True)
    cleanup(client, row)
    final = ai_source.snapshot_dir(row)
    assert final.exists() and not (final / "snapshot.json").exists() and ai_source.delete_record_exists(row)
    tree_removal.works()

    response = cleanup(client, row)

    assert response.json()["request"]["status"] == "deleted"
    assert not final.exists() and not ai_source.delete_record_exists(row)
    assert deleted_events(project["project_id"])[0]["metadata"]["recovery"] == "delete_record_resumed"


def test_recorded_delete_whose_folder_is_already_gone_is_finished_by_the_startup_pass(client, run, project, tree_removal):
    row = ai_source.publish_snapshot(run, FILES)
    tree_removal.fails(partly=True)
    cleanup(client, row)
    shutil.rmtree(ai_source.snapshot_dir(row))

    materialization.cleanup_orphans(startup=True)

    assert snapshots.get(row["snapshot_id"])["status"] == "deleted"
    assert not ai_source.delete_record_exists(row)
    [event] = deleted_events(project["project_id"])
    assert (event["actor_user_id"], event["metadata"]["recovery"], event["metadata"]["source"]) == (
        SYSTEM, "delete_record_resumed", "snapshot_recovery")


def test_a_folder_swapped_for_a_link_is_refused_and_the_link_target_is_untouched(client, run, tmp_path):
    row = ai_source.publish_snapshot(run, FILES)
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "precious.txt").write_text("keep\n", encoding="utf-8")
    final = ai_source.snapshot_dir(row)
    shutil.rmtree(final)
    final.symlink_to(keep, target_is_directory=True)

    cleanup(client, row)

    after = snapshots.get(row["snapshot_id"])
    assert (after["status"], after["cleanup_failed"]) == ("created", True)
    assert (keep / "precious.txt").read_text(encoding="utf-8") == "keep\n"


def test_cleanup_of_one_snapshot_leaves_the_others_alone(client, run):
    first = ai_source.publish_snapshot(run, FILES)
    second = ai_source.publish_snapshot(run, {"b.txt": b"b\n"})

    cleanup(client, first)

    assert snapshots.get(second["snapshot_id"])["status"] == "created"
    assert (ai_source.snapshot_dir(second) / "source/b.txt").read_bytes() == b"b\n"


def test_sweep_deletes_only_snapshots_past_their_time_to_live(run, project):
    old = ai_source.expire(ai_source.publish_snapshot(run, FILES))
    fresh = ai_source.publish_snapshot(run, {"b.txt": b"b\n"})

    result = materialization.sweep_expired()

    assert result == {"matched": 1, "deleted": 1, "cleanup_failed": 0, "skipped": 0}
    assert snapshots.get(old["snapshot_id"])["status"] == "deleted"
    assert snapshots.get(fresh["snapshot_id"])["status"] == "created"
    [event] = deleted_events(project["project_id"])
    assert (event["actor_user_id"], event["metadata"]["trigger"], event["metadata"]["source"]) == (
        SYSTEM, "ttl_expired", "snapshot_ttl_cleanup")


def test_sweep_retries_a_failed_delete_only_when_its_next_try_is_due(run, tree_removal):
    row = ai_source.expire(ai_source.publish_snapshot(run, FILES))
    tree_removal.fails()

    failed = materialization.sweep_expired()
    postponed = materialization.sweep_expired()
    tree_removal.works()
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    ai_source.expire(row, attempts=1, next_at=past)
    retried = materialization.sweep_expired()

    assert failed == {"matched": 1, "deleted": 0, "cleanup_failed": 1, "skipped": 0}
    assert postponed == {"matched": 1, "deleted": 0, "cleanup_failed": 0, "skipped": 1}
    assert retried["deleted"] == 1 and snapshots.get(row["snapshot_id"])["status"] == "deleted"


def test_sweep_gives_up_after_the_attempt_limit(run):
    row = ai_source.expire(ai_source.publish_snapshot(run, FILES), attempts=materialization.SNAPSHOT_CLEANUP_MAX_ATTEMPTS)

    result = materialization.sweep_expired()

    assert result["skipped"] == 1 and result["deleted"] == 0
    assert snapshots.get(row["snapshot_id"])["status"] == "created" and ai_source.snapshot_dir(row).exists()


def test_run_close_rejects_waiting_requests_and_deletes_the_runs_own_snapshots(admin_user, run, project):
    own = ai_source.publish_snapshot(run, FILES)
    chained = ai_source.publish_snapshot(run, {"b.txt": b"b\n"}, chain_id="chain-1")
    waiting = ai_source.create_snapshot(run, status="requested")

    result = materialization.cleanup_for_run(run["run_id"], admin_user["user_id"])

    assert result == {"matched": 2, "closed": 1, "deleted": 1, "cleanup_failed": 0}
    assert snapshots.get(waiting["snapshot_id"])["status"] == "rejected"
    assert snapshots.get(own["snapshot_id"])["status"] == "deleted"
    assert snapshots.get(chained["snapshot_id"])["status"] == "created"
    [event] = deleted_events(project["project_id"])
    assert (event["actor_user_id"], event["metadata"]["trigger"]) == (admin_user["user_id"], "run_finished")
    [closed] = ai_source.events(project["project_id"], "snapshot_rejected")
    assert closed["metadata"]["reason"] == "owner_lifecycle_finished"


def test_run_close_without_a_real_actor_is_recorded_for_the_system_user(run, project):
    ai_source.publish_snapshot(run, FILES)

    materialization.cleanup_for_run(run["run_id"])

    assert deleted_events(project["project_id"])[0]["actor_user_id"] == SYSTEM


def test_group_close_deletes_every_snapshot_of_the_flow_including_chained_ones(admin_user, run, project, flow):
    other = ai_source.create_cli_run(seed.flows.create_flow(project), admin_user)
    mine = ai_source.publish_snapshot(run, FILES, chain_id="chain-1")
    waiting = ai_source.create_snapshot(run, status="approved")
    elsewhere = ai_source.publish_snapshot(other, {"b.txt": b"b\n"})

    result = materialization.cleanup_for_group(flow["group_id"], admin_user["user_id"])

    assert result == {"matched": 2, "closed": 1, "deleted": 1, "cleanup_failed": 0}
    assert snapshots.get(mine["snapshot_id"])["status"] == "deleted"
    assert snapshots.get(waiting["snapshot_id"])["status"] == "rejected"
    assert snapshots.get(elsewhere["snapshot_id"])["status"] == "created"
    [event] = deleted_events(project["project_id"])
    assert (event["actor_user_id"], event["metadata"]["trigger"]) == (admin_user["user_id"], "group_finished")


def test_startup_pass_removes_staging_leftovers_and_finishes_a_delete_the_database_missed(run, project):
    gone = ai_source.create_snapshot(run, status="created")
    kept = ai_source.publish_snapshot(run, FILES)
    namespace = ai_source.snapshot_dir(kept).parent
    (namespace / f".{kept['snapshot_id']}.1.tmp").mkdir()
    (namespace / f".{kept['snapshot_id']}.2.materializing").write_text("half", encoding="utf-8")

    removed = materialization.cleanup_orphans(startup=True)

    assert removed == 2
    assert sorted(entry.name for entry in namespace.iterdir()) == [kept["snapshot_id"]]
    assert snapshots.get(gone["snapshot_id"])["status"] == "deleted"
    assert snapshots.get(kept["snapshot_id"])["status"] == "created"
    [event] = deleted_events(project["project_id"])
    assert event["metadata"]["recovery"] == "filesystem_deleted_before_db_update"
