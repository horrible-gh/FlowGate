"""The first revision makes the database that the migration files of the previous method make."""
import os
import re
import shutil
from datetime import datetime, timedelta, timezone

import pytest
from alembic.script import ScriptDirectory

from db_migration.compare import compare_database, read_structure, structure_differences
from db_migration.engine import create_migration_engine
from db_migration.errors import MigrationError, RevisionFailed
from db_migration.revisions import SCRIPT_LOCATION, alembic_config, read_revisions
from db_migration.runner import run_revisions
from db_migration.state import State, judge_database, read_catalog
from db_migration.target import Target
from testkit import db as testdb
from testkit.plugin import limits
from testkit.seed import migrations as migration_seed
from tools import build_db_baseline, legacy_sql

KIND = testdb.db_kind()
EXTRACTED = ("sqlite", "postgres")
TIME = re.compile(r"\d{4}-\d\d-\d\d([ T])\d\d:\d\d:\d\d(?:\.(\d+))?(Z|[+-]\d\d(?::\d\d)?)?")
# The only columns that hold the time of the installation; every other value is compared as it is.
INSTALL_TIMES = {
    "document_types": {"created_at", "updated_at"},
    "engine_recipes": {"created_at", "updated_at"},
    "gate_data_migrations": {"applied_at"},
    "migrations": {"applied_at"},
    "permissions": {"created_at"},
    "projects": {"created_at", "updated_at"},
    "rbac_migrations": {"started_at", "finished_at", "updated_at"},
    "rbac_state": {"updated_at"},
    "roles": {"created_at", "updated_at"},
    "system_settings": {"updated_at"},
    "users": {"created_at", "updated_at"},
    "workspaces": {"created_at", "updated_at"},
}


def baseline(location=SCRIPT_LOCATION):
    return ScriptDirectory.from_config(alembic_config(location)).get_revision("baseline").module


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


def install(scratch, location=SCRIPT_LOCATION) -> Target:
    target = target_of(scratch)
    run_revisions(create_migration_engine(target), "baseline", location)
    return target


def judged(target):
    created = baseline().created_objects(target.kind)
    return judge_database(target, read_revisions(), baseline_rows=created, missing_files=lambda names: [],
                          differences=lambda names: [])


@pytest.fixture(scope="module")
def engine_kind():
    if KIND not in EXTRACTED:
        pytest.skip("MariaDB has no database of the previous method to compare with")
    return KIND


@pytest.fixture(scope="module")
def databases(engine_kind, tmp_path_factory):
    """The files applied by ``sqloader`` and by the tool, and the baseline; no test changes them."""
    folder = tmp_path_factory.mktemp("databases")
    with (migration_seed.open_scratch(engine_kind, folder) as by_sqloader,
          migration_seed.open_scratch(engine_kind, folder) as by_tool,
          migration_seed.open_scratch(engine_kind, folder) as by_baseline):
        with limits.session_prep():
            by_sqloader.migrate()
            if engine_kind == "sqlite":
                legacy_sql.apply_to_sqlite(by_tool.path)
            else:
                legacy_sql.apply_to_postgres(by_tool.connection)
            install(by_baseline)
        yield {"sqloader": by_sqloader, "tool": by_tool, "baseline": by_baseline}


@pytest.fixture
def empty(engine_kind, tmp_path):
    with migration_seed.open_scratch(engine_kind, tmp_path) as scratch:
        yield scratch


def install_time_form(value):
    """How a time of the last hours is stored, without the moment itself; any other value as it is."""
    found = TIME.fullmatch(str(value)) if isinstance(value, (str, datetime)) else None
    if not found:
        return value
    age = datetime.fromisoformat(str(value)[:19]) - datetime.now(timezone.utc).replace(tzinfo=None)
    half_hours_from_utc = round(age / timedelta(minutes=30))
    if abs(half_hours_from_utc) > 30:
        return value
    separator, decimals, zone = found.groups(default="")
    if decimals and separator == " " and zone not in ("", "Z"):
        # PostgreSQL drops the last zeros when it turns CURRENT_TIMESTAMP into text.
        decimals = decimals.ljust(6, "0")
    return type(value).__name__, separator, len(decimals), zone, half_hours_from_utc


def compared(table, row) -> dict:
    listed = INSTALL_TIMES.get(table, ())
    return {name: install_time_form(value) if name in listed else value for name, value in row.items()}


def tables_of(scratch) -> list:
    return sorted(set(scratch.schema()["tables"]) - {"alembic_version"})


def rows_of(scratch) -> dict:
    return {table: sorted(repr(compared(table, row)) for row in scratch.query(f'SELECT * FROM "{table}"'))
            for table in tables_of(scratch)}


