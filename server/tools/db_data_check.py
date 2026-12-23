#!/usr/bin/env python
"""Back up the PostgreSQL database of this installation, and prove that a restored copy holds the same data.

Run it in ``server/``::

    python tools/db_data_check.py backup  --file flowgate.dump
    python tools/db_data_check.py compare --digest flowgate.dump.digest.json --database flowgate_restored
    python tools/db_data_check.py compare --digest flowgate.dump.digest.json --database flowgate_restored \\
        --receipt flowgate.verified.json

``backup`` writes the dump and ``<file>.digest.json``, the summary of the same moment; the server may go on running.
``compare`` prints which tables, primary keys and columns differ, never their values, and writes the receipt only when
nothing does. The database is the one of the server's settings unless ``--database`` or ``--db`` names another.

Exit codes: 0 = done, or the same data; 1 = no connection, worth another try; 78 = different data, or something else
that a person has to look at.
"""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import replace
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from db_migration import data_check  # noqa: E402
from db_migration.errors import EXIT_NEEDS_PERSON, MigrationError  # noqa: E402
from db_migration.target import SQLITE, BootstrapDBError, Target, read_settings, resolve  # noqa: E402


def chosen_target(options: argparse.Namespace) -> Target:
    if options.db:
        return resolve({}, str(SERVER), db_type=SQLITE, path=os.path.abspath(options.db))
    target = resolve(read_settings(str(SERVER)), str(SERVER))
    if options.database is None:
        return target
    if target.kind == SQLITE:
        raise BootstrapDBError("--database names a database on a server, but the settings are for SQLite. Use --db.")
    return replace(target, database=options.database)


def show_target(target: Target) -> None:
    print(f"DB target: {target.describe()}", flush=True)


def back_up(options: argparse.Namespace) -> int:
    summary = data_check.back_up(chosen_target(options), options.file, show_target)
    print(f"Backup:  {os.path.abspath(options.file)}\nSummary: {summary}")
    return 0


def compare(options: argparse.Namespace) -> int:
    found = data_check.compare(options.digest, chosen_target(options), options.receipt, show_target)
    for name in found.allowed:
        print(f"Only in the database, as it may be: table {name}")
    if found.differences:
        print(f"DIFFERENT: {len(found.differences)} findings")
        for difference in found.differences:
            print(f"  {difference}")
        if options.receipt:
            print("No receipt was written.")
        return EXIT_NEEDS_PERSON
    print(f"The same: {found.tables} tables, {found.rows} rows")
    if options.receipt:
        print(f"Receipt: {os.path.abspath(options.receipt)}")
    return 0


def main(arguments: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True, metavar="command")
    backup = commands.add_parser("backup", help="dump a PostgreSQL database and summarize the same moment")
    backup.add_argument("--file", required=True, help="the new dump file")
    backup.set_defaults(run=back_up, db=None)
    comparison = commands.add_parser("compare", help="compare a database with a summary")
    comparison.add_argument("--digest", required=True, help="the summary to compare with")
    comparison.add_argument("--receipt", help="the new file to write when the restored database is the same")
    comparison.set_defaults(run=compare)
    place = comparison.add_mutually_exclusive_group()
    place.add_argument("--db", help="a SQLite file instead of the database of the settings")
    for group in (backup, place):
        group.add_argument("--database", help="another database on the server of the settings")
    options = parser.parse_args(arguments)
    try:
        return options.run(options)
    except (BootstrapDBError, MigrationError, OSError) as error:
        print(f"[!] {error}", file=sys.stderr)
        return getattr(error, "exit_code", EXIT_NEEDS_PERSON)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
