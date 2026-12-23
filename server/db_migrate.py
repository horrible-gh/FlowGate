#!/usr/bin/env python
"""Show the version of the database of this installation, take over a database of the previous method, or bring it up
to date.

Run it in ``server/``::

    python db_migrate.py status
    python db_migrate.py check
    python db_migrate.py handover --database flowgate_rehearsal --rehearsal
    python db_migrate.py handover --verified-backup flowgate.verified.json
    python db_migrate.py upgrade

``status`` and ``check`` change nothing. ``handover`` records the version. On PostgreSQL it also resets the foreign keys
that the rename of a module left DEFERRABLE, and it needs the receipt of ``tools/db_data_check.py``. ``upgrade`` does
what a start with ``AUTO_MIGRATION=true`` does to the structure, whatever that setting says. The database is the one of
the server's settings unless ``--database`` or ``--db`` names another.

Exit codes: 0 = done, or nothing to do; 1 = no connection or no lock, worth another try; 78 = a person has to look at
it.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from contextlib import contextmanager
from dataclasses import replace
from typing import Iterator

from alembic.script import ScriptDirectory
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from db_migration.data_check import check_receipt
from db_migration.engine import create_migration_engine
from db_migration.errors import EXIT_NEEDS_PERSON, DatabaseUnavailable, MigrationError, driver_message
from db_migration.legacy import BASELINE, BRIDGE_VERSION, Examination, examine, explain, hand_over
from db_migration.lock import migration_lock
from db_migration.revisions import SCRIPT_LOCATION, alembic_config
from db_migration.runner import apply_revisions
from db_migration.state import Judgement, State, Step, read_catalog
from db_migration.target import (POSTGRES, SQLITE, BootstrapDBError, Target, _read_env_file, check_start_folder,
                                 read_settings, resolve)

SERVER = os.path.dirname(os.path.abspath(__file__))
_MANAGED = (State.CURRENT, State.BEHIND)


def configured_target() -> Target:
    values = read_settings(SERVER)
    target = resolve(values, SERVER)
    check_start_folder(values, target)
    return target


def start_setting(name: str) -> "str | None":
    """What the next start reads for a setting that is not part of the address; None when it is nowhere."""
    read_settings(SERVER)   # puts the saved start settings into the environment
    values = {**_read_env_file(SERVER), **os.environ}
    return {key.upper(): values[key] for key in sorted(values, reverse=True)}.get(name)


def auto_migration() -> bool:
    given = start_setting("AUTO_MIGRATION")
    try:
        return given is None or TypeAdapter(bool).validate_python(given)   # as the server's settings read it
    except ValidationError:
        raise BootstrapDBError(f"AUTO_MIGRATION={given!r} is neither true nor false. The server does not start with "
                               "it.") from None


def judged(target: Target) -> Examination:
    return examine(target, allowed_newer=start_setting("DB_ALLOWED_NEWER_REVISION") or "")


def is_managed(judgement: Judgement) -> bool:
    return judgement.state in _MANAGED or judgement.accepted


def chosen_target(options: argparse.Namespace) -> Target:
    if options.db:
        return resolve({}, SERVER, db_type=SQLITE, path=os.path.abspath(options.db))
    target = configured_target()
    if not options.database:
        return target
    if target.kind == SQLITE:
        raise BootstrapDBError("--database names a database on a server, but the settings are for SQLite. Use --db.")
    return replace(target, database=options.database)


def connected_target(options: argparse.Namespace) -> Target:
    """The target as the connection sees it. Its line is printed first, also when there is no connection."""
    target = chosen_target(options)
    try:
        target, _catalog = read_catalog(target, {})
    finally:
        print(f"DB target: {target.describe()}", flush=True)
    return target


def show(found: Examination) -> None:
    judgement = found.judgement
    print(f"State: {judgement.state.value}")
    if judgement.version:
        print(f"Version: {judgement.version} (newest: {judgement.head})")
    if judgement.accepted:
        print("DB_ALLOWED_NEWER_REVISION names this version, so the server starts without applying anything.")
    for line in explain(judgement):
        print(line)
    for name in found.allowed:
        print(f"Only in the database, as it may be: {name}")
    for warning in found.warnings:
        print(f"Warning: {warning}")


def earliest_code(version: str, location: "str | os.PathLike[str]" = SCRIPT_LOCATION) -> str:
    """The oldest revision whose code can use a database at ``version``: only ``code_ok`` revisions came after it."""
    script = ScriptDirectory.from_config(alembic_config(location))
    applied = list(script.walk_revisions(head=version))   # newest first
    needs_backup = {revision.revision for revision in applied
                    if getattr(revision.module, "rollback", "restore") != "code_ok"}
    return [revision.revision for revision in applied
            if needs_backup <= {known.revision for known in script.walk_revisions(head=revision.revision)}][-1]


def status(options: argparse.Namespace) -> int:
    found = judged(connected_target(options))
    show(found)
    automatic = auto_migration()
    step = found.judgement.next_step(automatic)
    print(f"Next start with AUTO_MIGRATION={str(automatic).lower()}: {step.value}")
    if step is Step.STOP and found.judgement.next_step(True) is not Step.STOP:
        print("Before that start, run: python db_migrate.py upgrade")
    if found.judgement.state is State.CURRENT:
        earliest = earliest_code(found.judgement.version)
        # The version before the baseline does not read the version table and finds its own ledger unchanged.
        print("The code alone can go back to: "
              + (f"{BASELINE}, {BRIDGE_VERSION}" if earliest == BASELINE else earliest))
    return 0


def check(options: argparse.Namespace) -> int:
    found = judged(connected_target(options))
    show(found)
    if found.judgement.state is State.OLD_COMPLETE:
        print("The database can be handed over.")
        return 0
    return 0 if is_managed(found.judgement) else found.judgement.exit_code


def refuse_wrong_rehearsal(options: argparse.Namespace, target: Target) -> None:
    if not options.database:
        raise MigrationError("--rehearsal needs --database <copy>.")
    if target.kind == POSTGRES and _database_number(target) == _database_number(configured_target()):
        raise MigrationError("--rehearsal is for a copy, but --database names the database of the settings.")


def _database_number(target: Target) -> tuple:
    """What tells two databases apart even when a name was left to its default or stands for another one."""
    engine = create_migration_engine(target, read_only=True)
    try:
        with engine.connect() as connection:
            return tuple(connection.exec_driver_sql(
                "SELECT d.oid::text, (SELECT s.system_identifier::text FROM pg_catalog.pg_control_system() s) "
                "FROM pg_catalog.pg_database d WHERE d.datname = current_database()").one())
    except (SQLAlchemyError, engine.dialect.loaded_dbapi.Error) as error:
        raise DatabaseUnavailable(f"{target.describe()} cannot be identified ({driver_message(error)})") from error


def handover(options: argparse.Namespace) -> int:
    target = connected_target(options)
    if options.rehearsal:
        refuse_wrong_rehearsal(options, target)
    elif target.kind == POSTGRES and not options.verified_backup:
        raise MigrationError("A PostgreSQL database is handed over only with --verified-backup <receipt>.")
    found = judged(target)   # before the lock, which leaves a file beside a SQLite database
    if found.judgement.state is State.OLD_COMPLETE:
        with migration_lock(target):
            found = judged(target)
            if found.judgement.state is State.OLD_COMPLETE:
                if options.verified_backup:
                    check_receipt(options.verified_backup, target)
                return _hand_over(found)
    show(found)
    if not is_managed(found.judgement):
        return found.judgement.exit_code
    if options.verified_backup:   # nothing is left to write, but a receipt that does not fit is no success
        check_receipt(options.verified_backup, target)
    return 0


def _hand_over(found: Examination) -> int:
    show(found)
    hand_over(found.judgement)
    print(f"Handed over: version {BASELINE}")
    return 0


def upgrade(options: argparse.Namespace) -> int:
    target = connected_target(options)
    with migration_lock(target):
        while True:
            found = judged(target)
            step = found.judgement.next_step(True)
            if step is Step.HAND_OVER:
                _hand_over(found)
            elif step is Step.APPLY:
                apply_revisions(found.judgement)
            else:
                break
    show(found)
    return 0 if step is Step.START else found.judgement.exit_code


@contextmanager
def progress_shown() -> Iterator[None]:
    """Print what ``db_migration`` logs as it happens, so that it is there too when a later revision fails."""
    log, console = logging.getLogger("db_migration"), logging.StreamHandler(sys.stdout)
    level = log.level
    log.addHandler(console)
    log.setLevel(logging.INFO)
    try:
        yield
    finally:
        log.removeHandler(console)
        log.setLevel(level)


def main(arguments: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True, metavar="command")
    parsers = {}
    for run, text in ((status, "show the state of the database and what the next start does"),
                      (check, "tell whether the database can be handed over, with every difference"),
                      (handover, "take over a database of the previous method"),
                      (upgrade, "hand over and apply what is missing, as a start does")):
        command = parsers[run] = commands.add_parser(run.__name__, help=text)
        command.set_defaults(run=run)
        place = command.add_mutually_exclusive_group()
        place.add_argument("--database", help="another database on the server of the settings")
        place.add_argument("--db", help="a SQLite file instead of the database of the settings")
    proof = parsers[handover].add_mutually_exclusive_group()
    proof.add_argument("--verified-backup", metavar="RECEIPT", help="the receipt of tools/db_data_check.py compare")
    proof.add_argument("--rehearsal", action="store_true", help="the database is a copy, so no receipt is needed")
    options = parser.parse_args(arguments)
    try:
        with progress_shown():
            return options.run(options)
    except (BootstrapDBError, MigrationError, OSError) as error:
        print(f"[!] {error}", file=sys.stderr)
        return getattr(error, "exit_code", EXIT_NEEDS_PERSON)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
