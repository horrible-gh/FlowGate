"""db_migration.target: which database the settings mean, and the check of the connected schema (no server here)."""
import os

import pytest

from db_migration import target as db_target
from db_migration.target import BootstrapDBError, Target, WrongTargetError

DB_ENV = ("DB_TYPE", "DB_PATH", "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_DATABASE", "DB_SCHEMA")
POSTGRES = Target("postgres", host="db.example", port=5432, user="flow", password="hidden-value", database="flow")


class SchemaConnection:
    """A PostgreSQL connection in ``schema`` that also finds ``elsewhere``: ``(table, schema)`` rows of other schemas."""

    class info:
        host = "/run/postgresql"

    def __init__(self, schema, elsewhere=()):
        self.answers = [[(schema,)], list(elsewhere)]
        self.sent = []
        self.rolled_back = False

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        self.sent.append(sql)
        self.rows = self.answers.pop(0)

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows

    def close(self):
        pass

    def rollback(self):
        self.rolled_back = True


@pytest.fixture
def env(monkeypatch):
    for name in DB_ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch.setenv


# ── settings ────────────────────────────────────────────────────────────────

def test_environment_wins_over_the_env_file_and_a_blank_value_still_hides_it(env, tmp_path):
    (tmp_path / ".env").write_text("DB_TYPE=postgres\nDB_HOST=file.example\nDB_USER=file\nSECRET_KEY=x\n", encoding="utf-8")
    env("DB_HOST", "environment.example")
    env("DB_USER", "")

    assert db_target.read_settings(str(tmp_path)) == {
        "DB_TYPE": "postgres", "DB_HOST": "environment.example", "DB_USER": ""}


def test_lower_case_key_counts_as_it_does_for_the_server(env, tmp_path):
    (tmp_path / ".env").write_text("db_path=lower.db\n", encoding="utf-8")

    assert db_target.resolve(db_target.read_settings(str(tmp_path)), "/srv").path == os.path.join("/srv", "lower.db")


@pytest.mark.parametrize("names", [("DB_PATH", "db_path"), ("db_path", "DB_PATH")])
def test_upper_case_key_wins_over_other_spellings_in_any_order(names):
    assert db_target.database_values({name: name for name in names}) == {"DB_PATH": "DB_PATH"}


def test_reference_in_the_env_file_means_the_environment_first(env, tmp_path):
    (tmp_path / ".env").write_text("DB_HOST=file\nDB_USER=file\nDB_PATH=${DB_HOST}-${DB_USER}.db\n", encoding="utf-8")
    env("DB_HOST", "environment")

    assert db_target.read_settings(str(tmp_path))["DB_PATH"] == "environment-file.db"


@pytest.mark.parametrize("values", [{}, {"DB_PATH": ""}, {"DB_PATH": "  "}])
def test_blank_path_is_the_default_file_of_the_server_folder(values):
    assert db_target.resolve(values, "/srv").path == os.path.join("/srv", "flowgate.db")


def test_relative_path_starts_at_the_server_folder(tmp_path):
    assert db_target.resolve({"DB_PATH": "data/a.db"}, "/srv").path == os.path.join("/srv", "data/a.db")
    absolute = str(tmp_path / "a.db")
    assert db_target.resolve({"DB_PATH": absolute}, "/srv").path == absolute


@pytest.mark.parametrize("raw", ["", "0", " "])
@pytest.mark.parametrize("kind,host,port", [("mysql", "localhost", 3306), ("postgres", "", 5432)])
def test_blank_host_and_port_are_the_defaults_of_the_driver_and_the_engine(kind, host, port, raw):
    target = db_target.resolve({"DB_TYPE": kind, "DB_HOST": " ", "DB_PORT": raw}, "/srv")

    assert (target.host, target.port) == (host, port)


def test_arguments_win_over_every_setting():
    values = {"DB_TYPE": "postgres", "DB_PATH": "setting.db"}

    assert db_target.resolve(values, "/srv", db_type="sqlite3", path="/data/given.db") == Target(
        "sqlite", path="/data/given.db")


def test_port_that_is_not_a_number_is_refused_for_the_server_engines_only():
    with pytest.raises(BootstrapDBError, match="DB_PORT='x' is not an integer"):
        db_target.resolve({"DB_TYPE": "mysql", "DB_PORT": "x"}, "/srv")
    assert db_target.resolve({"DB_TYPE": "sqlite", "DB_PORT": "x"}, "/srv").kind == "sqlite"


def test_description_never_holds_the_password():
    assert POSTGRES.describe() == "postgres:db.example:5432/flow"
    assert "hidden-value" not in repr(POSTGRES)


def test_description_of_a_file_follows_links(tmp_path):
    (tmp_path / "real").mkdir()
    try:
        (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    except OSError:
        pytest.skip("links need privileges on Windows")

    assert Target("sqlite", path=str(tmp_path / "link" / "a.db")).describe() == (
        f"sqlite:{os.path.realpath(tmp_path / 'real' / 'a.db')}")


# ── schema ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("expected", ["", "app"])
def test_connection_in_the_expected_schema_gives_the_real_schema(expected):
    connection = SchemaConnection("app")

    seen = db_target.check_schema(connection, Target("postgres", port=5432, database="flow", schema=expected))

    assert seen.describe() == "postgres:/run/postgresql:5432/flow schema=app"
    assert connection.rolled_back
    assert all(sql.startswith("SELECT ") for sql in connection.sent)


def test_configured_host_is_kept_in_the_description():
    assert db_target.check_schema(SchemaConnection("public"), POSTGRES).describe() == (
        "postgres:db.example:5432/flow schema=public")


def test_other_schema_than_the_configured_one_is_refused_naming_both():
    with pytest.raises(WrongTargetError, match="DB_SCHEMA=app, but the connection is in schema public") as caught:
        db_target.check_schema(SchemaConnection("public"), Target("postgres", schema="app"))

    assert "search_path of the database account" in str(caught.value)


def test_tables_found_outside_the_connected_schema_are_refused():
    connection = SchemaConnection("app", [("documents", "public"), ("migrations", "public")])

    with pytest.raises(WrongTargetError, match="in schema app, but it finds public.documents, public.migrations"):
        db_target.check_schema(connection, Target("postgres"))


@pytest.mark.parametrize("schema,option", [
    ("app", '"app"'), ("App", '"App"'), ("my app", '"my\\ app"'), ('a"b\\c', '"a""b\\\\c"')])
def test_schema_name_is_quoted_for_the_connection_options(schema, option):
    assert db_target.search_path_option(schema) == option


def test_account_without_a_usable_schema_is_refused():
    with pytest.raises(WrongTargetError, match="no usable schema"):
        db_target.check_schema(SchemaConnection(None), Target("postgres"))


@pytest.mark.parametrize("kind", ["sqlite", "mysql"])
def test_other_engines_are_not_asked_for_a_schema(kind):
    target = Target(kind, schema="ignored")

    assert db_target.check_schema(None, target) is target
