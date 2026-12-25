"""An empty database reaches the latest schema through the product's revisions, on every engine."""
import pytest

from db_migration.revisions import read_revisions
from testkit.seed import migrations as migration_seed
from testkit.seed.migrations import CORE_TABLES
from testkit.seed.migrations_core_schema import RETIRED_ROWS


def test_empty_database_is_installed_to_the_newest_version_and_records_every_old_file(empty_database, database_kind):
    applied = empty_database.install()

    assert set(applied) == read_revisions().known
    versions = empty_database.query("SELECT version_num FROM alembic_version")
    assert tuple(row["version_num"] for row in versions) == read_revisions().heads
    assert empty_database.applied_files() == migration_seed.migration_names(database_kind)


def test_second_boot_applies_nothing_and_leaves_the_schema_alone(latest_database):
    schema = latest_database.schema()
    applied = latest_database.applied_files()

    assert latest_database.install() == []

    assert latest_database.applied_files() == applied
    assert latest_database.schema() == schema


def test_latest_schema_holds_the_core_tables(latest_database):
    tables = set(latest_database.schema()["tables"])

    assert sorted(set(CORE_TABLES) - tables) == []


def test_latest_schema_matches_the_tables_the_files_and_revisions_declare_without_the_retired_ones(latest_database):
    installed = migration_seed.installed_tables(latest_database.kind)

    assert set(RETIRED_ROWS) <= migration_seed.declared_tables(latest_database.kind) - installed
    assert set(latest_database.schema()["tables"]) - {"migrations", "alembic_version"} == installed


def test_latest_schema_has_no_row_that_breaks_a_foreign_key(latest_database):
    assert latest_database.foreign_key_violations() == []


def test_system_document_types_include_the_work_plan_and_change_proposal_types(latest_database):
    rows = latest_database.query(
        "SELECT type_code FROM document_types WHERE project_id IS NULL AND is_system = 1")

    assert {"WP", "T2", "TR2"} <= {row["type_code"] for row in rows}


def test_work_plan_type_has_korean_japanese_and_english_names(latest_database):
    rows = latest_database.query(
        "SELECT n.locale AS locale FROM document_type_names n "
        "JOIN document_types t ON t.id = n.document_type_id "
        "WHERE t.type_code = 'WP' AND t.project_id IS NULL")

    assert {"ko", "ja", "en"} <= {row["locale"] for row in rows}


@pytest.mark.parametrize(("table", "minimum"), [("permissions", 27), ("system_settings", 5), ("roles", 1)])
def test_seeded_tables_are_not_empty(latest_database, table, minimum):
    count = latest_database.query(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]

    assert count >= minimum


@pytest.mark.parametrize(("table", "adder"), [("documents", "add_document"), ("groups", "add_group")])
def test_status_column_accepts_a_known_status_and_refuses_an_unknown_one(latest_database, table, adder):
    latest_database.add_project("p_status")
    add = getattr(latest_database, adder)

    add("p_status", "known", "draft" if table == "documents" else "OPEN")
    with pytest.raises(latest_database.rejection):
        add("p_status", "unknown", "invalid_status")

    assert [row["n"] for row in latest_database.query(
        f"SELECT COUNT(*) AS n FROM {table} WHERE project_id = ?", ["p_status"])] == [1]


def test_project_settings_follow_their_project_when_it_is_deleted(latest_database):
    latest_database.add_project("p_cascade")
    latest_database.add_project_settings("p_cascade")

    latest_database.delete_project("p_cascade")

    assert latest_database.query("SELECT 1 AS n FROM project_settings WHERE project_id = ?", ["p_cascade"]) == []
