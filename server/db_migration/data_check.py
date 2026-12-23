"""Whether two databases hold the same data: a summary of one, its comparison with another, and the receipt.

A summary holds hashes, names and counts, never a value. It is a JSON file whose rows stand on lines of their own, so
that it is read line by line: a table does not have to fit into memory, neither here nor there.

``back_up`` writes a PostgreSQL dump and the summary of the same moment. ``compare`` proves a restored copy against the
summary and may then write a receipt, and ``check_receipt`` tells whether that receipt still covers the source.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import uuid
from collections import Counter
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, NamedTuple, Sequence

from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from db_migration.backup import _create, _publish
from db_migration.engine import create_migration_engine
from db_migration.errors import BackupError, DatabaseUnavailable, MigrationError, UnreadableDatabase, driver_message
from db_migration.foreign_keys import _foreign_key, _primary_key, _row_number_name, _rows
from db_migration.lock import is_sqlite_busy
from db_migration.state import LEDGER_TABLE, VERSION_TABLE
from db_migration.target import MYSQL, POSTGRES, SQLITE, Target, check_schema

FORMAT = 2
RECEIPT_LIFETIME = timedelta(hours=2)
SHOWN_ROWS = 20
_FETCHED_ROWS = 200
_ROWS_PER_LINE = 500
# These short hashes only name the row and the column; whether a table is the same is decided by its full digest.
_KEY_BYTES = 8
_CELL_BYTES = 4
_ORPHAN_BYTES = 16
_SUMMARY_LINE = '"summary": '


class SummaryError(MigrationError):
    """The summary cannot be used, or not for this."""


class ReceiptRefused(MigrationError):
    """The receipt does not prove a usable backup of this database."""


class Table(NamedTuple):
    columns: dict[str, str]   # name -> type, sorted by name
    key: list[str]


class ForeignKey(NamedTuple):
    table: str
    columns: tuple[str, ...]
    parent: str

    def __str__(self) -> str:
        return f"foreign key {self.table} ({', '.join(self.columns)}) -> {self.parent}"


class Orphan(NamedTuple):
    """A row without the parent its foreign key names."""

    foreign_key: ForeignKey
    key: "tuple | None"   # the primary key values; None when the table has no primary key
    mark: bytes           # of the foreign key, the primary key and the foreign key values


@dataclass(frozen=True)
class Comparison:
    target: Target
    differences: tuple[str, ...]
    allowed: tuple[str, ...]   # tables that only the database has and may have
    tables: int
    rows: int


def _ignore(_seen: Target) -> None:
    pass


# ── hashes ───────────────────────────────────────────────────────────────────

def _cell(value: Any) -> bytes:
    if value is None:
        data = b"n"
    elif isinstance(value, str):
        data = b"s" + value.encode("utf-8", "surrogateescape")
    elif isinstance(value, bytes):
        data = b"b" + value
    elif isinstance(value, int):
        data = b"i%d" % value
    else:
        data = b"f" + struct.pack(">d", value)
    return hashlib.sha256(data).digest()


def _joined(cells: Iterable[bytes]) -> bytes:
    """Of whole cell hashes, which have one length, so no value can run into the next column."""
    return hashlib.sha256(b"".join(cells)).digest()


def _short(values: Iterable[Any]) -> str:
    return _joined(map(_cell, values)).hex()[:32]


def _row_mark(cells: Sequence[bytes], key_places: Sequence[int]) -> bytes:
    return _joined(cells[place] for place in key_places)[:_KEY_BYTES] + b"".join(cell[:_CELL_BYTES] for cell in cells)


def _orphan(foreign_key: ForeignKey, key: Sequence[str], row: Sequence[Any]) -> Orphan:
    """``row`` holds the values of the primary key ``key`` and after them those of the foreign key."""
    mark = _joined(map(_cell, (repr(foreign_key), *row)))[:_ORPHAN_BYTES]
    return Orphan(foreign_key, tuple(row[:len(key)]) if key else None, mark)


def _file_hash(path: Path) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


# ── reading a database ───────────────────────────────────────────────────────

def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class _Reader:
    """One transaction that only reads."""

    def __init__(self, connection: Connection, target: Target):
        self.connection = connection
        self.target = target

    def query(self, sql: str) -> list:
        return self.connection.exec_driver_sql(sql, execution_options={"no_parameters": True}).fetchall()

    def stream(self, sql: str) -> Iterator[Sequence[Any]]:
        result = self.connection.exec_driver_sql(sql, execution_options={
            "no_parameters": True, "stream_results": True, "yield_per": _FETCHED_ROWS})
        try:
            yield from result
        finally:
            result.close()


class _SqliteReader(_Reader):
    def __init__(self, connection: Connection, target: Target):
        super().__init__(connection, target)
        self.driver = connection.connection.driver_connection
        # The driver's own error for text that is not UTF-8 shows the text.
        self.driver.text_factory = lambda raw: raw.decode("utf-8", "surrogateescape")

    def identity(self) -> dict[str, Any]:
        return {"kind": SQLITE, "path": os.path.realpath(self.target.path)}

    def tables(self) -> dict[str, Table]:
        found = {}
        for name, in self.query("SELECT name FROM sqlite_master WHERE type = 'table' "
                                "AND substr(name, 1, 7) <> 'sqlite_' ORDER BY name"):
            # table_xinfo also lists generated columns; 1 marks the hidden ones of a virtual table.
            columns = [row for row in self.query(f"PRAGMA main.table_xinfo({_quoted(name)})") if row[6] != 1]
            found[name] = Table({row[1]: row[2] for row in sorted(columns, key=lambda row: row[1])},
                                [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]])
        return found

    def rows(self, name: str, table: Table) -> Iterator[Sequence[Any]]:
        return self.stream(f"SELECT {', '.join(map(_quoted, table.columns))} FROM main.{_quoted(name)}")

    def foreign_keys(self) -> set[ForeignKey]:
        return {self._relation(name, number)[0] for name in self.tables()
                for number in {row[0] for row in self.query(f"PRAGMA main.foreign_key_list({_quoted(name)})")}}

    def _relation(self, table: str, number: int) -> tuple[ForeignKey, str, list[tuple]]:
        parent, pairs = _foreign_key(self.driver, table, number)
        return (ForeignKey(table.lower(), tuple(column.lower() for column, _referenced in pairs), parent.lower()),
                parent, pairs)

    def orphans(self) -> Iterator[Orphan]:
        """Every row without a parent, once for each foreign key it breaks; only a few row numbers wait in memory."""
        numbered: dict[tuple[str, int], list] = {}
        others: Counter = Counter()
        has_number: dict[str, bool] = {}
        for table, row_id, _parent, number in self.driver.execute("PRAGMA main.foreign_key_check"):
            if table not in has_number:
                has_number[table] = row_id is not None and _row_number_name(self.driver, table) is not None
            if not has_number[table]:
                others[table, number] += 1
                continue
            row_ids = numbered.setdefault((table, number), [])
            row_ids.append(row_id)
            if len(row_ids) == _FETCHED_ROWS:
                yield from self._reported(table, number, row_ids, len(row_ids))
                row_ids.clear()
        for (table, number), row_ids in numbered.items():
            if row_ids:
                yield from self._reported(table, number, row_ids, len(row_ids))
        for (table, number), count in others.items():
            yield from self._reported(table, number, [None], count)

    def _reported(self, table: str, number: int, row_ids: list, count: int) -> Iterator[Orphan]:
        """The ``count`` rows that SQLite reported: by their numbers, or all of the foreign key for ``[None]``."""
        foreign_key, parent, pairs = self._relation(table, number)
        key = _primary_key(self.driver, table)
        wanted = ", ".join(f"c.{_quoted(name)}" for name in [*key, *(column for column, _referenced in pairs)])
        found = 0
        for row in _rows(self.driver, table, wanted, row_ids, parent, pairs):
            found += 1
            yield _orphan(foreign_key, key, row)
        if found != count:
            raise MigrationError(f"{table}: SQLite reports {count} rows without their {parent}, "
                                 f"but {found} were found")

    def numbers(self) -> dict[str, str]:
        if not self.query("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_sequence'"):
            return {}
        return {name: _short([number]) for name, number in self.query("SELECT name, seq FROM sqlite_sequence")}

    def structure(self) -> str:
        return _structure_hash([self.query("SELECT type, name, tbl_name, sql FROM sqlite_master "
                                           "WHERE substr(name, 1, 7) <> 'sqlite_' ORDER BY type, name")])


# Values are read as text, so the text must not depend on the settings of the account or the server.
_POSTGRES_SETTINGS = {
    "DateStyle": "ISO, MDY", "IntervalStyle": "postgres", "TimeZone": "UTC", "extra_float_digits": "1",
    "bytea_output": "hex",
    "row_security": "off",   # an error instead of rows that are silently left out
    # The transaction waits while pg_dump runs.
    "statement_timeout": "0", "idle_in_transaction_session_timeout": "0", "transaction_timeout": "0",
}
_IN_SCHEMA = ("JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace AND n.nspname = current_schema() "
              "AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend e WHERE e.classid = 'pg_catalog.pg_class'::regclass "
              "AND e.objid = c.oid AND e.deptype = 'e')")
_POSTGRES_COLUMNS = f"""
SELECT c.relname, a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod),
       pg_catalog.array_position(k.conkey, a.attnum)
