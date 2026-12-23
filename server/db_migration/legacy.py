"""Taking over a database that the migration files of the previous method made.

A database with every file applied and the structure of the baseline gets the version ``baseline``. Besides the version
table, only PostgreSQL foreign keys that the rename of a module left DEFERRABLE are changed: they become NOT DEFERRABLE
again. The ledger ``migrations`` stays as it is, so that the earlier version can still use the database.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Collection

from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy.exc import SQLAlchemyError

from db_migration.backup import back_up, prune_backups
from db_migration.compare import (COLUMN, FOREIGN_KEY, INDEX, PRIMARY_KEY, TRIGGER, AllowedDifferencesError, Comparison,
                                  Difference, Problem, _connected, _quoted, compare_database, read_allowed_differences)
from db_migration.engine import create_migration_engine
from db_migration.errors import MigrationError, RevisionFolderError, driver_message
from db_migration.renames import match_names
from db_migration.revisions import SCRIPT_LOCATION, alembic_config, read_revisions
from db_migration.state import TABLE, VERSION_TABLE, Judgement, State, judge_database
from db_migration.statements import run_statements
from db_migration.target import POSTGRES, SQLITE, Target

log = logging.getLogger(__name__)

BASELINE = "baseline"
# The last version that applies the files itself, and so the way on for a database that lacks some of them.
BRIDGE_VERSION = "v0.2.0"
OLD_FILES = SCRIPT_LOCATION.parent

# The version table as Alembic creates it, and what a database has under that name: kind and definition. Whatever else
# hangs on the table could act on other tables as soon as the version is written.
_VERSION_TABLE = {
    SQLITE: {(TABLE, VERSION_TABLE), (COLUMN, "version_num VARCHAR(32) NOT NULL PRIMARY KEY")},
    POSTGRES: {(TABLE, VERSION_TABLE), (COLUMN, "version_num character varying(32) NOT NULL"),
               (PRIMARY_KEY, "PRIMARY KEY (version_num)")},
}
_FOUND_VERSION_TABLE = {
    SQLITE: f"""
SELECT type, name FROM sqlite_master WHERE lower(tbl_name) = '{VERSION_TABLE}' AND substr(name, 1, 7) <> 'sqlite_'
UNION ALL SELECT '{COLUMN}', name || ' ' || upper(type) || CASE WHEN "notnull" THEN ' NOT NULL' ELSE '' END
    || CASE WHEN dflt_value IS NULL THEN '' ELSE ' DEFAULT' END || CASE WHEN pk THEN ' PRIMARY KEY' ELSE '' END
FROM pragma_table_xinfo('{VERSION_TABLE}')
""",
    POSTGRES: f"""
WITH version AS (
    SELECT c.oid, c.relname, c.relkind FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = current_schema() AND c.relname = '{VERSION_TABLE}' AND c.relkind IN ('r', 'p')
)
SELECT '{TABLE}', relname || CASE relkind WHEN 'p' THEN ' PARTITIONED' ELSE '' END FROM version
UNION ALL SELECT '{COLUMN}', a.attname || ' ' || pg_catalog.format_type(a.atttypid, a.atttypmod)
    || CASE WHEN a.attnotnull THEN ' NOT NULL' ELSE '' END || CASE WHEN a.atthasdef THEN ' DEFAULT' ELSE '' END
FROM version v JOIN pg_catalog.pg_attribute a ON a.attrelid = v.oid AND a.attnum > 0 AND NOT a.attisdropped
UNION ALL SELECT CASE c.contype WHEN 'p' THEN '{PRIMARY_KEY}' ELSE 'constraint' END,
    pg_catalog.pg_get_constraintdef(c.oid)
