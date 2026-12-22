#!/usr/bin/env python
"""Write the SQL that the revision ``baseline`` installs, from what the migration files of the previous method make.

    python tools/build_db_baseline.py sqlite
    python tools/build_db_baseline.py postgres

The files are applied to two empty databases. The structure and the rows come from the first; a value the second has
otherwise is the time of the installation and becomes an expression for the time the baseline runs. PostgreSQL needs
``pg_dump`` and, in ``FLOWGATE_PG_TEST_DSN`` or ``PG_TEST_DSN``, the address of a server
(``postgres://user:password@host:port/database``) whose user may create databases.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence
from urllib.parse import unquote, urlsplit

SERVER = Path(__file__).resolve().parents[1]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from alembic.script import ScriptDirectory  # noqa: E402

from db_migration.revisions import alembic_config  # noqa: E402
from tools import legacy_sql  # noqa: E402

DSN_VARIABLES = ("FLOWGATE_PG_TEST_DSN", "PG_TEST_DSN")
_DAY, _CLOCK = r"\d{4}-\d\d-\d\d", r"\d\d:\d\d:\d\d"
# How a time is stored, and what gives the present time in the same form.
SQLITE_TIMES = {
    rf"{_DAY} {_CLOCK}": "datetime('now')",
    rf"{_DAY}T{_CLOCK}Z": "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
    rf"{_DAY}T{_CLOCK}\.\d{{3}}Z": "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
}
POSTGRES_TIMES = {
    rf"{_DAY} {_CLOCK}(\.\d+)?[+-]\d\d(:\d\d)?": "CURRENT_TIMESTAMP",
    rf"{_DAY} {_CLOCK}\.\d+": "LOCALTIMESTAMP",
    rf"{_DAY} {_CLOCK}": "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')",
    rf"{_DAY}T{_CLOCK}Z": "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')",
    rf"{_DAY}T{_CLOCK}\.\d{{3}}Z": "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"')",
}


class Stop(Exception):
    """Ends the command with a message."""


@dataclass(frozen=True)
class Table:
    columns: tuple[str, ...]
    key: tuple[int, ...]                 # where the primary key is in ``columns``
    parents: frozenset[str]
    rows: tuple[tuple[str, ...], ...]    # SQL literals, in the order of the key

    def key_of(self, row: Sequence[str]) -> list[str]:
        return [row[at] for at in self.key]


@dataclass(frozen=True)
class Contents:
    schema: tuple[str, ...]
    tables: Mapping[str, Table]
    numbers: tuple[str, ...]             # statements that set the next number of each sequence


@dataclass(frozen=True)
class Built:
    files: Mapping[str, str]
    install_times: tuple[str, ...]       # table.column


def build(kind: str) -> Built:
    databases = {"sqlite": _sqlite_databases, "postgres": _postgres_databases}[kind]
    with databases() as (first, second):
        if (first.schema, first.numbers) != (second.schema, second.numbers):
            raise Stop("the migration files made two different databases")
        rows, install_times = _insert_statements(first.tables, second.tables,
                                                 SQLITE_TIMES if kind == "sqlite" else POSTGRES_TIMES)
    files = {"schema.sql": first.schema, "data.sql": (*rows, *first.numbers)}
    return Built({name: _joined(statements) for name, statements in files.items()}, install_times)


def _joined(statements: Sequence[str]) -> str:
    separator = _revision().SEPARATOR
    for statement in statements:
        if separator in f"\n{statement}\n" or "\r" in statement:
            raise Stop(f"this statement cannot be stored in a file: {statement[:200]}")
    return separator.join(f"{statement};" for statement in statements) + "\n"


def _revision() -> Any:
    return ScriptDirectory.from_config(alembic_config()).get_revision("baseline").module


def _in_order(rows: Sequence[Sequence[str]], key: Sequence[int]) -> tuple[tuple[str, ...], ...]:
    """Sorted here, because the order of a PostgreSQL server depends on its locale."""
    def place(row: Sequence[str]) -> list:
        return [(0, int(row[at]), "") if re.fullmatch(r"-?\d+", row[at]) else (1, 0, row[at]) for at in key]
    return tuple(sorted(map(tuple, rows), key=place))


def _insert_statements(first: Mapping[str, Table], second: Mapping[str, Table],
                       times: Mapping[str, str]) -> tuple[list[str], tuple[str, ...]]:
    filled = {name: first[name] for name in sorted(first) if first[name].rows or second[name].rows}
    statements, install_times = [], set()
    # PostgreSQL checks a foreign key with every row, so the parents come first.
    for name in TopologicalSorter({name: sorted((table.parents & filled.keys()) - {name})
                                   for name, table in filled.items()}).static_order():
        table, again = filled[name], second[name]
        if not table.key:
            raise Stop(f"{name} has rows but no primary key")
        if [table.key_of(row) for row in table.rows] != [table.key_of(row) for row in again.rows]:
            raise Stop(f"{name} has different rows in the two databases")
        for row, other in zip(table.rows, again.rows):
            values = list(row)
            for at, (value, changed) in enumerate(zip(row, other)):
                if value != changed:
                    values[at] = _present_time(f"{name}.{table.columns[at]}", value, times)
                    install_times.add(f"{name}.{table.columns[at]}")
            columns = ", ".join(f'"{column}"' for column in table.columns)
            statements.append(f'INSERT INTO "{name}" ({columns}) VALUES ({", ".join(values)})')
    return statements, tuple(sorted(install_times))


def _present_time(column: str, literal: str, times: Mapping[str, str]) -> str:
    for form, expression in times.items():
        if re.fullmatch(f"'{form}'", literal):
            return expression
    raise Stop(f"{column} differs between the two databases and holds no known form of a time")


def _next_second() -> None:
    """Some times are stored in whole seconds; in the second database each has to be another one."""
    time.sleep(1.1)


# ── SQLite ───────────────────────────────────────────────────────────────────

@contextmanager
def _sqlite_databases() -> Iterator[tuple[Contents, Contents]]:
    with tempfile.TemporaryDirectory(prefix="flowgate-baseline-") as folder:
        paths = [Path(folder) / name for name in ("first.db", "second.db")]
        legacy_sql.apply_to_sqlite(paths[0])
        _next_second()
        legacy_sql.apply_to_sqlite(paths[1])
        yield _read_sqlite(paths[0]), _read_sqlite(paths[1])


def _read_sqlite(path: Path) -> Contents:
    with closing(sqlite3.connect(path)) as connection:
        def rows(sql: str) -> list:
            return connection.execute(sql).fetchall()

        objects = rows("SELECT type, name, sql FROM sqlite_master "
                       "WHERE sql IS NOT NULL AND substr(name, 1, 7) <> 'sqlite_'")
        objects.sort(key=lambda row: (("table", "index", "view", "trigger").index(row[0]), row[1]))
        tables = {}
        for name in (name for kind, name, _sql in objects if kind == "table"):
            info = rows(f'PRAGMA table_info("{name}")')
            columns, key = tuple(row[1] for row in info), tuple(at for at, row in enumerate(info) if row[5])
            literals = ", ".join(f'quote("{column}")' for column in columns)
            parents = frozenset(row[2] for row in rows(f'PRAGMA foreign_key_list("{name}")'))
            tables[name] = Table(columns, key, parents,
                                 _in_order(rows(f'SELECT {literals} FROM "{name}"'), key))
        numbers = [f"INSERT INTO sqlite_sequence (name, seq) VALUES ({name}, {last})"
                   for name, last in rows("SELECT quote(name), seq FROM sqlite_sequence ORDER BY name")]
    return Contents(tuple(sql for _kind, _name, sql in objects), tables, ("DELETE FROM sqlite_sequence", *numbers))


# ── PostgreSQL ───────────────────────────────────────────────────────────────

_COLUMNS = """
SELECT c.relname, a.attname, t.typcategory = 'N', a.attnum = ANY(i.indkey)
FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
JOIN pg_type t ON t.oid = a.atttypid LEFT JOIN pg_index i ON i.indrelid = c.oid AND i.indisprimary
WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' ORDER BY c.relname, a.attnum
"""
_PARENTS = """
SELECT child.relname, parent.relname FROM pg_constraint k
JOIN pg_class child ON child.oid = k.conrelid JOIN pg_class parent ON parent.oid = k.confrelid WHERE k.contype = 'f'
"""
_DUMP_TOKEN = re.compile(r"""
    (?P<skip>--[^\n]*|/\*.*?\*/|^\\(?:un)?restrict\ [^\n]*)
  | [eE]'(?:[^'\\]|\\.|'')*' | '(?:[^']|'')*' | "(?:[^"]|"")*" | \$(?P<tag>\w*)\$.*?\$(?P=tag)\$
  | (?P<schema>\bpublic\.) | (?P<end>;) | \w+ | .