FROM pg_catalog.pg_class c {_IN_SCHEMA}
LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
LEFT JOIN pg_catalog.pg_constraint k ON k.conrelid = c.oid AND k.contype = 'p'
WHERE c.relkind = 'r'
"""
_KEY_COLUMNS = """ARRAY(SELECT a.attname::text FROM pg_catalog.unnest(f.{numbers}) WITH ORDINALITY k (number, place)
      JOIN pg_catalog.pg_attribute a ON a.attrelid = f.{table} AND a.attnum = k.number ORDER BY k.place)"""
_POSTGRES_FOREIGN_KEYS = f"""
SELECT c.relname, {_KEY_COLUMNS.format(numbers='conkey', table='conrelid')},
       pn.nspname, p.relname, {_KEY_COLUMNS.format(numbers='confkey', table='confrelid')}, f.confmatchtype::text
FROM pg_catalog.pg_constraint f JOIN pg_catalog.pg_class c ON c.oid = f.conrelid {_IN_SCHEMA}
JOIN pg_catalog.pg_class p ON p.oid = f.confrelid JOIN pg_catalog.pg_namespace pn ON pn.oid = p.relnamespace
WHERE f.contype = 'f' AND c.relkind = 'r'
"""
_POSTGRES_STRUCTURE = [
    f"""SELECT c.relname, c.relkind::text, a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod), a.attnotnull,
        a.attidentity::text, a.attgenerated::text, a.attcollation::text, pg_catalog.pg_get_expr(d.adbin, d.adrelid)
        FROM pg_catalog.pg_class c {_IN_SCHEMA}
        LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
        WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'c') ORDER BY c.relname, a.attnum""",
    f"""SELECT c.relname, c.relkind::text, c.relpersistence::text, c.relrowsecurity, c.relforcerowsecurity,
        c.reloptions, pg_catalog.pg_get_partkeydef(c.oid), pg_catalog.pg_get_expr(c.relpartbound, c.oid),
        ARRAY(SELECT (pg_catalog.pg_identify_object('pg_catalog.pg_class'::regclass, h.inhparent, 0)).identity
              FROM pg_catalog.pg_inherits h WHERE h.inhrelid = c.oid ORDER BY h.inhseqno)
        FROM pg_catalog.pg_class c {_IN_SCHEMA} WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') ORDER BY 1""",
    f"""SELECT c.relname, f.conname, f.convalidated, pg_catalog.pg_get_constraintdef(f.oid)
        FROM pg_catalog.pg_constraint f JOIN pg_catalog.pg_class c ON c.oid = f.conrelid {_IN_SCHEMA}
        ORDER BY c.relname, f.conname""",
    f"""SELECT c.relname, i.indisvalid, pg_catalog.pg_get_indexdef(i.indexrelid)
        FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid = i.indrelid {_IN_SCHEMA} ORDER BY 1, 3""",
    f"""SELECT c.relname, pg_catalog.pg_get_viewdef(c.oid) FROM pg_catalog.pg_class c {_IN_SCHEMA}
        WHERE c.relkind IN ('v', 'm') ORDER BY 1""",
    f"""SELECT c.relname, t.tgenabled::text, pg_catalog.pg_get_triggerdef(t.oid)
        FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid {_IN_SCHEMA}
        WHERE NOT t.tgisinternal ORDER BY 1, 3""",
    f"""SELECT c.relname, p.polname, p.polcmd::text, p.polpermissive, p.polroles::text,
        pg_catalog.pg_get_expr(p.polqual, p.polrelid), pg_catalog.pg_get_expr(p.polwithcheck, p.polrelid)
        FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c ON c.oid = p.polrelid {_IN_SCHEMA} ORDER BY 1, 2""",
    # The column that owns a sequence, or whose identity it is, stands only among the dependencies.
    f"""SELECT c.relname, pg_catalog.format_type(s.seqtypid, NULL), s.seqstart, s.seqincrement, s.seqmin, s.seqmax,
        s.seqcycle, s.seqcache, o.deptype::text,
        (pg_catalog.pg_identify_object(o.refclassid, o.refobjid, o.refobjsubid)).identity
        FROM pg_catalog.pg_sequence s JOIN pg_catalog.pg_class c ON c.oid = s.seqrelid {_IN_SCHEMA}
        LEFT JOIN pg_catalog.pg_depend o ON o.classid = 'pg_catalog.pg_class'::regclass AND o.objid = c.oid
        AND o.refclassid = 'pg_catalog.pg_class'::regclass AND o.refobjsubid > 0 AND o.deptype IN ('a', 'i')
        ORDER BY 1, 9, 10""",
    """SELECT t.typname, t.typtype::text, pg_catalog.format_type(t.typbasetype, t.typtypmod), t.typnotnull,
       t.typdefault,
       ARRAY(SELECT e.enumlabel::text FROM pg_catalog.pg_enum e WHERE e.enumtypid = t.oid ORDER BY e.enumsortorder),
       ARRAY(SELECT pg_catalog.pg_get_constraintdef(d.oid) FROM pg_catalog.pg_constraint d WHERE d.contypid = t.oid
             ORDER BY d.conname)
       FROM pg_catalog.pg_type t
       JOIN pg_catalog.pg_namespace n ON n.oid = t.typnamespace AND n.nspname = current_schema()
       WHERE t.typtype IN ('e', 'd') AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend e
       WHERE e.classid = 'pg_catalog.pg_type'::regclass AND e.objid = t.oid AND e.deptype = 'e') ORDER BY 1""",
    """SELECT f.proname, pg_catalog.pg_get_functiondef(f.oid) FROM pg_catalog.pg_proc f
       JOIN pg_catalog.pg_namespace n ON n.oid = f.pronamespace AND n.nspname = current_schema()
       WHERE f.prokind IN ('f', 'p') AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend e
       WHERE e.classid = 'pg_catalog.pg_proc'::regclass AND e.objid = f.oid AND e.deptype = 'e') ORDER BY 1, 2""",
]