def columns_of(scratch) -> dict:
    """The columns of each table in their order, which the comparison of structures leaves out."""
    if scratch.kind == "sqlite":
        return {table: [row["name"] for row in scratch.query(f'PRAGMA table_info("{table}")')]
                for table in tables_of(scratch)}
    found = {table: [] for table in tables_of(scratch)}
    for row in scratch.query("SELECT table_name, column_name FROM information_schema.columns "
                             "WHERE table_schema = 'public' ORDER BY table_name, ordinal_position"):
        if row["table_name"] in found:
            found[row["table_name"]].append(row["column_name"])
    return found


def next_numbers(scratch) -> dict:
    if scratch.kind == "sqlite":
        return {row["name"]: row["seq"] + 1 for row in scratch.query("SELECT name, seq FROM sqlite_sequence")}
    numbers = {}
    for row in scratch.query("SELECT seqrelid::regclass::text AS name, seqincrement AS step FROM pg_sequence"):
        state = scratch.query(f"SELECT last_value, is_called FROM {row['name']}")[0]
        numbers[row["name"]] = state["last_value"] + (row["step"] if state["is_called"] else 0)
    return numbers


def test_tool_makes_the_structure_sqloader_makes(databases):
    made, expected = (read_structure(target_of(databases[name])) for name in ("tool", "sqloader"))

    assert len(expected.definitions) > 1000
    assert structure_differences(expected, made) == []


@pytest.mark.parametrize("other", ["sqloader", "baseline"])
@pytest.mark.parametrize("read", [rows_of, columns_of, next_numbers])
def test_rows_column_order_and_next_numbers_are_the_same(databases, other, read):
    expected, actual = read(databases["tool"]), read(databases[other])

    assert {name for name in expected.keys() | actual.keys() if expected.get(name) != actual.get(name)} == set()
    assert any(expected.values())


@pytest.mark.parametrize("name", ["sqloader", "tool", "baseline"])
def test_the_listed_columns_and_no_other_hold_the_time_of_the_installation(databases, name):
    found = {}
    for table in tables_of(databases[name]):
        for row in databases[name].query(f'SELECT * FROM "{table}"'):
            for column, value in row.items():
                if install_time_form(value) != value:
                    found.setdefault(table, set()).add(column)

    assert found == INSTALL_TIMES


@pytest.mark.parametrize("table, column, before, after, same", [
    ("gate_data_migrations", "applied_at", (0, "T%H:%M:%S.123Z"), (1, "T%H:%M:%S.456Z"), True),
    ("gate_data_migrations", "applied_at", (0, "T%H:%M:%S.123Z"), (0, "T%H:%M:%S.123456Z"), False),
    ("gate_data_migrations", "applied_at", (0, "T%H:%M:%S.123Z"), (0, "T%H:%M:%SZ"), False),
    ("gate_data_migrations", "applied_at", (0, "T%H:%M:%S.123Z"), (0, " %H:%M:%S.123Z"), False),
    ("gate_data_migrations", "applied_at", (0, "T%H:%M:%S.123Z"), (0, "T%H:%M:%S.123+00:00"), False),
    ("gate_data_migrations", "applied_at", (0, "T%H:%M:%S.123Z"), (540, "T%H:%M:%S.123Z"), False),
    ("gate_data_migrations", "applied_at", (0, "T%H:%M:%S.123Z"), (-60 * 24 * 90, "T%H:%M:%S.123Z"), False),
    ("roles", "created_at", (0, " %H:%M:%S.123456+00"), (0, " %H:%M:%S.12345+00"), True),
    ("roles", "created_at", (0, " %H:%M:%S.123456+00"), (0, " %H:%M:%S+00"), False),
    ("roles", "created_at", (0, " %H:%M:%S.123456+00"), (0, " %H:%M:%S"), False),
    ("document_type_templates", "uploaded_at", (0, "T%H:%M:%S+00:00"), (1, "T%H:%M:%S+00:00"), False),
    ("document_type_templates", "uploaded_at", (0, "T%H:%M:%SZ"), (0, "T%H:%M:%S.000Z"), False),
])
def test_comparison_of_rows_leaves_out_only_the_moment_of_the_installation(
        databases, table, column, before, after, same):
    row, now = databases["baseline"].query(f'SELECT * FROM "{table}"')[0], datetime.now(timezone.utc)
    assert column in row
    first, second = ({**row, column: (now + timedelta(minutes=minutes)).strftime(f"%Y-%m-%d{form}")}
                     for minutes, form in (before, after))

    assert (compared(table, first) == compared(table, second)) is same


@pytest.mark.parametrize("name", ["sqloader", "tool", "baseline"])
def test_comparison_of_a_handover_finds_no_difference(databases, name):
    comparison = compare_database(target_of(databases[name]), baseline().statements(KIND))

    assert [str(difference) for difference in comparison.differences] == []
    assert comparison.warnings == ()