""", re.X | re.S | re.M)
_SESSION = re.compile(r"SET |SELECT pg_catalog\.set_config\('search_path'")
_STRUCTURE = re.compile(r"CREATE (TABLE|(OR REPLACE )?VIEW|SEQUENCE|(UNIQUE )?INDEX) |ALTER (TABLE|SEQUENCE) "
                        r"|COMMENT ON (TABLE|COLUMN|VIEW|INDEX|SEQUENCE|CONSTRAINT) ")


@contextmanager
def _postgres_databases() -> Iterator[tuple[Contents, Contents]]:
    server = _postgres_server()
    if shutil.which("pg_dump") is None:
        raise Stop("pg_dump is not installed")
    with _scratch_database(server) as first, _scratch_database(server) as second:
        for name in (first, second):
            with _connected(server, name) as connection:
                legacy_sql.apply_to_postgres(connection)
            _next_second()
        yield _read_postgres(server, first), _read_postgres(server, second)


def _postgres_server() -> dict[str, Any]:
    parts = urlsplit(next(filter(None, map(os.environ.get, DSN_VARIABLES)), ""))
    if not parts.hostname or not parts.path.strip("/"):
        raise Stop(f"{' or '.join(DSN_VARIABLES)} must hold postgres://user:password@host:port/database")
    return {"host": parts.hostname, "port": parts.port or 5432, "user": unquote(parts.username or ""),
            "password": unquote(parts.password or ""), "dbname": unquote(parts.path.strip("/"))}


@contextmanager
def _connected(server: Mapping[str, Any], database: "str | None" = None) -> Iterator[Any]:
    import psycopg2

    try:
        opened = psycopg2.connect(**{**server, "dbname": database or server["dbname"]})
    except psycopg2.OperationalError:   # its text names the server and the user
        raise Stop("no connection to the PostgreSQL server") from None
    with closing(opened) as connection:
        connection.autocommit = True
        connection.set_client_encoding("UTF8")
        yield connection


@contextmanager
def _scratch_database(server: Mapping[str, Any]) -> Iterator[str]:
    name = f"flowgate_baseline_{uuid.uuid4().hex[:12]}"
    with _connected(server) as connection, connection.cursor() as cursor:
        cursor.execute(f"CREATE DATABASE {name} TEMPLATE template0")
    try:
        yield name
    finally:
        with _connected(server) as connection, connection.cursor() as cursor:
            cursor.execute(f"DROP DATABASE {name}")


def _read_postgres(server: Mapping[str, Any], database: str) -> Contents:
    with _connected(server, database) as connection, connection.cursor() as cursor:
        def rows(sql: str) -> list:
            cursor.execute(sql)
            return cursor.fetchall()

        found: dict[str, list] = {}
        for table, column, number, in_key in rows(_COLUMNS):
            found.setdefault(table, []).append((column, number, bool(in_key)))
        parents = rows(_PARENTS)
        tables = {}
        for name, columns in found.items():
            key = tuple(at for at, column in enumerate(columns) if column[2])
            literals = ", ".join(f'quote_nullable("{column}"::text)' for column, _number, _in_key in columns)
            values = [[value.strip("'") if column[1] else value for value, column in zip(row, columns)]
                      for row in rows(f'SELECT {literals} FROM "{name}"')]
            tables[name] = Table(tuple(column[0] for column in columns), key,
                                 frozenset(parent for child, parent in parents if child == name),
                                 _in_order(values, key))
        numbers = []
        for name, start in sorted(rows("SELECT seqrelid::regclass::text, seqstart FROM pg_sequence")):
            last, used = rows(f"SELECT last_value, is_called FROM {name}")[0]
            if (last, used) != (start, False):
                numbers.append(f"SELECT setval('{name}', {last}, {str(used).lower()})")
    return Contents(_dumped_structure(server, database), tables, tuple(numbers))


def _dumped_structure(server: Mapping[str, Any], database: str) -> tuple[str, ...]:
    done = subprocess.run(
        ["pg_dump", "--schema-only", "--no-owner", "--no-privileges", "--no-tablespaces", "--no-password",
         "--encoding=UTF8", f"--host={server['host']}", f"--port={server['port']}", f"--username={server['user']}",
         f"--dbname={database}"],
        env={**os.environ, "PGPASSWORD": server["password"]}, capture_output=True, encoding="utf-8")
    if done.returncode:
        reason = done.stderr.strip()
        for value in filter(None, (server["host"], server["user"])):
            reason = reason.replace(value, "...")
        raise Stop(f"pg_dump: {reason}")
    return tuple(structure_statements(done.stdout))


def structure_statements(dump: str) -> list[str]:
    """The statements of ``pg_dump`` that build something, without the name of the schema."""
    statements, text = [], ""
    for token in _DUMP_TOKEN.finditer(dump):
        if token["end"]:
            statements.append(re.sub(r"'public\.(\w+)'::regclass", r"'\1'::regclass", text.strip()))
            text = ""
        elif not token["skip"] and not token["schema"]:
            text += token.group()
    kept = [statement for statement in statements if not _SESSION.match(statement)]
    refused = [statement[:120] for statement in kept
               if not _STRUCTURE.match(statement) or re.search(r"\bpublic\.", statement)]
    if refused:
        raise Stop("pg_dump wrote what has no place in the baseline: " + "; ".join(refused))
    return kept


def main(arguments: "Sequence[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kind", choices=("sqlite", "postgres"))
    parser.add_argument("--print", action="store_true", dest="packed",
                        help="also print schema.sql to the output and data.sql to the error output, as base64 of gzip")
    options = parser.parse_args(arguments)
    started = time.monotonic()
    try:
        built = build(options.kind)
    except (Stop, legacy_sql.LegacySqlError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    contents = {name: text.encode("utf-8") for name, text in built.files.items()}
    if options.packed:
        for content, stream in zip(contents.values(), (sys.stdout, sys.stderr)):
            packed = base64.b64encode(gzip.compress(content, mtime=0)).decode("ascii")
            print(*(packed[at:at + 2000] for at in range(0, len(packed), 2000)), sep="\n", file=stream)
    folder = _revision().FOLDER / options.kind
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        (folder / name).write_bytes(content)
        print(f"{folder / name}: {len(content)} bytes, sha256 {hashlib.sha256(content).hexdigest()}")
    print(f"time of the installation: {', '.join(built.install_times)}")
    print(f"{time.monotonic() - started:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