class _PostgresReader(_Reader):
    def __init__(self, connection: Connection, target: Target):
        driver = connection.connection.driver_connection
        driver.set_client_encoding("UTF8")
        with driver.cursor() as cursor:
            for name, value in _POSTGRES_SETTINGS.items():   # a name this server does not know changes nothing
                cursor.execute("SELECT pg_catalog.set_config(name, %s, false) FROM pg_catalog.pg_settings "
                               "WHERE lower(name) = lower(%s)", (value, name))
        driver.commit()
        super().__init__(connection.execution_options(isolation_level="REPEATABLE READ"), target)

    def identity(self) -> dict[str, Any]:
        (database, number, server), = self.query(
            "SELECT d.datname, d.oid::text, (SELECT s.system_identifier::text FROM pg_catalog.pg_control_system() s) "
            "FROM pg_catalog.pg_database d WHERE d.datname = current_database()")
        return {"kind": POSTGRES, "host": self.target.host, "port": self.target.port, "server": server,
                "database": database, "number": number, "schema": self.target.schema}

    def tables(self) -> dict[str, Table]:
        found: dict[str, list] = {}
        for name, *column in self.query(_POSTGRES_COLUMNS):
            found.setdefault(name, []).append(column)
        return {name: Table({column[0]: column[1] for column in sorted(columns, key=lambda column: column[0] or "")
                             if column[0] is not None},
                            [column[0] for column in sorted((column for column in columns if column[2] is not None),
                                                            key=lambda column: column[2])])
                for name, columns in sorted(found.items())}

    def _qualified(self, name: str) -> str:
        return f"{_quoted(self.target.schema)}.{_quoted(name)}"

    def rows(self, name: str, table: Table) -> Iterator[Sequence[Any]]:
        columns = ", ".join(f"{_quoted(column)}::text" for column in table.columns)
        return self.stream(f"SELECT {columns} FROM ONLY {self._qualified(name)}")

    def foreign_keys(self) -> set[ForeignKey]:
        return {ForeignKey(name, tuple(columns), parent)
                for name, columns, _schema, parent, *_rest in self.query(_POSTGRES_FOREIGN_KEYS)}

    def orphans(self) -> Iterator[Orphan]:
        """Every row without a parent, once for each foreign key it breaks.

        The server lets such rows in when a key was added as ``NOT VALID`` or while its triggers were off.
        """
        tables = self.tables()
        for name, columns, parent_schema, parent, referenced, matching in self.query(_POSTGRES_FOREIGN_KEYS):
            foreign_key, key = ForeignKey(name, tuple(columns), parent), tables[name].key
            # A NULL among the columns excuses the row, but under MATCH FULL only when all of them are NULL.
            filled = (" OR " if matching == "f" else " AND ").join(
                f"c.{_quoted(column)} IS NOT NULL" for column in columns)
            match = " AND ".join(f"p.{_quoted(there)} = c.{_quoted(here)}" for here, there in zip(columns, referenced))
            for row in self.stream(
                    f"SELECT {', '.join(f'c.{_quoted(column)}::text' for column in [*key, *columns])} "
                    f"FROM ONLY {self._qualified(name)} c WHERE ({filled}) AND NOT EXISTS "
                    f"(SELECT 1 FROM {_quoted(parent_schema)}.{_quoted(parent)} p WHERE {match})"):
                yield _orphan(foreign_key, key, row)

    def sequences(self) -> dict[str, tuple[int, int, int, bool]]:
        """Name -> step, lowest number, highest number, whether it starts over after the last one."""
        return {name: tuple(limits) for name, *limits in self.query(
            "SELECT c.relname, s.seqincrement, s.seqmin, s.seqmax, s.seqcycle FROM pg_catalog.pg_sequence s "
            f"JOIN pg_catalog.pg_class c ON c.oid = s.seqrelid {_IN_SCHEMA} ORDER BY 1")}

    def numbers(self, positions: "Mapping[str, tuple[int, bool]] | None" = None) -> dict[str, str]:
        """The next number of every sequence, hashed; from ``positions`` where these are given.

        A sequence shows its present position to every transaction, however old the snapshot of that is.
        """
        found = {}
        for name, limits in self.sequences().items():
            if positions is None:
                (last, used), = self.query(f"SELECT last_value, is_called FROM {self._qualified(name)}")
            else:
                last, used = positions[name]
            found[name] = _short([_next_number(last, used, *limits)])
        return found

    def structure(self) -> str:
        return _structure_hash([self.query(sql) for sql in _POSTGRES_STRUCTURE])


