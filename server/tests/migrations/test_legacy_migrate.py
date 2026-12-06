"""The one-time legacy migration script: rows carried over from an old database, backup and verification.

``migrate_legacy_data`` is tested on a copy of the fully migrated database, as ``run`` would hand it a
new connection. ``run`` itself is marked as a server bug: the script looks for its schema file one
folder above ``server/``.
"""
import re

import pytest

from flowgate.infra.db.migrations import migrate
from testkit.seed import migrations as migration_seed

REQUIRED_TABLES = {
    "users", "roles", "permissions", "role_permissions", "projects", "project_settings", "groups",
    "sub_groups", "user_project_roles", "documents", "events", "tv_scenarios", "document_types",
    "document_type_templates", "id_counter", "token_blacklist", "refresh_tokens", "workflow_events",
    "numbering_jobs", "system_settings",
}
OLD_DOCUMENT = {"doc_id": "LG.0001-T", "project": "LEG", "module": "", "type": "T", "seq_num": 1,
                "title": "Old title", "status": "open", "created_at": "2020-01-01T00:00:00+09:00",
                "updated_at": "2020-01-02T00:00:00+09:00"}
OLD_GROUP = {"group_id": "LG.0001", "project": "LEG", "module": "", "title": "Old flow", "priority": "high",
             "status": "CLOSED", "created_at": "2020-01-01T00:00:00+09:00", "closed_at": "2020-02-01T00:00:00+09:00"}

SCHEMA_PATH_BUG = pytest.mark.xfail(
    strict=True, raises=FileNotFoundError,
    reason="server bug: migrate.py takes parents[3] (server/flowgate) as server/, so 001_flowgate_schema.sql is not found")


@pytest.fixture
def carry_over(sqlite_latest, tmp_path):
    """Calls ``migrate_legacy_data`` with a legacy database holding the given rows; returns the target path."""
    def run(**tables):
        legacy = migration_seed.legacy_database(tmp_path / "legacy.db", **tables)
        migration_seed.carry_over_legacy_rows(legacy, sqlite_latest.path)
        return sqlite_latest.path
    return run


def test_legacy_documents_are_carried_over_with_their_project(carry_over, capsys):
    target = carry_over(documents=[OLD_DOCUMENT, {"doc_id": "LG.0002-R", "project": None}])

    rows = migration_seed.sqlite_rows(
        target, "SELECT doc_id, project_id, module, type_code, seq, title, status, created_at FROM documents "
                "WHERE doc_id LIKE 'LG.%' ORDER BY doc_id")
    assert rows[0]["created_at"] == "2020-01-01T00:00:00+09:00" and rows[1]["created_at"]
    assert [{key: value for key, value in row.items() if key != "created_at"} for row in rows] == [
        {"doc_id": "LG.0001-T", "project_id": "LEG", "module": "none", "type_code": "T", "seq": 1,
         "title": "Old title", "status": "open"},
        {"doc_id": "LG.0002-R", "project_id": "LEGACY", "module": "none", "type_code": "R", "seq": 0,
         "title": "(migration)", "status": "draft"}]
    assert "[migrate] documents: 2/2 rows migrated" in capsys.readouterr().out
    projects = migration_seed.sqlite_rows(
        target, "SELECT project_id, project_name FROM projects WHERE project_id IN ('LEG', 'LEGACY') ORDER BY 1")
    assert projects == [{"project_id": "LEG", "project_name": "LEG"},
                        {"project_id": "LEGACY", "project_name": "LEGACY"}]


def test_legacy_group_is_carried_over_and_an_empty_module_becomes_none(carry_over):
    target = carry_over(groups=[OLD_GROUP])

    assert migration_seed.sqlite_rows(
        target, "SELECT group_id, project_id, module, title, priority, status, closed_at FROM groups "
                "WHERE group_id = 'LG.0001'") == [
        {"group_id": "LG.0001", "project_id": "LEG", "module": "none", "title": "Old flow", "priority": "high",
         "status": "CLOSED", "closed_at": "2020-02-01T00:00:00+09:00"}]


def test_legacy_events_follow_their_documents_and_default_their_type(carry_over):
    target = carry_over(documents=[OLD_DOCUMENT], events=[
        {"doc_id": "LG.0001-T", "event_type": "approved", "note": "kept"}, {"doc_id": "LG.0001-T"}])

    rows = migration_seed.sqlite_rows(
        target, "SELECT event_type, note FROM events WHERE doc_id = 'LG.0001-T' ORDER BY event_id")
    assert rows == [{"event_type": "approved", "note": "kept"}, {"event_type": "legacy", "note": None}]


def test_empty_legacy_tables_add_no_rows(carry_over):
    before = migration_seed.sqlite_rows(carry_over(), "SELECT COUNT(*) AS n FROM documents")

    assert before == [{"n": 0}]


@SCHEMA_PATH_BUG
def test_new_target_gets_the_base_schema_and_reports_completion(tmp_path, capsys):
    target = tmp_path / "new.db"

    migrate.run(str(target))

    rows = migration_seed.sqlite_rows(target, "SELECT name FROM sqlite_master WHERE type = 'table'")
    assert REQUIRED_TABLES <= {row["name"] for row in rows}
    assert "[done] Migration complete" in capsys.readouterr().out


@SCHEMA_PATH_BUG
def test_missing_folder_of_the_target_is_created(tmp_path):
    target = tmp_path / "storage" / "deeper" / "new.db"

    migrate.run(str(target))

    assert target.is_file()


@SCHEMA_PATH_BUG
def test_existing_target_is_backed_up_and_keeps_its_rows(tmp_path):
    legacy = migration_seed.legacy_database(tmp_path / "legacy.db", documents=[OLD_DOCUMENT])
    target = tmp_path / "new.db"
    migrate.run(str(target), str(legacy))
    assert list(tmp_path.glob("new_bak_*.db")) == []

    migrate.run(str(target))

    backups = list(tmp_path.glob("new_bak_*.db"))
    assert len(backups) == 1 and backups[0].stat().st_size > 0
    assert migration_seed.sqlite_rows(target, "SELECT doc_id FROM documents") == [{"doc_id": "LG.0001-T"}]


def test_backup_of_a_missing_file_is_none_and_of_an_existing_one_is_a_copy(tmp_path):
    source = tmp_path / "data.db"

    assert migrate.backup_db(source) is None

    source.write_bytes(b"content")
    backup = migrate.backup_db(source)
    assert re.fullmatch(r"data_bak_\d{8}_\d{6}\.db", backup.name)
    assert backup.read_bytes() == b"content"


def test_verification_fails_on_a_database_without_the_base_tables(tmp_path, capsys):
    with migration_seed.sqlite_connection(tmp_path / "empty.db") as conn:
        assert migrate.verify(conn) is False

    assert "Missing tables" in capsys.readouterr().err


def test_verification_passes_on_a_migrated_database_and_lists_its_tables(sqlite_latest):
    with migration_seed.sqlite_connection(sqlite_latest.path) as conn:
        assert migrate.verify(conn) is True
        assert REQUIRED_TABLES <= migrate.get_existing_tables(conn)


def test_timestamps_are_written_in_japan_standard_time():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+09:00", migrate.now_iso())
