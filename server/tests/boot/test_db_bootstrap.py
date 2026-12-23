"""db_bootstrap: engine-neutral database access for installation and readiness checks (no migrations here)."""
import os

import pytest

import db_bootstrap
from testkit import seed

DB_ENV = ("DB_TYPE", "DB_PATH", "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_DATABASE", "DB_SCHEMA")


@pytest.fixture
def env(monkeypatch):
    """Every database variable absent; ``env(NAME=value)`` sets some."""
    for name in DB_ENV:
        monkeypatch.delenv(name, raising=False)

    def set_values(**values):
        for name, value in values.items():
            monkeypatch.setenv(name, value)
    return set_values


@pytest.mark.parametrize("raw,kind", [
    ("sqlite", "sqlite"), ("sqlite3", "sqlite"), ("local", "sqlite"), ("", "sqlite"), ("  SQLite3 ", "sqlite"),
    ("mysql", "mysql"), ("MariaDB", "mysql"), ("postgres", "postgres"), ("PostgreSQL", "postgres"),
])
def test_database_type_spellings_collapse_to_three_engines(raw, kind):
    assert db_bootstrap.resolve_db_type(raw) == kind


def test_database_type_defaults_to_the_environment_and_then_to_sqlite(env):
    assert db_bootstrap.resolve_db_type() == "sqlite"
    env(DB_TYPE="postgresql")
    assert db_bootstrap.resolve_db_type() == "postgres"


def test_database_type_is_read_in_any_letter_case(env, monkeypatch):
    monkeypatch.setenv("db_type", "mysql")
    assert db_bootstrap.resolve_db_type() == "mysql"
    env(DB_TYPE="postgres")
    assert db_bootstrap.resolve_db_type() == "postgres"
    assert db_bootstrap.resolve_db_type("sqlite3") == "sqlite"


def test_unsupported_database_type_is_refused():
    with pytest.raises(db_bootstrap.BootstrapDBError, match="Unsupported DB_TYPE='oracle'"):
        db_bootstrap.resolve_db_type("oracle")


def test_sqlite_path_is_relative_to_the_base_folder_unless_absolute(env, tmp_path):
    assert db_bootstrap.sqlite_db_path(str(tmp_path)) == os.path.join(str(tmp_path), "flowgate.db")
    env(DB_PATH="")
    assert db_bootstrap.sqlite_db_path(str(tmp_path)) == os.path.join(str(tmp_path), "flowgate.db")
    env(DB_PATH="data/other.db")
    assert db_bootstrap.sqlite_db_path(str(tmp_path)) == os.path.join(str(tmp_path), "data/other.db")
    absolute = str(tmp_path / "absolute.db")
    env(DB_PATH=absolute)
    assert db_bootstrap.sqlite_db_path("/ignored") == absolute


def test_placeholders_are_translated_for_the_server_engines_only():
    sql = "SELECT * FROM users WHERE a = ? AND b = ?"

    assert db_bootstrap.q(sql, "sqlite") == sql
    assert db_bootstrap.q(sql, "mysql") == "SELECT * FROM users WHERE a = %s AND b = %s"
    assert db_bootstrap.q(sql, "postgres") == "SELECT * FROM users WHERE a = %s AND b = %s"


def test_question_mark_inside_a_string_literal_is_kept():
    assert db_bootstrap.q("SELECT '?' AS mark, ? AS value", "postgres") == "SELECT '?' AS mark, %s AS value"


def test_role_list_expression_follows_the_engine():
    assert db_bootstrap.role_aggregate("postgres") == "STRING_AGG(upr.role_id, ',')"
    assert db_bootstrap.role_aggregate("sqlite") == db_bootstrap.role_aggregate("mysql") == "GROUP_CONCAT(upr.role_id)"


def test_migration_folder_follows_the_engine():
    assert [db_bootstrap.migrations_dirname(kind) for kind in ("sqlite", "mysql", "postgres")] == ["sqlite", "mysql", "postgres"]


def test_target_description_names_the_database(env, tmp_path):
    env(DB_PATH="x.db", DB_HOST="db.example", DB_PORT="6543", DB_DATABASE="flow")

    assert db_bootstrap.describe_target("sqlite", str(tmp_path)) == f"sqlite:{tmp_path}/x.db"
    assert db_bootstrap.describe_target("postgres", "") == "postgres:db.example:6543/flow"
    assert db_bootstrap.describe_target("mysql", "") == "mysql:db.example:6543/flow"


def test_target_description_uses_the_defaults_the_driver_connects_with(env):
    assert db_bootstrap.describe_target("postgres", "") == "postgres:(driver default):5432/"
    assert db_bootstrap.describe_target("mysql", "") == "mysql:localhost:3306/"