def _next_number(last: int, used: bool, step: int, lowest: int, highest: int, starts_over: bool) -> "int | None":
    """What ``nextval`` returns; None when the sequence has come to its end."""
    following = last + step if used else last
    if lowest <= following <= highest:
        return following
    return (lowest if step > 0 else highest) if starts_over else None


def _structure_hash(parts: Iterable[Iterable[Sequence[Any]]]) -> str:
    return hashlib.sha256(json.dumps([[list(row) for row in rows] for rows in parts]).encode()).hexdigest()


@contextmanager
def _open(target: Target, on_connect: Callable[[Target], None]) -> Iterator[Any]:
    """A reader of ``target``; ``on_connect`` gets the target as the connection sees it before anything is read."""
    if target.kind == MYSQL:
        raise MigrationError("MariaDB databases are not compared: this version takes none over.")
    engine = create_migration_engine(target, read_only=True)
    failures = (SQLAlchemyError, engine.dialect.loaded_dbapi.Error)
    try:
        connection = engine.connect()
    except failures as error:
        raise DatabaseUnavailable(f"No connection to {target.describe()} ({driver_message(error)})") from error
    try:
        target = check_schema(connection.connection.driver_connection, target)
        on_connect(target)
        yield (_SqliteReader if target.kind == SQLITE else _PostgresReader)(connection, target)
    except failures as error:
        original = getattr(error, "orig", None) or error
        passing = getattr(error, "connection_invalidated", False) or is_sqlite_busy(original)
        raise (DatabaseUnavailable if passing else UnreadableDatabase)(
            f"{target.describe()} cannot be read ({driver_message(error)})") from error
    finally:
        connection.close()


