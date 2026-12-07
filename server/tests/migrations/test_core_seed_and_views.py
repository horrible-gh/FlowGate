"""Seeded rows and views of the latest schema: the progress views, the system roles and the work plan type."""
import pytest

from testkit import db as testdb
from testkit.seed import migrations_core_schema as core
from testkit.seed import migrations_probe as probe

SYSTEM_ROLES = {"role_admin", "role_manager", "role_worker", "role_viewer"}


@pytest.fixture(scope="module")
def database(latest_sqlite_file, tmp_path_factory):
    with probe.latest_scratch(testdb.db_kind(), tmp_path_factory.mktemp("core-seed"), latest_sqlite_file) as scratch:
        yield scratch


def test_test_verification_progress_views_exist(database):
    assert {"v_tv_progress", "v_tv_open"} <= core.view_names(database)


def test_system_roles_are_seeded(database):
    rows = database.query("SELECT role_id FROM roles WHERE is_system = 1")

    assert SYSTEM_ROLES <= {row["role_id"] for row in rows}


def test_work_plan_type_is_an_active_general_system_type(database):
    rows = database.query("SELECT series, is_system, is_active FROM document_types "
                          "WHERE project_id IS NULL AND type_code = 'WP'")

    assert [(row["series"], bool(row["is_system"]), bool(row["is_active"])) for row in rows] == [
        ("general", True, True)]


def test_progress_view_lists_a_verification_document_that_has_no_scenarios(database):
    database.add_project("p_view")
    core.add_tv_document(database, "p_view", "tv_view")

    rows = database.query("SELECT scenario_total FROM v_tv_progress WHERE doc_id = ?", ["tv_view"])

    assert [row["scenario_total"] for row in rows] == [0]