def test_target_description_of_unusable_settings_says_why(env):
    env(DB_PORT="not-a-port")

    assert db_bootstrap.describe_target("postgres", "") == "postgres (DB_PORT='not-a-port' is not an integer.)"


# ââ connections âââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_missing_sqlite_file_is_not_created_by_connecting(env, tmp_path):
    env(DB_PATH="never-created.db")

    with pytest.raises(db_bootstrap.BootstrapDBError, match="DB file not found"):
        db_bootstrap.connect("sqlite", str(tmp_path))

    assert not (tmp_path / "never-created.db").exists()


def test_read_only_connection_reads_the_migrated_database_and_cannot_write(store, env, db_path):
    env(DB_PATH=str(db_path))
    user = seed.users.create_user()
    connection = db_bootstrap.connect("sqlite", "", readonly=True)
    try:
        found = db_bootstrap.one(db_bootstrap.execute(connection, "sqlite", "SELECT username FROM users WHERE user_id = ?",
                                                      [user["user_id"]]))
        with pytest.raises(Exception, match="readonly"):
            db_bootstrap.execute(connection, "sqlite", "DELETE FROM users WHERE user_id = ?", [user["user_id"]])
    finally:
        connection.close()

    assert found == {"username": user["username"]}


@pytest.mark.parametrize("name", ["a%20b.db", "a b%.db", "a#b.db", pytest.param(
    "a?mode=memory.db", marks=pytest.mark.skipif(os.name == "nt", reason="not a file name on Windows"))])
def test_read_only_connection_opens_the_file_of_exactly_that_name(env, tmp_path, name):
    env(DB_PATH=name)
    (tmp_path / name).touch()
    written = db_bootstrap.connect("sqlite", str(tmp_path))
    db_bootstrap.execute(written, "sqlite", "CREATE TABLE marker (x INTEGER)")
    written.commit()
    written.close()

    connection = db_bootstrap.connect("sqlite", str(tmp_path), readonly=True)
    try:
        found = db_bootstrap.rows(db_bootstrap.execute(connection, "sqlite", "SELECT name FROM sqlite_master"))
    finally:
        connection.close()

    assert found == [{"name": "marker"}]


def test_rows_are_plain_dicts_and_a_statement_without_rows_gives_none(store, env, db_path):
    env(DB_PATH=str(db_path))
    connection = db_bootstrap.connect("sqlite", "", readonly=True)
    try:
        cursor = db_bootstrap.execute(connection, "sqlite", "SELECT role_id FROM roles WHERE role_id = ?", ["role_viewer"])
        empty = db_bootstrap.execute(connection, "sqlite", "SELECT role_id FROM roles WHERE role_id = ?", ["no-such-role"])
        listed = db_bootstrap.rows(cursor)
        nothing = db_bootstrap.one(empty)
    finally:
        connection.close()

    assert listed == [{"role_id": "role_viewer"}]
    assert nothing is None


def test_project_role_grant_is_replaced_not_duplicated(store, env, db_path, admin_user):
    env(DB_PATH=str(db_path))
    project = seed.projects.create_project(admin_user)
    member = seed.users.create_user()
    connection = db_bootstrap.connect("sqlite", "")
    try:
        db_bootstrap.upsert_user_project_role(connection, "sqlite", (member["user_id"], project["project_id"], "role_viewer", "2026-01-05"))
        db_bootstrap.upsert_user_project_role(connection, "sqlite", (member["user_id"], project["project_id"], "role_worker", "2026-01-06"))
        connection.commit()
        granted = db_bootstrap.rows(db_bootstrap.execute(
            connection, "sqlite", "SELECT role_id, granted_at FROM user_project_roles WHERE user_id = ? AND project_id = ?",
            [member["user_id"], project["project_id"]]))
    finally:
        connection.close()

    assert granted == [{"role_id": "role_worker", "granted_at": "2026-01-06"}]


@pytest.mark.parametrize("kind", ["mysql", "postgres"])
def test_server_engines_need_a_database_name(env, kind):
    with pytest.raises(db_bootstrap.BootstrapDBError, match="DB_DATABASE is required"):
        db_bootstrap.connect(kind, "")


@pytest.mark.parametrize("kind", ["mysql", "postgres"])
def test_port_that_is_not_a_number_is_refused_before_any_connection(env, kind):
    env(DB_DATABASE="flow", DB_PORT="not-a-port")

    with pytest.raises(db_bootstrap.BootstrapDBError, match="DB_PORT='not-a-port' is not an integer"):
        db_bootstrap.connect(kind, "")