def _measure(reader: Any, name: str, table: Table, keep: Callable[[bytes], None] = lambda mark: None) -> dict[str, Any]:
    """The digest of a table, whatever order its rows come in; ``keep`` gets the mark of every row that has a key."""
    count = total = 0
    columns = list(table.columns)
    key_places = [columns.index(column) for column in table.key]
    sums = [0] * len(columns)
    for row in reader.rows(name, table):
        cells = [_cell(value) for value in row]
        count += 1
        total += int.from_bytes(_joined(cells), "big")
        if key_places:
            keep(_row_mark(cells, key_places))
        else:
            for place, cell in enumerate(cells):
                sums[place] += int.from_bytes(cell, "big")
    found = {"columns": table.columns, "key": table.key, "count": count, "digest": _digest(total)}
    if not key_places:   # its rows cannot be named, but the columns that differ can
        found["column_digests"] = dict(zip(columns, map(_digest, sums)))
    return found


def _measure_orphans(reader: Any,
                     keep: Callable[[bytes], None] = lambda mark: None) -> dict[ForeignKey, dict[str, Any]]:
    """For every foreign key the number of its rows without a parent and their digest; ``keep`` gets their marks."""
    totals = {foreign_key: [0, 0] for foreign_key in reader.foreign_keys()}
    for orphan in reader.orphans():
        counted = totals[orphan.foreign_key]
        counted[0] += 1
        counted[1] += int.from_bytes(orphan.mark, "big")
        keep(orphan.mark)
    return {foreign_key: {"count": count, "digest": _digest(total)}
            for foreign_key, (count, total) in sorted(totals.items())}


def _digest(total: int) -> str:
    return f"{total % (1 << 256):064x}"


# ── files ────────────────────────────────────────────────────────────────────

@contextmanager
def _unfinished(path: Path) -> Iterator[Path]:
    """An empty file beside ``path`` that only this user can read; it is gone after the block."""
    partial = path.with_name(f"{path.name}.{uuid.uuid4().hex}.partial")
    try:
        _create(partial)
    except OSError as error:
        raise BackupError(f"{path} cannot be written ({driver_message(error)})") from error
    try:
        yield partial
    finally:
        with suppress(OSError):
            partial.unlink(missing_ok=True)


def _finish(partial: Path, path: Path) -> None:
    try:
        _publish(partial, path)
    except FileExistsError:
        raise _taken(path) from None
    except OSError as error:
        raise BackupError(f"{path} cannot be written ({driver_message(error)})") from error


def _taken(path: Path) -> BackupError:
    return BackupError(f"{path} exists already and is not replaced.")


def _refuse_taken(*paths: Path) -> None:
    for path in paths:
        if os.path.lexists(path):
            raise _taken(path)


def _full_path(path: "str | os.PathLike[str]") -> Path:
    return Path(os.path.abspath(path))


@contextmanager
def _writing(partial: Path) -> Iterator[Any]:
    with open(partial, "w", encoding="utf-8", newline="\n") as file:
        yield file
        file.flush()
        os.fsync(file.fileno())


def summary_path(backup: "str | os.PathLike[str]") -> Path:
    return Path(f"{os.fspath(backup)}.digest.json")


class _MarkLines:
    """The marks in a summary, so many to a line that no line grows with its table."""

    def __init__(self, file: Any):
        self.file = file
        self.separator = ""

    @contextmanager
    def of(self, label: "str | None", size: int) -> Iterator[Callable[[bytes], None]]:
        """A function that takes marks of ``size`` bytes. ``label`` is a table; None stands for the orphans."""
        marks = bytearray()

        def keep(mark: bytes) -> None:
            marks.extend(mark)
            if len(marks) >= _ROWS_PER_LINE * size:
                self._write(label, marks)

        yield keep
        if marks:
            self._write(label, marks)

    def _write(self, label: "str | None", marks: bytearray) -> None:
        self.file.write(f"{self.separator}{json.dumps([label, base64.b64encode(marks).decode()])}\n")
        self.separator = ","
        marks.clear()


def _write_summary(reader: Any, partial: Path, made: datetime, numbers: Mapping[str, str],
                   backup: "dict[str, str] | None") -> None:
    tables = {}
    with _writing(partial) as file:
        file.write('{"rows": [\n')
        lines = _MarkLines(file)
        for name, table in reader.tables().items():
            with lines.of(name, _mark_size(table)) as keep:
                tables[name] = _measure(reader, name, table, keep)
        with lines.of(None, _ORPHAN_BYTES) as keep:
            relations = [{**foreign_key._asdict(), **orphans}
                         for foreign_key, orphans in _measure_orphans(reader, keep).items()]
        file.write(f"],\n{_SUMMARY_LINE}")
        file.write(json.dumps({"format": FORMAT, "made": made.isoformat(), "source": reader.identity(),
                               "backup": backup, "structure": reader.structure(), "tables": tables,
                               "relations": relations, "numbers": dict(numbers)}))
        file.write("}\n")


def _mark_size(table: Table) -> int:
    return _KEY_BYTES + _CELL_BYTES * len(table.columns)


def _read_summary(path: Path) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as file:
            last = next((line for line in file if line.startswith(_SUMMARY_LINE)), "")
        summary = json.loads("{" + last)["summary"]
        if summary["format"] != FORMAT:
            raise ValueError("another format")
        return summary
    except (OSError, ValueError, LookupError, TypeError) as error:
        raise SummaryError(f"{path} is not a complete summary of this tool ({driver_message(error)})") from error


def _stored_marks(path: Path, label: "str | None", size: int) -> Iterator[tuple[bytes, bytes]]:
    """The marks under one label of the summary, each cut after ``_KEY_BYTES``.

    For a table that makes ``(hash of the key, hashes of the columns)``.
    """
    with open(path, encoding="utf-8") as file:
        for line in file:
            if not line.startswith(("[", ",[")):
                continue
            found, encoded = json.loads(line.removeprefix(","))
            if found == label:
                marks = base64.b64decode(encoded)
                for start in range(0, len(marks), size):
                    yield marks[start:start + _KEY_BYTES], marks[start + _KEY_BYTES:start + size]