FROM version v JOIN pg_catalog.pg_constraint c ON c.conrelid = v.oid WHERE c.contype <> 'n'
UNION ALL SELECT '{INDEX}', i.relname::text
FROM version v JOIN pg_catalog.pg_index x ON x.indrelid = v.oid JOIN pg_catalog.pg_class i ON i.oid = x.indexrelid
WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint c WHERE c.conindid = i.oid AND c.conrelid = v.oid)
UNION ALL SELECT '{TRIGGER}', t.tgname::text
FROM version v JOIN pg_catalog.pg_trigger t ON t.tgrelid = v.oid WHERE NOT t.tgisinternal
UNION ALL SELECT 'rule', r.rulename::text FROM version v JOIN pg_catalog.pg_rewrite r ON r.ev_class = v.oid
UNION ALL SELECT 'policy', p.polname::text FROM version v JOIN pg_catalog.pg_policy p ON p.polrelid = v.oid
""",
}


@dataclass(frozen=True)
class Examination:
    judgement: Judgement
    warnings: tuple[str, ...] = ()
    allowed: tuple[str, ...] = ()   # what only the database has, and may have


def shipped_files(kind: str) -> frozenset[str]:
    names = frozenset(path.name for path in (OLD_FILES / kind).glob("*.sql"))
    if not names:   # nothing would be missing from any database
        raise RevisionFolderError(f"There are no migration files of the previous method in {OLD_FILES / kind}")
    return names


def examine(target: Target, *, allowed_newer: str = "",
            location: "str | os.PathLike[str]" = SCRIPT_LOCATION) -> Examination:
    """Judge ``target`` with all that is known about the previous method. Nothing is written."""
    revisions, baseline = read_revisions(location), _baseline(location)
    compared: list[Comparison] = []
    deferrable: list[tuple[str, str]] = []

    def missing_files(recorded: Collection[str]) -> list[str]:
        shipped = shipped_files(target.kind)
        return sorted(shipped - match_names(recorded, shipped)[0])

    def differences(recorded: Collection[str]) -> list[str]:
        _present, unknown = match_names(recorded, shipped_files(target.kind))
        try:
            comparison = compare_database(target, baseline.statements(target.kind), allowed=read_allowed_differences(),
                                          unknown_records=unknown)
        except AllowedDifferencesError as error:
            if error.comparison is None:
                raise
            comparison = error.comparison   # with every difference, also the one the list may not name
        compared.append(comparison)
        found = [*comparison.differences, *_version_table_differences(target)]
        if target.kind == POSTGRES and all(_is_only_deferrable(difference) for difference in found):
            for difference in found:
                table, _dot, name = difference.name.partition(".")
                deferrable.append((table, name))
            return []
        return [str(difference) for difference in found]

    judgement = judge_database(target, revisions, baseline_rows=baseline.created_objects(target.kind),
                               missing_files=missing_files, differences=differences, allowed_newer=allowed_newer)
    judgement = replace(judgement, deferrable_keys=tuple(deferrable))
    return Examination(judgement, tuple(warning for found in compared for warning in found.warnings),
                       tuple(f"{entry.kind} {entry.name}" for found in compared for entry in found.allowed))


def _is_only_deferrable(difference: Difference) -> bool:
    """Whether this is a foreign key as earlier versions left it when they renamed a module."""
    return (difference.problem is Problem.DIFFERENT and difference.kind == FOREIGN_KEY
            and difference.found == f"{difference.expected} DEFERRABLE")


def _version_table_differences(target: Target) -> list[Difference]:
    """How a version table that is there before the handover differs from the one Alembic creates."""
    with _connected(target, read_only=True) as (connection, _seen):
        found = {tuple(row) for row in connection.exec_driver_sql(_FOUND_VERSION_TABLE[target.kind])}
    if not found:
        return []
    expected = _VERSION_TABLE[target.kind]
    return [*(Difference(Problem.EXTRA, kind, VERSION_TABLE, found=text) for kind, text in sorted(found - expected)),
            *(Difference(Problem.MISSING, kind, VERSION_TABLE, expected=text)
              for kind, text in sorted(expected - found))]


def hand_over(judgement: Judgement, location: "str | os.PathLike[str]" = SCRIPT_LOCATION) -> "Path | None":
    """Record the baseline as the version of an ``OLD_COMPLETE`` database and reset its ``deferrable_keys``.

    The caller holds the lock. A SQLite database is backed up first; returns that backup. Its old backups go when
    nothing is left to apply.
    """
    if judgement.state is not State.OLD_COMPLETE:
        raise ValueError(f"a database that is {judgement.state.name} cannot be handed over")
    target = judgement.target
    saved = back_up(target.path, judgement.head) if target.kind == SQLITE else None
    engine = create_migration_engine(target)
    try:
        script = ScriptDirectory.from_config(alembic_config(location))
        # Not alembic.command.stamp: that commits the new table before the version is in it.
        with engine.begin() as connection:
            run_statements(connection, [f"ALTER TABLE {_quoted(table)} ALTER CONSTRAINT {_quoted(name)} NOT DEFERRABLE"
                                        for table, name in judgement.deferrable_keys])
            MigrationContext.configure(connection).stamp(script, BASELINE)
    except (SQLAlchemyError, engine.dialect.loaded_dbapi.Error, CommandError) as error:
        raise MigrationError(f"{target.describe()} was not handed over ({driver_message(error)})") from error
    if saved is not None and judgement.head == BASELINE:
        try:
            prune_backups(target.path, judgement.head)
        except OSError as error:
            log.warning("old backups of %s could not be removed: %s", target.path, error)
    return saved


def explain(judgement: Judgement) -> list[str]:
    """Why a start stops at this database and what a person can do, in lines."""
    if judgement.state is State.OLD_INCOMPLETE:
        return [f"Migration files that are not applied yet: {len(judgement.missing)}",
                *(f"  {name}" for name in judgement.missing),
                f"Start the server once with {BRIDGE_VERSION}, then use this version again. "
                "The database was not changed."]
    if judgement.state is State.OLD_MISMATCH:
        return [f"Differences from the baseline: {len(judgement.differences)}",
                *(f"  {difference}" for difference in judgement.differences),
                "The database was not changed. The earlier version can still use it."]
    return [judgement.detail] if judgement.detail else []


def _baseline(location: "str | os.PathLike[str]") -> Any:
    try:
        return ScriptDirectory.from_config(alembic_config(location)).get_revision(BASELINE).module
    except CommandError as error:
        raise RevisionFolderError(f"There is no revision {BASELINE} in {location}") from error
