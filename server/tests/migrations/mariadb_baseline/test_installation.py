"""What a new MariaDB installation holds at its end, and what a stopped one leaves."""
import re
import shutil
from datetime import datetime, timedelta, timezone

import pytest

from db_migration.engine import create_migration_engine
from db_migration.errors import RevisionFailed
from db_migration.revisions import SCRIPT_LOCATION, read_revisions
from db_migration.runner import run_revisions
from db_migration.state import State, judge_database, read_catalog
from testkit.plugin import limits
from testkit.seed import migrations as migration_seed

pytestmark = pytest.mark.usefixtures("mariadb")

ROW = re.compile(r'INSERT INTO "(\w+)" \((.*?)\) VALUES \((.*)\);?', re.S)
VALUE = re.compile(r"('(?:[^']|'')*'|[^,()']+(?:\((?:[^()']|'[^']*'|\([^()]*\))*\))?)(?:, |$)")
SET_NUMBER = re.compile(r"SELECT setval\('(\w+)', (\d+), true\);?")
NUMBERED = re.compile(r"ALTER TABLE ONLY (\w+) ALTER COLUMN \w+ SET DEFAULT nextval\('(\w+)'")
# How PostgreSQL's expression for the time of the installation looks in a text column.
TIMES = {
    "CURRENT_TIMESTAMP": r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{6}\+00",
    "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')": r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d",
    "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"')": r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z",
}


def literal(text: str):
    if text.startswith("'"):
        return text[1:-1].replace("''", "'")
    if text in TIMES:
        return TIMES[text]
    return {"NULL": None, "true": 1, "false": 0}.get(text) if not re.match(r"-?\d", text) else int(text)


def time_form(value):
    """The form of a time of the last hour; any other value as it is."""
    for form in TIMES.values():
        if isinstance(value, str) and re.fullmatch(form, value):
            age = datetime.now(timezone.utc).replace(tzinfo=None) - datetime.fromisoformat(value[:19])
            if abs(age) < timedelta(hours=1):
                return form
    return value


def postgres_statements(baseline, name) -> list:
    text = (baseline.FOLDER / "postgres" / name).read_text(encoding="utf-8")
    return text.strip("\n").split(baseline.SEPARATOR)


@pytest.fixture(scope="module")
def postgres_rows(baseline) -> dict:
    """``table -> (columns, rows)`` of PostgreSQL's file, without the ledger."""
    found = {}
    for statement in postgres_statements(baseline, "data.sql"):
        if match := ROW.fullmatch(statement):
            table, columns, values = match.groups()
            if table != "migrations":
                names = columns.replace('"', "").split(", ")
                row = [literal(value) for value in VALUE.findall(values)]
                assert len(row) == len(names), statement
                known, rows = found.setdefault(table, (names, []))
                assert known == names
                rows.append(row)
        else:
            assert SET_NUMBER.fullmatch(statement), statement
    return found


def judged(target, baseline):
    return judge_database(target, read_revisions(), baseline_rows=baseline.created_objects("mysql"),
                          missing_files=lambda names: [], differences=lambda names: [])


def test_rows_are_those_of_postgres(installed, postgres_rows):
    different = {}
    for table, (columns, expected) in postgres_rows.items():
        selected = ", ".join(f"`{name}`" for name in columns)
        actual = [[time_form(value) for value in row] for row in installed.rows(f"SELECT {selected} FROM `{table}`")]
        missing = [row for row in expected if row not in actual]
        extra = [row for row in actual if row not in expected]
        if missing or extra or len(expected) != len(actual):
            different[table] = (missing[:2], extra[:2], len(expected), len(actual))

    assert sum(len(rows) for _columns, rows in postgres_rows.values()) > 400
    assert different == {}


def test_every_mysql_file_of_the_previous_method_is_recorded(installed):
    recorded = installed.rows("SELECT filename, applied_at FROM migrations")

    assert {name for name, _time in recorded} == migration_seed.migration_names("mysql")
    assert all(isinstance(time, datetime) for _name, time in recorded)


def test_next_numbers_are_those_of_postgres(installed, baseline):
    tables = {match[2]: match[1] for statement in postgres_statements(baseline, "schema.sql")
              if (match := NUMBERED.match(statement))}
    expected = dict.fromkeys(tables.values(), 1)
    for statement in postgres_statements(baseline, "data.sql"):
        if match := SET_NUMBER.fullmatch(statement):
            expected[tables[match[1]]] = int(match[2]) + 1

    assert installed.next_numbers == expected


def test_installation_is_up_to_date_and_holds_what_the_revision_says(installed, baseline):
    created = baseline.created_objects("mysql")
    _seen, catalog = read_catalog(installed.target, created)
    judgement = judged(installed.target, baseline)

    assert set(created) == set(catalog.objects) - {"alembic_version"}
    assert (judgement.state, judgement.version) == (State.CURRENT, "baseline")


@pytest.mark.parametrize("file, at", [("schema.sql", 0.1), ("data.sql", 0.1)])
def test_stopped_installation_is_recognised_and_does_not_block_a_new_database(
        open_empty, target_of, baseline, tmp_path, file, at):
    location = tmp_path / "alembic"
    shutil.copytree(SCRIPT_LOCATION, location, ignore=shutil.ignore_patterns("__pycache__"))
    path = location / "baseline" / "mysql" / file
    statements = path.read_text(encoding="utf-8").split(baseline.SEPARATOR)
    statements.insert(int(len(statements) * at), "SELECT no_such_function();")
    path.write_text(baseline.SEPARATOR.join(statements), encoding="utf-8")

    with open_empty(tmp_path) as stopped, limits.session_prep():
        with pytest.raises(RevisionFailed, match="no_such_function"):
            run_revisions(create_migration_engine(target_of(stopped)), "baseline", location)
        assert judged(target_of(stopped), baseline).state is State.INTERRUPTED_INSTALL

    with open_empty(tmp_path) as fresh:
        assert judged(target_of(fresh), baseline).state is State.EMPTY
