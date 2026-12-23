"""Each CHECK and each unique index with a condition, with rows it accepts and rows it refuses.

A temporary table takes the definition from the installed database, so that no other constraint answers first.
"""
import re

import pytest
from sqlalchemy import column, insert, table, text

CHECK = re.compile(r"CONSTRAINT (\w+) CHECK ")
TABLE = re.compile(r"CREATE TABLE (\w+) \(")
TEXT_COLUMN = re.compile(r'^ +"?(\w+)"? (?:text|character)\b', re.M)
CONDITION = re.compile(r"CREATE UNIQUE INDEX (\w+) ON (\w+) .* WHERE ", re.S)
CATALOG = {
    "mysql": {
        "checks": "SELECT table_name, constraint_name, check_clause FROM information_schema.check_constraints "
                  "WHERE constraint_schema = DATABASE()",
        "columns": "SELECT table_name, column_name, CONCAT(column_type, IF(collation_name IS NULL, '', "
                   "CONCAT(' COLLATE ', collation_name))), generation_expression FROM information_schema.columns "
                   "WHERE table_schema = DATABASE()",
    },
    "postgres": {
        "checks": "SELECT conrelid::regclass::text, conname, pg_get_expr(conbin, conrelid) FROM pg_constraint "
                  "WHERE contype = 'c' AND connamespace = 'public'::regnamespace",
        "columns": "SELECT attrelid::regclass::text, attname, format_type(atttypid, atttypmod), NULL FROM pg_attribute "
                   "JOIN pg_class c ON c.oid = attrelid WHERE c.relnamespace = 'public'::regnamespace "
                   "AND c.relkind = 'r' AND attnum > 0 AND NOT attisdropped",
    },
}
KEYS = {
    "mysql": "SELECT table_name, index_name, GROUP_CONCAT(column_name ORDER BY seq_in_index) "
             "FROM information_schema.statistics WHERE table_schema = DATABASE() AND non_unique = 0 "
             "GROUP BY table_name, index_name",
    "postgres": "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'",
}


@pytest.fixture(scope="module")
def postgres_schema(baseline) -> str:
    return (baseline.FOLDER / "postgres" / "schema.sql").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def catalog(installed) -> dict:
    read = {name: installed.rows(sql) for name, sql in CATALOG[installed.kind].items()}
    return {"checks": {f"{owner}.{name}": rule for owner, name, rule in read["checks"]},
            "columns": {(owner, name): (kind, rule) for owner, name, kind, rule in read["columns"]},
            "keys": {f"{owner}.{name}": key for owner, name, key in installed.rows(KEYS[installed.kind])}}


def create(connection, name, parts):
    connection.exec_driver_sql(f"CREATE TEMPORARY TABLE {name} ({', '.join(parts)})",
                               execution_options={"no_parameters": True})


def quoted(kind, name) -> str:
    return f"`{name}`" if kind == "mysql" else f'"{name}"'


def test_every_check_of_postgres_has_accepted_and_refused_rows(baseline, read_inputs, postgres_schema):
    inputs, expected = read_inputs("check_inputs"), set()
    for statement in postgres_schema.split(baseline.SEPARATOR):
        if match := TABLE.match(statement):
            expected |= {f"{match[1]}.{name}" for name in CHECK.findall(statement)}

    assert len(expected) > 400
    assert set(inputs) == expected
    assert [name for name, given in inputs.items() if not (given["accepted"] and given["refused"])] == []


def test_every_check_has_rows_with_null_and_with_an_empty_text(baseline, read_inputs, postgres_schema):
    """Each column is NULL once, and each row is listed again with each of its text columns empty."""
    texts = {match[1]: set(TEXT_COLUMN.findall(statement)) for statement in postgres_schema.split(baseline.SEPARATOR)
             if (match := TABLE.match(statement))}
    several, missing = 0, []
    for check, given in read_inputs("check_inputs").items():
        columns, rows = given["columns"], {tuple(row) for row in given["accepted"] + given["refused"]}
        places = [place for place, name in enumerate(columns) if name in texts[check.split(".")[0]]]
        several += len(columns) > 1 and bool(places)
        missing += [(check, name, None) for place, name in enumerate(columns)
                    if all(row[place] is not None for row in rows)]
        missing += [(check, columns[place], "") for place in places if all(row[place] != "" for row in rows)]
        for row in rows:
            if all(row[place] != "" for place in places):
                emptied = [(*row[:place], "", *row[place + 1:]) for place in places]
                missing += [(check, changed) for changed in emptied if changed not in rows]

    assert several > 80
    assert missing[:40] == []