def test_installed_database_holds_what_the_revision_says_it_creates(databases):
    target = target_of(databases["baseline"])
    created = baseline().created_objects(KIND)
    _seen, catalog = read_catalog(target, created)
    counts = {table: len(rows) for table, rows in rows_of(databases["baseline"]).items()}

    assert set(created) == set(catalog.objects) - {"alembic_version"}
    assert {name: count for name, count in created.items() if name in counts} == counts
    assert catalog.versions == ("baseline",)


def test_every_file_of_the_previous_method_is_recorded(databases):
    assert databases["baseline"].applied_files() == migration_seed.migration_names(KIND)


@pytest.mark.parametrize("file, at", [("schema.sql", 0.5), ("data.sql", 0.5), ("data.sql", 1.0)])
def test_failure_on_the_way_leaves_nothing_and_the_next_try_succeeds(empty, tmp_path, file, at):
    location = tmp_path / "alembic"
    shutil.copytree(SCRIPT_LOCATION, location, ignore=shutil.ignore_patterns("__pycache__"))
    path, separator = location / "baseline" / KIND / file, baseline().SEPARATOR
    statements = path.read_text(encoding="utf-8").split(separator)
    statements.insert(int(len(statements) * at), "SELECT no_such_function();")
    path.write_text(separator.join(statements), encoding="utf-8")

    with pytest.raises(RevisionFailed, match="no_such_function"):
        install(empty, location)

    _seen, catalog = read_catalog(target_of(empty), {})
    assert set(catalog.objects) <= {"alembic_version"}
    assert not catalog.versions
    assert judged(target_of(empty)).state is State.EMPTY
    assert judged(install(empty)).version == "baseline"


def test_ledger_without_rows_does_not_stop_the_installation(empty):
    empty.create_ledger([])
    assert judged(target_of(empty)).state is State.EMPTY

    install(empty)

    assert empty.applied_files() == migration_seed.migration_names(KIND)


def test_extraction_gives_the_files_in_the_repository(engine_kind):
    if engine_kind == "postgres" and shutil.which("pg_dump") is None:
        pytest.skip("pg_dump is not installed")

    built = build_db_baseline.build(engine_kind)

    changed = [name for name, text in built.files.items()
               if text != (SCRIPT_LOCATION / "baseline" / engine_kind / name).read_text(encoding="utf-8")]
    assert changed == [], f"run: python tools/build_db_baseline.py {engine_kind}"
    assert set(built.install_times) == {f"{table}.{column}" for table in INSTALL_TIMES
                                        for column in INSTALL_TIMES[table]}


@pytest.mark.parametrize("kind", EXTRACTED)
def test_sql_holds_nothing_that_belongs_to_one_server_or_to_the_transaction(kind):
    refused = re.compile(r"\s*(BEGIN|COMMIT|END|ROLLBACK|SAVEPOINT|SET|PRAGMA|GRANT|REVOKE|DO|\\)\b"
                         r"|.*(\bpublic\.|\bOWNER TO\b|\btotp_auth\b)", re.S)

    statements = baseline().statements(kind)

    assert len(statements) > 1000
    assert [text[:80] for text in statements if refused.match(text)] == []


def test_kind_without_sql_is_refused(tmp_path):
    shutil.copytree(SCRIPT_LOCATION / "versions", tmp_path / "versions",
                    ignore=shutil.ignore_patterns("__pycache__"))

    with pytest.raises(MigrationError, match="no SQL yet to install on mysql"):
        baseline(tmp_path).statements("mysql")


def test_dump_keeps_strings_and_loses_the_schema_name_and_the_session_settings():
    dump = r"""--
-- PostgreSQL database dump
--

\restrict a1B2

SET transaction_timeout = 0;
SELECT pg_catalog.set_config('search_path', '', false);

-- Name: item; Type: TABLE; Schema: public; Owner: -
CREATE TABLE public.item (
    id integer NOT NULL,
    note text DEFAULT 'a; -- b'::text
);

ALTER TABLE ONLY public.item ALTER COLUMN id SET DEFAULT nextval('public.item_id_seq'::regclass);

\unrestrict a1B2
"""

    assert build_db_baseline.structure_statements(dump) == [
        "CREATE TABLE item (\n    id integer NOT NULL,\n    note text DEFAULT 'a; -- b'::text\n)",
        "ALTER TABLE ONLY item ALTER COLUMN id SET DEFAULT nextval('item_id_seq'::regclass)"]


def test_unexpected_statement_of_the_dump_stops_the_extraction():
    with pytest.raises(build_db_baseline.Stop, match="CREATE FUNCTION"):
        build_db_baseline.structure_statements("CREATE FUNCTION public.f() RETURNS int LANGUAGE sql AS $$SELECT 1$$;")
