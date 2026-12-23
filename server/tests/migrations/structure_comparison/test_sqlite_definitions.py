"""How the text of SQLite definitions is taken apart, and the comparison of the full SQLite structure."""
import pytest

from db_migration.compare import compare_database, read_allowed_differences, read_structure
from db_migration.errors import DatabaseUnavailable, MigrationError
from db_migration.target import Target
from testkit.seed import migrations as migration_seed


@pytest.fixture
def compared(tmp_path, filled):
    """``compared(baseline, database)``: the differences between two lists of statements."""
    def compare(baseline, database) -> list:
        with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
            comparison = compare_database(filled(scratch, database), baseline)
        return [f"{one.problem.value}: {one.kind} {one.name}" for one in comparison.differences]
    return compare


PARENT = "CREATE TABLE p (id INTEGER PRIMARY KEY, b TEXT)"
SAME = {
    "constraints beside the column or after the columns": (
        "CREATE TABLE t (a INTEGER PRIMARY KEY, b TEXT UNIQUE, c INTEGER REFERENCES p(id) ON DELETE SET NULL)",
        "CREATE TABLE t (a INTEGER, b TEXT, c INTEGER, PRIMARY KEY (a), UNIQUE (b), "
        "FOREIGN KEY (c) REFERENCES p(id) ON DELETE SET NULL ON UPDATE NO ACTION)"),
    "quotes, letter case and comments": (
        "CREATE TABLE t (a VARCHAR(20) NOT NULL DEFAULT 'A', c INTEGER CHECK (c IN (0, 1)))",
        "create table \"T\" ([a] varchar (20) default 'A' not null, -- a, b)\n `C` integer /* ( */ check(c in (0,1)))"),
    "constraint names and an explicit NULL": (
        "CREATE TABLE t (a TEXT, CONSTRAINT one CHECK (a <> ''))",
        "CREATE TABLE t (a TEXT NULL, CONSTRAINT two CHECK (a <> ''))"),
}


@pytest.mark.parametrize("case", SAME)
def test_two_ways_to_write_the_same_table(compared, case):
    one, other = SAME[case]

    assert compared([PARENT, one], [PARENT, other]) == []


DIFFERENT = {
    "string in double quotes": ("a TEXT CHECK (a IN (\"Open\"))", "a TEXT CHECK (a IN (\"open\"))", "check"),
    "space inside a string": ("a TEXT DEFAULT 'x( y'", "a TEXT DEFAULT 'x(y'", "column"),
    "deferred key": ("a INTEGER REFERENCES p(id)",
                     "a INTEGER REFERENCES p(id) DEFERRABLE INITIALLY DEFERRED", "foreign key"),
    "key to another column": ("a INTEGER REFERENCES p(id)", "a INTEGER REFERENCES p(b)", "foreign key"),
    "key to another table": ("a INTEGER REFERENCES p(id)", "a INTEGER REFERENCES q(id)", "foreign key"),
    "generated column": ("a INTEGER, b INTEGER GENERATED ALWAYS AS (a + 1) STORED",
                         "a INTEGER, b INTEGER GENERATED ALWAYS AS (a + 2) STORED", "column"),
    "second key of a column": ("a INTEGER REFERENCES p(id)",
                               "a INTEGER REFERENCES p(id), FOREIGN KEY (a) REFERENCES q(id)", "foreign key"),
    "conflict clause": ("a TEXT UNIQUE", "a TEXT UNIQUE ON CONFLICT IGNORE", "unique"),
}


@pytest.mark.parametrize("case", DIFFERENT)
def test_small_change_of_a_table_is_found(compared, case):
    one, other, kind = DIFFERENT[case]

    found = compared([PARENT, f"CREATE TABLE t ({one})"], [PARENT, f"CREATE TABLE t ({other})"])

    assert found and {text.split(": ")[1].startswith(f"{kind} ") for text in found} == {True}


def test_table_options_are_compared(compared):
    assert compared(["CREATE TABLE t (a TEXT PRIMARY KEY)"],
                    ["CREATE TABLE t (a TEXT PRIMARY KEY) WITHOUT ROWID"]) == ["different: table t"]


def statements_of(scratch) -> list:
    rows = scratch.query("SELECT type, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
                         "ORDER BY rowid")
    order = ("table", "index", "view", "trigger")
    return [row["sql"] for row in sorted(rows, key=lambda row: order.index(row["type"]))]


def test_full_structure_equals_itself_and_what_auth2fa_adds_is_allowed(sqlite_latest, filled, contents):
    # A new installation has no view of its own.
    sqlite_latest.execute("CREATE VIEW v_open_groups AS SELECT group_id FROM groups WHERE status = 'OPEN'")
    statements = statements_of(sqlite_latest)
    target = filled(sqlite_latest, ["CREATE TABLE totp_auth (user_id TEXT PRIMARY KEY, enabled INTEGER)",
                                    "CREATE INDEX idx_totp_auth_enabled ON totp_auth(enabled)"])
    before = contents(sqlite_latest)

    comparison = compare_database(target, statements, allowed=read_allowed_differences())

    kinds = {kind for kind, _name in read_structure(target).definitions}
    assert kinds == {"table", "view", "column", "primary key", "unique", "foreign key", "check", "index", "trigger"}
    assert [str(difference) for difference in comparison.differences] == []
    assert [one.name for one in comparison.allowed] == ["idx_totp_auth_enabled", "totp_auth"]
    assert contents(sqlite_latest) == before


def test_column_missing_from_the_full_structure_is_the_only_difference(sqlite_latest, filled):
    statements = statements_of(sqlite_latest)
    target = filled(sqlite_latest, ["ALTER TABLE ai_invoke_runs DROP COLUMN execution_nonce"])

    comparison = compare_database(target, statements)

    assert [str(one).split(" [")[0] for one in comparison.differences] == [
        "missing: column ai_invoke_runs.execution_nonce:"]


def test_baseline_with_a_wrong_statement_is_named(tmp_path, filled):
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        with pytest.raises(MigrationError, match="statement 2: "):
            compare_database(filled(scratch, [PARENT]), [PARENT, "CREATE TABLE p (id INTEGER)"])


def test_missing_file_is_not_created(tmp_path):
    with pytest.raises(DatabaseUnavailable):
        compare_database(Target("sqlite", path=str(tmp_path / "new.db")), [])

    assert list(tmp_path.iterdir()) == []


def test_mariadb_and_a_single_string_are_refused():
    with pytest.raises(MigrationError, match="mysql"):
        compare_database(Target("mysql"), [])
    with pytest.raises(TypeError):
        compare_database(Target("sqlite", path="x.db"), "CREATE TABLE a (x INTEGER)")


def test_baseline_cannot_open_the_file_of_the_database(sqlite_latest, filled, contents):
    target = filled(sqlite_latest, [])
    before = contents(sqlite_latest)

    with pytest.raises(MigrationError, match="statement 1: .*attached"):
        compare_database(target, [f"ATTACH DATABASE '{target.path}' AS used", "DELETE FROM used.users"])

    assert contents(sqlite_latest) == before