# ── summary and backup ───────────────────────────────────────────────────────

def save_summary(target: Target, file: "str | os.PathLike[str]",
                 on_connect: Callable[[Target], None] = _ignore) -> Path:
    """Write the summary of ``target`` as it is now to the new file ``file``.

    On PostgreSQL nobody else may draw numbers from its sequences meanwhile.
    """
    path = _full_path(file)
    _refuse_taken(path)
    made = datetime.now(timezone.utc)
    with _open(target, on_connect) as reader, _unfinished(path) as partial:
        _write_summary(reader, partial, made, reader.numbers(), None)
        _finish(partial, path)
    return path


def back_up(target: Target, file: "str | os.PathLike[str]", on_connect: Callable[[Target], None] = _ignore) -> Path:
    """Dump the PostgreSQL database ``target`` to the new file ``file`` and write the summary of the same moment.

    Others may go on writing. Returns the path of the summary; either both files appear or none.
    """
    if target.kind != POSTGRES:
        raise BackupError(f"Only a PostgreSQL database is backed up here, not {target.describe()}")
    path, summary = _full_path(file), summary_path(_full_path(file))
    _refuse_taken(path, summary)
    made = datetime.now(timezone.utc)
    with _open(target, on_connect) as reader, _unfinished(path) as dump, _unfinished(summary) as partial:
        snapshot = reader.query("SELECT pg_catalog.pg_export_snapshot()")[0][0]
        _run("pg_dump", ["--format=custom", "--no-password", "--lock-wait-timeout=30000", f"--snapshot={snapshot}",
                         f"--file={dump}"], _connection_environment(target))
        numbers = reader.numbers(_dumped_positions(dump, reader.target.schema, reader.sequences()))
        _write_summary(reader, partial, made, numbers, {"name": path.name, "sha256": _file_hash(dump)})
        _finish(partial, summary)
        try:
            _finish(dump, path)
        except BaseException:
            summary.unlink()
            raise
    return summary


def _connection_environment(target: Target) -> dict[str, str]:
    """Not as arguments, which every user of the machine can see. What is empty stays as the driver found it."""
    values = {"PGHOST": target.host, "PGPORT": str(target.port or ""), "PGUSER": target.user,
              "PGPASSWORD": target.password, "PGDATABASE": target.database}
    return {**os.environ, **{name: value for name, value in values.items() if value}}


def _run(program: str, arguments: Sequence[str], environment: "Mapping[str, str] | None" = None) -> str:
    found = shutil.which(program)
    if not found:
        raise BackupError(f"{program} was not found. The PostgreSQL client tools are needed.")
    done = subprocess.run([found, *arguments], env=environment, stdin=subprocess.DEVNULL, capture_output=True)
    if done.returncode:
        raise BackupError(f"{program} failed: {done.stderr.decode('utf-8', 'replace').strip()[-2000:]}")
    return done.stdout.decode("utf-8", "replace")


_IDENTIFIER = r'(?:"((?:[^"]|"")+)"|([^".]+))'
_SET_POSITION = re.compile(r"^SELECT pg_catalog\.setval\('(.+)', (-?\d+), (true|false)\);$", re.MULTILINE)
_QUALIFIED_NAME = re.compile(rf"{_IDENTIFIER}\.{_IDENTIFIER}")


def _dumped_positions(dump: Path, schema: str, names: Iterable[str]) -> dict[str, tuple[int, bool]]:
    """The positions the dump will restore: a sequence moves on for pg_dump's snapshot too, so only the dump knows."""
    names = list(names)
    if not names:
        return {}
    script = _run("pg_restore", ["--data-only", f"--schema={schema}", *(f"--table={name}" for name in names),
                                 "--file=-", str(dump)])
    found = {}
    for literal, last, used in _SET_POSITION.findall(script):
        parts = _QUALIFIED_NAME.fullmatch(literal.replace("''", "'"))
        if parts:
            found[(parts[3] or "").replace('""', '"') or parts[4]] = (int(last), used == "true")
    missing = sorted(set(names) - set(found))
    if missing:
        raise BackupError(f"The dump has no position of the sequences {', '.join(missing)}")
    return found


# ── comparison ───────────────────────────────────────────────────────────────

def compare(summary_file: "str | os.PathLike[str]", target: Target, receipt: "str | os.PathLike[str] | None" = None,
            on_connect: Callable[[Target], None] = _ignore) -> Comparison:
    """Compare ``target`` with a summary. The differences name tables, primary keys and columns, never values.

    ``receipt`` is a new file that appears only when there is no difference. It needs the summary of a backup, the
    backup itself beside it, and another database than the one that was backed up.
    """
    source_file = _full_path(summary_file)
    summary = _read_summary(source_file)
    if summary["source"]["kind"] != target.kind:
        raise SummaryError(f"{source_file} is the summary of a {summary['source']['kind']} database, "
                           f"but {target.describe()} is another kind.")
    receipt_file = None if receipt is None else _full_path(receipt)
    if receipt_file:
        _refuse_taken(receipt_file)
        backup = _verified_backup(source_file, summary)
    with _open(target, on_connect) as reader:
        identity = reader.identity()
        if receipt_file and all(identity[name] == summary["source"][name] for name in ("server", "number")):
            raise SummaryError(f"{reader.target.describe()} is the database that was backed up. A receipt needs the "
                               "database the backup was restored to.")
        differences, allowed = _differences(reader, summary, source_file)
        result = Comparison(reader.target, tuple(differences), tuple(allowed), len(summary["tables"]),
                            sum(table["count"] for table in summary["tables"].values()))
    if receipt_file and not differences:
        content = {"format": FORMAT, "source": summary["source"], "made": summary["made"], "backup": backup,
                   "structure": summary["structure"], "ledger": _ledger(summary["tables"].get(LEDGER_TABLE)),
                   "comparison": {"done": datetime.now(timezone.utc).isoformat(), "database": identity,
                                  "same": True, "tables": result.tables, "rows": result.rows, "allowed": allowed}}
        with _unfinished(receipt_file) as partial:
            with _writing(partial) as file:
                json.dump(content, file, indent=2)
            _finish(partial, receipt_file)
    return result