def test_every_conditional_unique_index_of_postgres_has_accepted_and_refused_rows(
        baseline, read_inputs, postgres_schema):
    inputs = read_inputs("index_inputs")
    expected = {f"{match[2]}.{match[1]}" for statement in postgres_schema.split(baseline.SEPARATOR)
                if (match := CONDITION.match(statement))}

    assert set(inputs) == expected
    assert [name for name, given in inputs.items() if not (given["accepted"] and given["refused"])] == []


def test_mariadb_checks_and_does_not_shorten_values(mariadb, connection, attempt):
    mode, checked = connection.execute(text("SELECT @@sql_mode, @@check_constraint_checks")).one()

    assert "STRICT_TRANS_TABLES" in mode.split(",") or "STRICT_ALL_TABLES" in mode.split(",")
    assert checked == 1
    for length, answer in ((191, "accepted"), (192, "DataError: (1406,")):
        project = {"project_id": "x" * length, "project_name": "x", "created_at": "x", "updated_at": "x"}
        assert attempt(connection, insert(table("projects", *map(column, project))).values(project)).startswith(answer)


def test_checks_answer_as_listed(installed, connection, catalog, read_inputs, differences, attempt):
    unexpected, missing = [], set()
    for number, (check, given) in enumerate(read_inputs("check_inputs").items()):
        owner, name = check.split(".")
        if check not in catalog["checks"]:
            missing.add(("check", check))
            continue
        probe = table(f"check_probe_{number}", *map(column, given["columns"]))
        create(connection, probe.name, [f"{quoted(installed.kind, part)} {catalog['columns'][owner, part][0]} NULL"
                                        for part in given["columns"]]
               + [f"CONSTRAINT {name} CHECK ({catalog['checks'][check]})"])
        for answer, rows in (("accepted", given["accepted"]), (f"check {name}", given["refused"])):
            for row in rows:
                got = attempt(connection, insert(probe).values(dict(zip(given["columns"], row))))
                if got != answer:
                    unexpected.append((check, row, got))

    assert unexpected[:40] == []
    listed = {key for key, reason in differences.items() if key[0] == "check" and reason.startswith("missing")}
    assert missing == (listed if installed.kind == "mysql" else set())


def index_parts(kind, catalog, index, columns) -> list:
    owner, name = index.split(".")
    parts = [f"{quoted(kind, part)} {catalog['columns'][owner, part][0]} NULL" for part in columns]
    if kind == "mysql":
        key = catalog["keys"][index].split(",")
        for part in key:
            type_, rule = catalog["columns"][owner, part]
            if rule:
                parts.append(f"`{part}` {type_} GENERATED ALWAYS AS ({rule}) STORED")
        parts.append(f"UNIQUE KEY {name} ({', '.join(f'`{part}`' for part in key)})")
    return parts


def test_conditional_unique_indexes_answer_the_same(installed, connection, catalog, read_inputs, attempt):
    unexpected = []
    for number, (index, given) in enumerate(read_inputs("index_inputs").items()):
        probe = table(f"index_probe_{number}", *map(column, given["columns"]))
        create(connection, probe.name, index_parts(installed.kind, catalog, index, given["columns"]))
        if installed.kind == "postgres":
            definition = re.sub(r"INDEX \w+ ON \S+", f"INDEX ON {probe.name}", catalog["keys"][index])
            connection.exec_driver_sql(definition, execution_options={"no_parameters": True})
        for answer, pairs in (("accepted", given["accepted"]), ("unique", given["refused"])):
            for first, second in pairs:
                undo = connection.begin_nested()
                got = [attempt(connection, insert(probe).values(dict(zip(given["columns"], row))), keep=True)
                       for row in (first, second)]
                undo.rollback()
                if got != ["accepted", answer]:
                    unexpected.append((index, first, second, got))

    assert unexpected == []
