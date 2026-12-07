"""The durable last-result snapshot of a project's terminal-slot cleanup (put and get, per project, also after the store is reopened)."""
import pytest

from flowgate.workspace.terminal.repository import terminal_cleanup_snapshots as snapshots

from testkit import seed


@pytest.fixture
def pid(project):
    return project["project_id"]


@pytest.fixture
def other(admin_user):
    return seed.projects.create_project(admin_user)["project_id"]


PENDING = [{"group_id": "p.none.0002", "reason": "revert_conflict"},
           {"group_id": "p.none.0003", "reason": "teardown_failed"}]


def test_a_project_that_never_ran_a_cleanup_reads_the_empty_snapshot(store):
    result = snapshots.get("project-never-cleaned")

    assert result == snapshots.empty()
    assert result == {"last_run_at": None, "last_run_status": None, "last_cleaned_count": 0, "pending": []}


def test_a_stored_snapshot_reads_back_exactly_as_it_was_returned(pid):
    written = snapshots.put(pid, "partial", 1, PENDING)

    assert snapshots.get(pid) == written
    assert (written["last_run_status"], written["last_cleaned_count"], written["pending"]) == ("partial", 1, PENDING)
    assert written["last_run_at"]


def test_a_second_put_replaces_the_first_one_for_the_same_project(pid):
    snapshots.put(pid, "ok", 3, [])
    snapshots.put(pid, "failed", 0, PENDING[:1])

    result = snapshots.get(pid)

    assert (result["last_run_status"], result["last_cleaned_count"], result["pending"]) == ("failed", 0, PENDING[:1])


def test_snapshots_of_different_projects_do_not_mix(pid, other):
    snapshots.put(pid, "ok", 2, [])
    snapshots.put(other, "partial", 1, PENDING)

    assert snapshots.get(pid)["pending"] == [] and snapshots.get(pid)["last_cleaned_count"] == 2
    assert snapshots.get(other)["pending"] == PENDING and snapshots.get(other)["last_run_status"] == "partial"
    assert snapshots.get("project-c") == snapshots.empty()


def test_a_stored_snapshot_is_still_there_after_the_store_is_reopened(pid, reopen_store):
    written = snapshots.put(pid, "partial", 1, PENDING)

    fresh = reopen_store()

    assert snapshots.get(pid) == written
    assert fresh._db is not None and snapshots.get("project-never-cleaned") == snapshots.empty()


def test_a_put_made_after_the_store_is_reopened_replaces_the_earlier_snapshot(pid, reopen_store):
    snapshots.put(pid, "ok", 3, [])
    reopen_store()

    snapshots.put(pid, "failed", 0, PENDING[:1])
    reopen_store()

    result = snapshots.get(pid)
    assert (result["last_run_status"], result["last_cleaned_count"], result["pending"]) == ("failed", 0, PENDING[:1])


@pytest.mark.parametrize("status", ["ok", "partial", "failed"])
def test_each_valid_status_is_stored(pid, status):
    snapshots.put(pid, status, 0, [])

    assert snapshots.get(pid)["last_run_status"] == status


@pytest.mark.parametrize("status", ["done", "", "OK", None])
def test_an_unknown_status_is_refused_and_nothing_is_stored(pid, status):
    with pytest.raises(ValueError):
        snapshots.put(pid, status, 1, [])

    assert snapshots.get(pid) == snapshots.empty()


def test_a_negative_cleaned_count_is_stored_as_zero(pid):
    snapshots.put(pid, "failed", -4, [])

    assert snapshots.get(pid)["last_cleaned_count"] == 0


def test_pending_rows_keep_their_text_and_extra_fields(pid):
    pending = [{"group_id": "p.none.0001", "reason": "git_busy", "reason_code": "lock_busy", "note": "한글 日本"}]

    snapshots.put(pid, "partial", 0, pending)

    assert snapshots.get(pid)["pending"] == pending


def test_the_stored_pending_list_is_a_copy_of_what_the_caller_passed(pid):
    pending = [{"group_id": "p.none.0001", "reason": "teardown_failed"}]
    snapshots.put(pid, "failed", 0, pending)

    pending[0]["reason"] = "changed afterwards"
    pending.append({"group_id": "p.none.0009", "reason": "x"})

    assert snapshots.get(pid)["pending"] == [{"group_id": "p.none.0001", "reason": "teardown_failed"}]
