"""What state a database is in, and whether a start may go on with it. Nothing here writes."""
from __future__ import annotations

import enum
import os
import stat
from dataclasses import dataclass, field
from typing import Any, Callable, Collection, Mapping, Sequence

from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from db_migration.engine import create_migration_engine
from db_migration.errors import (EXIT_NEEDS_PERSON, DatabaseUnavailable, MigrationError, UnreadableDatabase,
                                 driver_message)
from db_migration.lock import is_sqlite_busy
from db_migration.revisions import Revisions
from db_migration.target import MYSQL, SQLITE, Target, WrongTargetError, check_schema

VERSION_TABLE = "alembic_version"
LEDGER_TABLE = "migrations"
TABLE, VIEW, SEQUENCE, FOREIGN_TABLE = "table", "view", "sequence", "foreign table"


class State(enum.Enum):
    UNREADABLE = "cannot be read, or is not the configured one"
    SEVERAL_HEADS = "the code has more than one newest revision"
    SEVERAL_VERSIONS = "more than one version is recorded"
    CURRENT = "managed, up to date"
    BEHIND = "managed, behind"
    NEWER = "managed, newer than the code"
    EMPTY = "empty"
    INTERRUPTED_INSTALL = "a new MariaDB installation did not finish"
    OLD_MARIADB = "MariaDB of the previous method"
    OLD_COMPLETE = "previous method, every file applied"
    OLD_INCOMPLETE = "previous method, files missing"
    OLD_MISMATCH = "previous method, structure and records differ"
    UNKNOWN = "none of the known states"


class Step(enum.Enum):
    START = "start"
    APPLY = "apply the revisions"
    HAND_OVER = "hand over"
    STOP = "stop"


@dataclass(frozen=True)
class Catalog:
    """What the connected schema holds. None means that there is no such table; empty, that it has no rows."""

    objects: Mapping[str, str] = field(default_factory=dict)   # every table, view and sequence: name -> kind
    versions: "tuple[str, ...] | None" = None
    ledger: "frozenset[str] | None" = None
    row_counts: Mapping[str, int] = field(default_factory=dict)   # read only for an unfinished MariaDB installation


@dataclass(frozen=True)
class Judgement:
    state: State
    target: Target
    head: str = ""
    version: "str | None" = None
    accepted: bool = False   # NEWER: the settings name exactly this version
    missing: tuple[str, ...] = ()
    differences: tuple[str, ...] = ()
    deferrable_keys: tuple[tuple[str, str], ...] = ()   # OLD_COMPLETE: table and foreign key that the handover resets
    detail: str = ""
    exit_code: int = EXIT_NEEDS_PERSON   # for the caller that stops here

    def next_step(self, auto_migration: bool) -> Step:
        if self.state is State.CURRENT or (self.state is State.NEWER and self.accepted):
            return Step.START
        if auto_migration and self.state in (State.BEHIND, State.EMPTY):
            return Step.APPLY
        if auto_migration and self.state is State.OLD_COMPLETE:
            return Step.HAND_OVER
        return Step.STOP


def judge_database(target: Target, revisions: Revisions, *, baseline_rows: Mapping[str, int],
                   missing_files: Callable[[Collection[str]], Sequence[str]],
                   differences: Callable[[Collection[str]], Sequence[str]], allowed_newer: str = "") -> Judgement:
    """Read the database and judge it; the arguments are those of ``judge``.

    A database that cannot be read is a state too, so this raises only what the two functions raise.
    """
    try:
        target, catalog = read_catalog(target, baseline_rows)
    except (MigrationError, WrongTargetError) as error:
        return Judgement(State.UNREADABLE, target, detail=str(error),
                         exit_code=getattr(error, "exit_code", EXIT_NEEDS_PERSON))
    return judge(target, catalog, revisions, baseline_rows=baseline_rows, missing_files=missing_files,
                 differences=differences, allowed_newer=allowed_newer)


def judge(target: Target, catalog: Catalog, revisions: Revisions, *, baseline_rows: Mapping[str, int],
          missing_files: Callable[[Collection[str]], Sequence[str]],
          differences: Callable[[Collection[str]], Sequence[str]], allowed_newer: str = "") -> Judgement:
    """The first state that fits.

    ``baseline_rows``: every object the baseline creates and how many rows it puts there (0 for none).
    ``missing_files``: the recorded file names -> the files of the previous method that are not among them.
    ``differences``: the recorded file names -> how the structure differs from the baseline; asked only when
    no file is missing.
    """
    def state(which: State, **found: Any) -> Judgement:
        return Judgement(which, target, head=revisions.heads[0], **found)

    if len(revisions.heads) > 1:
        return state(State.SEVERAL_HEADS, detail=f"{', '.join(revisions.heads)}: this version of the code lacks the "
                                                 "revision that merges them.")
    if catalog.objects.get(VERSION_TABLE, TABLE) != TABLE:
        return state(State.UNKNOWN, detail=f"{VERSION_TABLE} is a {catalog.objects[VERSION_TABLE]}, not a table.")
    versions = catalog.versions or ()
    if len(versions) > 1:
        return state(State.SEVERAL_VERSIONS, detail=", ".join(versions))
    if versions:
        version = versions[0]
        if version == revisions.heads[0]:
            return state(State.CURRENT, version=version)
        if version in revisions.known:
            return state(State.BEHIND, version=version)
        return state(State.NEWER, version=version, accepted=version == allowed_newer != "")

    if catalog.objects.get(LEDGER_TABLE, TABLE) != TABLE:
        return state(State.UNKNOWN, detail=f"{LEDGER_TABLE} is a {catalog.objects[LEDGER_TABLE]}, not a table.")
    others = set(catalog.objects) - {VERSION_TABLE}
    if target.kind == MYSQL:
        if not others:
            return state(State.EMPTY)
        if catalog.versions is not None:
            if _only_from_baseline(others, catalog.row_counts, baseline_rows):
                return state(State.INTERRUPTED_INSTALL, detail=(
                    "A new installation did not finish. An earlier version cannot use this database either. Make sure "
                    "that the server has never started with it, then create the database again."))
        elif LEDGER_TABLE in others:
            return state(State.OLD_MARIADB, detail=(
                "This version does not take over an existing MariaDB database. The earlier version can still use it."))
        return state(State.UNKNOWN)
    if not others or (others == {LEDGER_TABLE} and catalog.ledger == frozenset()):
        return state(State.EMPTY)
    if not catalog.ledger:
        return state(State.UNKNOWN)
    missing = tuple(missing_files(catalog.ledger))
    if missing:
        return state(State.OLD_INCOMPLETE, missing=missing)
    different = tuple(differences(catalog.ledger))
    return state(State.OLD_MISMATCH if different else State.OLD_COMPLETE, differences=different)


