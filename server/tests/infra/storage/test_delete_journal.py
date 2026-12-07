import os

import pytest

from flowgate.infra.storage import filesystem

OWNER, PROJECT, RECORD = "token", "proj-1", "rec-1"
posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX file locks and symlinks")


@pytest.fixture
def layout(store, tmp_path):
    """A managed root outside the storage root with one target folder in it."""
    root = tmp_path / "managed"
    target = root / "token-1"
    target.mkdir(parents=True)
    return root, target


def make_record(layout, *, owner=OWNER, kind="delete", record_id=RECORD, project_id=PROJECT, **extra):
    root, target = layout
    return filesystem.new_journal_record(
        owner, kind, project_id, record_id, managed_root=root, target=target,
        reason="expired", eligibility={"basis": "ttl"}, **extra)


def refused(action) -> str:
    with pytest.raises(filesystem.DeleteJournalError) as error:
        action()
    return error.value.code


def hold(record_id, *, interprocess):
    with filesystem.journal_lock(OWNER, PROJECT, record_id, interprocess=interprocess):
        pass


def test_written_record_is_stored_and_read_back(layout):
    record = make_record(layout)
    assert filesystem.write_journal(record) == record
    assert filesystem.read_journal(OWNER, PROJECT, RECORD) == record
    assert filesystem.journal_exists(OWNER, PROJECT, RECORD) is True
    assert filesystem.journal_path(OWNER, PROJECT, RECORD).is_file()


def test_record_that_was_never_written_is_missing(layout):
    assert filesystem.journal_exists(OWNER, PROJECT, RECORD) is False
    assert refused(lambda: filesystem.read_journal(OWNER, PROJECT, RECORD)) == "journal_missing"
    assert filesystem.list_journals(OWNER, PROJECT) == []


def test_writing_the_same_target_again_keeps_the_first_times(layout):
    first = filesystem.write_journal(make_record(layout))
    again = make_record(layout)
    again["created_at"] = "2030-01-01T00:00:00+00:00"
    assert filesystem.write_journal(again) == first
    assert filesystem.read_journal(OWNER, PROJECT, RECORD)["created_at"] == first["created_at"]


def test_other_target_under_the_same_id_is_a_conflict(layout):
    root, _target = layout
    filesystem.write_journal(make_record(layout))
    other = root / "token-2"
    other.mkdir()
    assert refused(lambda: filesystem.write_journal(make_record((root, other)))) == "journal_conflict"


def test_records_are_listed_by_name_and_removed_one_at_a_time(layout):
    for record_id in ("rec-b", "rec-a"):
        filesystem.write_journal(make_record(layout, record_id=record_id))
    assert [entry.record_id for entry in filesystem.list_journals(OWNER, PROJECT)] == ["rec-a", "rec-b"]
    filesystem.remove_journal(OWNER, PROJECT, "rec-a")
    assert [entry.record_id for entry in filesystem.list_journals(OWNER, PROJECT)] == ["rec-b"]
    assert filesystem.journal_exists(OWNER, PROJECT, "rec-a") is False


def test_removing_a_record_that_is_gone_does_nothing(layout):
    filesystem.remove_journal(OWNER, PROJECT, "never-written")
    filesystem.write_journal(make_record(layout))
    filesystem.remove_journal(OWNER, PROJECT, RECORD)
    filesystem.remove_journal(OWNER, PROJECT, RECORD)
    assert filesystem.journal_exists(OWNER, PROJECT, RECORD) is False


def test_records_of_another_project_are_not_listed(layout):
    filesystem.write_journal(make_record(layout))
    assert filesystem.list_journals(OWNER, "proj-2") == []


@pytest.mark.parametrize("owner, record_id, message", [
    ("nobody", RECORD, "unknown delete journal owner"),
    (OWNER, "", "invalid delete journal id"),
    (OWNER, "../escape", "invalid delete journal id"),
    (OWNER, "a/b", "invalid delete journal id"),
    (OWNER, "-leading-dash", "invalid delete journal id"),
])
def test_unknown_owner_and_unsafe_id_are_refused_before_anything_is_built(layout, owner, record_id, message):
    with pytest.raises(ValueError, match=message):
        make_record(layout, owner=owner, record_id=record_id)