def _verified_backup(summary_file: Path, summary: Mapping[str, Any]) -> dict[str, str]:
    if not summary["backup"]:
        raise SummaryError(f"{summary_file} was not made with a backup, so there is nothing to give a receipt for.")
    path = summary_file.with_name(summary["backup"]["name"])
    problem = _backup_problem(path, summary["backup"]["sha256"])
    if problem:
        raise SummaryError(problem)
    return {"path": str(path), "sha256": summary["backup"]["sha256"]}


def _backup_problem(path: Path, expected: str) -> "str | None":
    try:
        return None if _file_hash(path) == expected else f"The backup {path} has changed since it was made."
    except OSError as error:
        return f"The backup {path} cannot be read ({driver_message(error)})"


def _ledger(table: "Mapping[str, Any] | None") -> "dict[str, Any] | None":
    return table and {"count": table["count"], "digest": table["digest"]}


def _differences(reader: Any, summary: Mapping[str, Any], summary_file: Path) -> tuple[list[str], list[str]]:
    """The differences, and the tables that only the database has and may have."""
    expected, present = summary["tables"], reader.tables()
    only_here = sorted(set(present) - set(expected))
    allowed = [name for name in only_here if name == VERSION_TABLE]
    found = [f"table {name}: missing" for name in sorted(set(expected) - set(present))]
    found += [f"table {name}: only in the database" for name in only_here if name not in allowed]
    for name in sorted(set(expected) & set(present)):
        found += _table_differences(reader, name, present[name], expected[name], summary_file)
    found += _relation_differences(reader, summary["relations"], summary_file)
    numbers = reader.numbers()
    for name in sorted(set(numbers) | set(summary["numbers"])):
        if numbers.get(name) != summary["numbers"].get(name):
            found.append(f"sequence {name}: " + ("missing" if name not in numbers else "only in the database"
                                                if name not in summary["numbers"] else "another next number"))
    return found, allowed


def _table_differences(reader: Any, name: str, table: Table, expected: Mapping[str, Any],
                       summary_file: Path) -> list[str]:
    here, there = table.columns, expected["columns"]
    if here != there or table.key != expected["key"]:
        found = [f"table {name}: column {column} is missing" for column in there if column not in here]
        found += [f"table {name}: column {column} is only in the database" for column in here if column not in there]
        found += [f"table {name}: column {column} has another type" for column in here
                  if column in there and here[column] != there[column]]
        return found or [f"table {name}: another primary key"]
    measured = _measure(reader, name, table)
    if measured["count"] == expected["count"] and measured["digest"] == expected["digest"]:
        return []
    if table.key:
        return _row_differences(reader, name, table, summary_file) or [f"table {name}: rows differ"]
    if measured["count"] != expected["count"]:
        return [f"table {name}, without a primary key: {abs(measured['count'] - expected['count'])} rows "
                + ("missing" if measured["count"] < expected["count"] else "only in the database")]
    columns = [column for column in here if measured["column_digests"][column] != expected["column_digests"][column]]
    return [f"table {name}, without a primary key: rows differ in {', '.join(columns) or 'how the columns combine'}"]


@contextmanager
def _waiting(summary_file: Path, label: "str | None", size: int) -> Iterator[sqlite3.Connection]:
    """The marks under one label of the summary, in a file and not in memory, until each is found again."""
    with tempfile.TemporaryDirectory(prefix=".db-data-check-", dir=summary_file.parent) as folder, \
            closing(sqlite3.connect(os.path.join(folder, "rows.db"))) as waiting:
        waiting.execute("PRAGMA journal_mode = OFF")
        waiting.execute("CREATE TABLE expected (key BLOB, cells BLOB)")
        waiting.executemany("INSERT INTO expected VALUES (?, ?)", _stored_marks(summary_file, label, size))
        waiting.execute("CREATE INDEX expected_key ON expected (key)")
        yield waiting


def _row_differences(reader: Any, name: str, table: Table, summary_file: Path) -> list[str]:
    """Second reading of a table that differs."""
    columns = list(table.columns)
    key_places = [columns.index(column) for column in table.key]
    found: list[str] = []
    unnamed = 0
    with _waiting(summary_file, name, _mark_size(table)) as waiting:
        for row in reader.rows(name, table):
            mark = _row_mark([_cell(value) for value in row], key_places)
            key, cells = mark[:_KEY_BYTES], mark[_KEY_BYTES:]
            candidates = waiting.execute("SELECT rowid, cells FROM expected WHERE key = ?", (key,)).fetchall()
            match = next((one for one in candidates if one[1] == cells), None) or next(iter(candidates), None)
            if match:
                waiting.execute("DELETE FROM expected WHERE rowid = ?", (match[0],))
                if match[1] == cells:
                    continue
            if len(found) == SHOWN_ROWS:
                unnamed += 1
                continue
            what = _changed_columns(columns, match[1], cells) if match else "only in the database"
            found.append(f"table {name}, row {_shown_key([row[place] for place in key_places])}: {what}")
        missing = waiting.execute("SELECT count(*) FROM expected").fetchone()[0]
    if unnamed:
        found.append(f"table {name}: {unnamed} more rows differ")
    if missing:
        found.append(f"table {name}: {missing} rows missing (the summary does not hold their keys)")
    return found