def _only_from_baseline(names: Collection[str], row_counts: Mapping[str, int],
                        baseline_rows: Mapping[str, int]) -> bool:
    return (all(name in baseline_rows for name in names)
            and all(count <= baseline_rows[name] for name, count in row_counts.items()))


# ── reading ──────────────────────────────────────────────────────────────────

def read_catalog(target: Target, baseline_rows: Mapping[str, int]) -> tuple[Target, Catalog]:
    """The target as the connection sees it, and its catalog. Raises when any part of it cannot be read."""
    if target.kind == SQLITE and _file_is_missing(target):
        return target, Catalog()
    engine = create_migration_engine(target, read_only=True)
    failures = (SQLAlchemyError, engine.dialect.loaded_dbapi.Error)
    try:
        connection = engine.connect()
    except failures as error:
        raise DatabaseUnavailable(f"No connection to {target.describe()} ({driver_message(error)})") from error
    try:
        seen = check_schema(connection.connection.driver_connection, target)
        return seen, _read(connection, target.kind, baseline_rows)
    except failures as error:
        original = getattr(error, "orig", None) or error
        passing = getattr(error, "connection_invalidated", False) or is_sqlite_busy(original)
        raise (DatabaseUnavailable if passing else UnreadableDatabase)(
            f"{target.describe()} cannot be read ({driver_message(error)})") from error
    finally:
        connection.close()


def _file_is_missing(target: Target) -> bool:
    """Whether the first connection would make the file. Raises when that cannot be known."""
    path = os.path.realpath(target.path)
    try:
        try:
            os.stat(path)
        except FileNotFoundError:
            # Without its folder the file may be on a disk that is not there now.
            if stat.S_ISDIR(os.stat(os.path.dirname(path)).st_mode):
                return True
            raise
    except OSError as error:
        raise DatabaseUnavailable(f"{target.describe()} cannot be looked up ({driver_message(error)})") from error
    return False


_OBJECTS = {
    SQLITE: "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') AND substr(name, 1, 7) <> 'sqlite_'",
    MYSQL: "SELECT table_name, table_type FROM information_schema.tables WHERE table_schema = DATABASE()",
}
_POSTGRES_OBJECTS = """
SELECT c.relname, c.relkind::text FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p', 'f', 'v', 'm', 'S')
AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d WHERE d.classid = 'pg_catalog.pg_class'::regclass
                AND d.objid = c.oid AND d.deptype = 'e')
"""
_KINDS = {"view": VIEW, "VIEW": VIEW, "SYSTEM VIEW": VIEW, "v": VIEW, "m": VIEW, "SEQUENCE": SEQUENCE, "S": SEQUENCE,
          "f": FOREIGN_TABLE}


def _read(connection: Connection, kind: str, baseline_rows: Mapping[str, int]) -> Catalog:
    def rows(sql: str) -> Sequence[Any]:
        return connection.exec_driver_sql(sql, execution_options={"no_parameters": True}).fetchall()

    def recorded(table: str, column: str) -> "list[str] | None":
        if objects.get(table) != TABLE:
            return None
        found = [row[0] for row in rows(f"SELECT {column} FROM {table}")]
        if not all(isinstance(name, str) and name for name in found):
            raise UnreadableDatabase(f"{table} has a row without a usable {column}")
        return found

    objects = {name: _KINDS.get(found, TABLE) for name, found in rows(_OBJECTS.get(kind, _POSTGRES_OBJECTS))}
    versions, ledger = recorded(VERSION_TABLE, "version_num"), recorded(LEDGER_TABLE, "filename")
    counts = {}
    if kind == MYSQL and versions == []:
        for name, found in objects.items():
            if found == TABLE and name in baseline_rows:
                # One row more than expected settles it, however large the table is.
                counts[name] = rows(f"SELECT COUNT(*) FROM (SELECT 1 FROM `{name}` LIMIT {baseline_rows[name] + 1}) "
                                    "AS some_rows")[0][0]
    return Catalog(objects, None if versions is None else tuple(sorted(versions)),
                   None if ledger is None else frozenset(ledger), counts)