@pytest.mark.parametrize("change, code", [
    (lambda record: record.update(schema=2), "journal_schema"),
    (lambda record: record.update(kind="bogus"), "journal_invalid"),
    (lambda record: record.pop("reason"), "journal_invalid"),
    (lambda record: record.update(project_key="other"), "journal_mismatch"),
    (lambda record: record.update(storage_root="/elsewhere"), "journal_storage_root_changed"),
    (lambda record: record.update(managed_root="/elsewhere/managed"), "journal_invalid"),
    (lambda record: record.update(created_at="2026-01-01T00:00:00"), "journal_invalid"),
    (lambda record: record.update(kind="rollback"), "journal_invalid"),
    (lambda record: record.update(root_identity={"dev": 1, "ino": 0}), "journal_invalid"),
])
def test_damaged_record_is_refused_and_nothing_is_stored(layout, change, code):
    record = make_record(layout)
    change(record)
    assert refused(lambda: filesystem.write_journal(record)) == code
    assert filesystem.journal_exists(OWNER, PROJECT, RECORD) is False


def test_rollback_record_must_name_what_it_plans_to_undo(layout):
    planned = {"owner": OWNER, "id": RECORD, "created_at": "2026-01-01T00:00:00+00:00"}
    record = make_record(layout, kind="rollback", planned=planned)
    assert filesystem.write_journal(record)["planned"] == planned
    wrong = make_record(layout, kind="rollback", record_id="rec-2", planned={**planned, "id": "other"})
    assert refused(lambda: filesystem.write_journal(wrong)) == "journal_invalid"


def test_snapshot_record_must_name_its_token(layout):
    assert refused(lambda: filesystem.write_journal(make_record(layout, owner="snapshot"))) == "journal_parent_invalid"
    parent = {"owner": "token", "id": "token-1"}
    assert filesystem.write_journal(make_record(layout, owner="snapshot", parent=parent))["parent"] == parent


def test_snapshots_are_found_by_their_token_and_a_damaged_one_counts_for_every_token(layout):
    for record_id, token in (("snap-1", "token-1"), ("snap-2", "token-2")):
        parent = {"owner": "token", "id": token}
        filesystem.write_journal(make_record(layout, owner="snapshot", record_id=record_id, parent=parent))
    found = filesystem.pending_journals_for_parent("snapshot", PROJECT, "token", "token-1")
    assert [entry.record_id for entry in found] == ["snap-1"]
    filesystem.journal_path("snapshot", PROJECT, "snap-2").write_text("{broken", encoding="utf-8")
    found = filesystem.pending_journals_for_parent("snapshot", PROJECT, "token", "token-1")
    assert [(entry.record_id, entry.error) for entry in found] == [("snap-1", None), ("snap-2", "journal_unreadable")]


def test_managed_root_that_contains_the_journal_folder_overlaps(layout, storage_root):
    inner = storage_root / "inner"
    inner.mkdir()
    record = make_record((storage_root, inner))
    assert refused(lambda: filesystem.write_journal(record)) == "journal_overlap"


def test_record_survives_a_partial_delete_until_the_owner_removes_it(layout):
    _root, target = layout
    (target / "part.txt").write_text("x", encoding="utf-8")
    record = filesystem.write_journal(make_record(layout))
    (target / "part.txt").unlink()
    assert filesystem.read_journal(OWNER, PROJECT, RECORD) == record
    assert [entry.record_id for entry in filesystem.list_journals(OWNER, PROJECT)] == [RECORD]
    target.rmdir()
    filesystem.remove_journal(OWNER, PROJECT, RECORD)
    assert filesystem.list_journals(OWNER, PROJECT) == []


def test_truncated_record_is_reported_and_never_overwritten(layout):
    record = make_record(layout)
    filesystem.write_journal(record)
    path = filesystem.journal_path(OWNER, PROJECT, RECORD)
    path.write_text('{"schema": 1, "own', encoding="utf-8")
    assert refused(lambda: filesystem.read_journal(OWNER, PROJECT, RECORD)) == "journal_unreadable"
    assert [(entry.record_id, entry.record, entry.error) for entry in filesystem.list_journals(OWNER, PROJECT)] == [
        (RECORD, None, "journal_unreadable")]
    assert refused(lambda: filesystem.write_journal(record)) == "journal_unreadable"
    assert path.read_text(encoding="utf-8") == '{"schema": 1, "own'
    assert filesystem.journal_exists(OWNER, PROJECT, RECORD) is True