def _changed_columns(columns: Sequence[str], expected: bytes, cells: bytes) -> str:
    starts = range(0, len(cells), _CELL_BYTES)
    return ", ".join(column for column, start in zip(columns, starts)
                     if expected[start:start + _CELL_BYTES] != cells[start:start + _CELL_BYTES])


def _shown_key(key: Iterable[Any]) -> str:
    return ", ".join(map(repr, key))


def _relation_differences(reader: Any, relations: Iterable[Mapping[str, Any]], summary_file: Path) -> list[str]:
    expected = {ForeignKey(relation["table"], tuple(relation["columns"]), relation["parent"]):
                {"count": relation["count"], "digest": relation["digest"]} for relation in relations}
    present = _measure_orphans(reader)
    differing = {foreign_key for foreign_key, orphans in present.items()
                 if foreign_key in expected and orphans != expected[foreign_key]}
    new = _new_orphans(reader, differing, summary_file) if differing else {}
    found = [f"{foreign_key}: missing" for foreign_key in sorted(set(expected) - set(present))]
    for foreign_key, orphans in present.items():
        if foreign_key not in expected:
            found.append(f"{foreign_key}: only in the database")
        if foreign_key not in differing:
            continue
        count, shown = new[foreign_key]
        found += [f"{foreign_key}: {row} has no parent" for row in shown]
        if count > len(shown):
            found.append(f"{foreign_key}: {count - len(shown)} more rows have no parent")
        gone = expected[foreign_key]["count"] - (orphans["count"] - count)
        if gone:
            found.append(f"{foreign_key}: {gone} rows that had no parent are missing or have one")
    return found


def _new_orphans(reader: Any, foreign_keys: Iterable[ForeignKey], summary_file: Path) -> dict[ForeignKey, tuple]:
    """Second reading: how many orphans of these foreign keys the summary does not have, and the names of the first."""
    counts = dict.fromkeys(foreign_keys, 0)
    shown: dict[ForeignKey, list[str]] = {foreign_key: [] for foreign_key in counts}
    with _waiting(summary_file, None, _ORPHAN_BYTES) as waiting:
        for foreign_key, key, mark in reader.orphans():
            if foreign_key not in counts:
                continue
            # Without a primary key many orphans may have the same mark, so only one of them is fetched.
            match = waiting.execute("SELECT rowid FROM expected WHERE key = ? AND cells = ? LIMIT 1",
                                    (mark[:_KEY_BYTES], mark[_KEY_BYTES:])).fetchone()
            if match:
                waiting.execute("DELETE FROM expected WHERE rowid = ?", match)
                continue
            counts[foreign_key] += 1
            if len(shown[foreign_key]) < SHOWN_ROWS:
                shown[foreign_key].append("a row" if key is None else f"row {_shown_key(key)}")
    return {foreign_key: (count, shown[foreign_key]) for foreign_key, count in counts.items()}


# ── receipt ──────────────────────────────────────────────────────────────────

def check_receipt(file: "str | os.PathLike[str]", target: Target, *, now: "datetime | None" = None,
                  on_connect: Callable[[Target], None] = _ignore) -> dict[str, Any]:
    """The content of a receipt that covers ``target`` now. Raises ``ReceiptRefused`` with the reason otherwise.

    The data may have changed since the backup; the structure and the ``migrations`` rows may not.
    """
    path = _full_path(file)
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
        if receipt["format"] != FORMAT or receipt["comparison"]["same"] is not True:
            raise ValueError("another format")
        source, backup, structure, ledger = (receipt[name] for name in ("source", "backup", "structure", "ledger"))
        age = (now or datetime.now(timezone.utc)) - datetime.fromisoformat(receipt["made"])
        backup_file, backup_hash = Path(backup["path"]), backup["sha256"]
    except (OSError, ValueError, LookupError, TypeError) as error:
        raise ReceiptRefused(f"{path} is not a receipt of this tool ({driver_message(error)})") from error
    if age > RECEIPT_LIFETIME:
        raise ReceiptRefused(f"The backup was made more than {RECEIPT_LIFETIME.total_seconds() / 3600:g} hours ago.")
    if age < timedelta(0):
        raise ReceiptRefused("The backup is dated in the future. The clock was changed or is another one.")
    problem = _backup_problem(backup_file, backup_hash)
    if problem:
        raise ReceiptRefused(problem)
    with _open(target, on_connect) as reader:
        if reader.identity() != source:
            raise ReceiptRefused(f"The backup was made from another database than {reader.target.describe()}")
        if reader.structure() != structure:
            raise ReceiptRefused("The structure of the database has changed since the backup.")
        table = reader.tables().get(LEDGER_TABLE)
        if _ledger(table and _measure(reader, LEDGER_TABLE, table)) != ledger:
            raise ReceiptRefused(f"The rows of {LEDGER_TABLE} have changed since the backup.")
    return receipt
