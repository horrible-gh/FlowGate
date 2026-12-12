"""The shipped migration files: names, one file set per engine, tables, no index defined twice."""
import pytest

from testkit.seed import migrations as migration_seed
from testkit.seed.migrations import DIALECT_ONLY, DIALECTS, FILE_NAME

OTHER_ENGINES = ("postgres", "mysql")


@pytest.mark.parametrize("dialect", DIALECTS)
def test_shipped_remote_cli_auth_header_migration_adds_only_a_nullable_column(dialect):
    path = migration_seed.MIGRATIONS_ROOT / dialect / "217_agent_job_auth_header.sql"
    sql = migration_seed.without_comments(path.read_text(encoding="utf-8"))
    statements = [line.strip().lower() for line in sql.splitlines() if line.strip()]

    assert statements and all(line.startswith("alter table agent_jobs add column auth_header ") for line in statements)
    assert all("not null" not in line and "default" not in line for line in statements)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_every_file_name_carries_an_ordinal_and_a_slug(dialect):
    bad = [path.name for path in migration_seed.migration_files(dialect) if not FILE_NAME.match(path.name)]
    assert bad == []


@pytest.mark.parametrize("dialect", DIALECTS)
def test_every_file_is_non_empty_utf8_text(dialect):
    files = migration_seed.migration_files(dialect)
    assert len(files) > 100
    for path in files:
        assert path.read_bytes().strip(), f"{dialect}/{path.name} is empty"
        path.read_bytes().decode("utf-8")


@pytest.mark.parametrize("dialect", DIALECTS)
def test_engine_repairs_ship_for_their_own_engine_only(dialect):
    names = migration_seed.migration_names(dialect)
    others = set().union(*(migration_seed.migration_names(other) for other in DIALECTS if other != dialect))
    assert DIALECT_ONLY[dialect] <= names
    assert not (DIALECT_ONLY[dialect] & others)


@pytest.mark.parametrize("dialect", OTHER_ENGINES)
def test_every_engine_ships_the_files_sqlite_ships(dialect):
    reference = migration_seed.shared_names("sqlite")
    shared = migration_seed.shared_names(dialect)
    assert sorted(reference - shared) == []
    assert sorted(shared - reference) == []


@pytest.mark.parametrize("dialect", OTHER_ENGINES)
def test_every_engine_ends_with_the_tables_sqlite_ends_with(dialect):
    reference = migration_seed.declared_tables("sqlite")
    assert len(reference) > 100
    assert migration_seed.declared_tables(dialect) == reference


@pytest.mark.parametrize("dialect", DIALECTS)
def test_no_file_defines_an_index_that_is_still_live(dialect):
    assert migration_seed.index_clashes(dialect) == []