def test_leftover_temp_and_lock_files_are_not_records_and_do_not_block_a_new_write(layout):
    folder = filesystem.journal_path(OWNER, PROJECT, RECORD).parent
    folder.mkdir(parents=True)
    (folder / f".{RECORD}.0123456789ab.tmp").write_text("half", encoding="utf-8")
    (folder / f"{RECORD}.lock").write_text("", encoding="utf-8")
    assert filesystem.list_journals(OWNER, PROJECT) == []
    record = filesystem.write_journal(make_record(layout))
    assert [entry.record for entry in filesystem.list_journals(OWNER, PROJECT)] == [record]


def test_file_with_a_bad_name_is_reported_as_damaged(layout):
    filesystem.write_journal(make_record(layout))
    folder = filesystem.journal_path(OWNER, PROJECT, RECORD).parent
    (folder / "bad name.json").write_text("{}", encoding="utf-8")
    entries = {entry.record_id: entry.error for entry in filesystem.list_journals(OWNER, PROJECT)}
    assert entries == {RECORD: None, "bad name": "journal_bad_name"}


def test_identity_of_a_folder_is_recognised_only_for_that_folder(layout):
    root, target = layout
    identity = filesystem.path_identity(target)
    assert filesystem.same_identity(target, identity) is True
    assert filesystem.same_identity(root, identity) is False
    assert filesystem.same_identity(target / "missing", identity) is False
    assert refused(lambda: filesystem.path_identity(target / "missing")) == "identity_unavailable"


@posix_only
def test_linked_journal_folder_is_refused(layout, storage_root, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (storage_root / filesystem.GC_DIR_NAME).symlink_to(elsewhere, target_is_directory=True)
    assert refused(lambda: filesystem.write_journal(make_record(layout))) == "journal_dir_unsafe"
    assert list(elsewhere.iterdir()) == []


@posix_only
def test_linked_record_file_is_refused(layout, tmp_path):
    filesystem.write_journal(make_record(layout))
    path = filesystem.journal_path(OWNER, PROJECT, RECORD)
    copy = tmp_path / "copy.json"
    copy.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    path.unlink()
    path.symlink_to(copy)
    assert refused(lambda: filesystem.read_journal(OWNER, PROJECT, RECORD)) == "journal_unsafe"


def test_second_holder_of_the_same_target_lock_is_turned_away_and_the_lock_is_released(layout):
    with filesystem.journal_lock(OWNER, PROJECT, RECORD, interprocess=False):
        assert refused(lambda: hold(RECORD, interprocess=False)) == "journal_busy"
        with filesystem.journal_lock(OWNER, PROJECT, "rec-other", interprocess=False):
            pass
    hold(RECORD, interprocess=False)


def test_lock_is_released_when_the_work_inside_it_fails(layout):
    with pytest.raises(RuntimeError, match="crashed"):
        with filesystem.journal_lock(OWNER, PROJECT, RECORD, interprocess=False):
            raise RuntimeError("crashed")
    hold(RECORD, interprocess=False)


@posix_only
def test_file_lock_keeps_another_process_style_holder_out_and_leaves_no_lock_file(layout):
    lock_file = filesystem.journal_path(OWNER, PROJECT, RECORD).with_suffix(".lock")
    with filesystem.journal_lock(OWNER, PROJECT, RECORD):
        assert lock_file.is_file()
        with pytest.raises(filesystem.DeleteJournalError) as busy:
            with filesystem.journal_file_lock(OWNER, PROJECT, RECORD):
                pass
        assert busy.value.code == "journal_busy"
    assert not lock_file.exists()
    hold(RECORD, interprocess=True)


def test_lock_without_the_file_lock_creates_no_lock_file(layout):
    lock_file = filesystem.journal_path(OWNER, PROJECT, RECORD).with_suffix(".lock")
    with filesystem.journal_lock(OWNER, PROJECT, RECORD, interprocess=False):
        assert not lock_file.exists()


def test_lock_for_an_unknown_owner_is_refused(layout):
    with pytest.raises(ValueError, match="unknown delete journal owner"):
        with filesystem.journal_lock("nobody", PROJECT, RECORD):
            pass
