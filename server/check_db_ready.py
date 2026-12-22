#!/usr/bin/env python3
"""Report whether the configured DB is at the version of this code.

The installers need more than "the DB file exists": SQLite creates that file the
moment the server first connects, long before the schema and the rows the admin
bootstrap relies on are there. Readiness means that `alembic_version` holds
exactly one row, that it is the newest revision of this code, and that the
connection is in the schema DB_SCHEMA names. Nothing is written.

Usage:
    python check_db_ready.py                      # one-shot check
    python check_db_ready.py --db /path/flowgate.db --wait 180

Exit codes: 0 = ready, 1 = not ready (missing DB, another version, timeout, or a
connection outside DB_SCHEMA, which --wait does not wait for).
"""

import argparse
import io
import os
import sys
import time

import db_bootstrap as dbb
from db_migration import target as db_target
from db_migration.errors import RevisionFolderError
from db_migration.revisions import read_revisions
from db_migration.target import BootstrapDBError, WrongTargetError

# Force UTF-8 so output does not break in Windows cp932/cp949 consoles
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# config.py is deliberately NOT imported: importing it applies the revisions, which
# would advance the very state this script exists to observe.


def recorded_versions(target, on_connect):
    """Rows of the version table, or None if the DB cannot be read yet.

    `on_connect` gets the target as the connection sees it. A connection that is in
    the wrong schema raises WrongTargetError.

    SQLite is opened read-only so a missing file is reported rather than created
    as an empty DB. The networked engines cannot be created by connecting, so they
    need no such guard; an unreachable server or an absent version table both mean
    "not ready yet", which is what None conveys.
    """
    try:
        conn, seen = dbb.open_target(target, readonly=True)
    except WrongTargetError:
        raise
    except Exception:
        # BootstrapDBError (missing file / bad settings) or any driver-specific
        # connection error — both mean "cannot tell yet", i.e. not ready.
        return None
    on_connect(seen)
    try:
        rows = dbb.rows(dbb.execute(conn, target.kind, "SELECT version_num FROM alembic_version"))
    except Exception:
        # Table absent (nothing is applied yet), DB locked mid-write, or the
        # connection dropped. Each driver raises its own class, so catch broadly.
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return tuple(r["version_num"] for r in rows)


def main() -> int:
    ap = argparse.ArgumentParser(description="Check whether the DB is at the version of this code.")
    ap.add_argument("--db", default=None, help="SQLite path override (default: $DB_PATH or server/flowgate.db). Ignored for mysql/postgres, which use the DB_* settings.")
    ap.add_argument("--db-type", default=None, help="Engine override (default: $DB_TYPE, else sqlite3)")
    ap.add_argument("--wait", type=float, default=0, help="Poll up to this many seconds (default: one-shot)")
    ap.add_argument("--interval", type=float, default=1.0, help="Seconds between polls")
    ap.add_argument("--quiet", action="store_true", help="Suppress progress output")
    args = ap.parse_args()

    def say(msg):
        if not args.quiet:
            print(msg, flush=True)

    # An explicit --db names a SQLite file, so it settles the engine on its own.
    # Without this the ambient $DB_TYPE would win and `--db some.sqlite` could go
    # and probe a completely different (networked) database instead.
    db_type_arg = args.db_type
    if db_type_arg is None and args.db:
        db_type_arg = "sqlite3"
    try:
        target = db_target.resolve(db_target.read_settings(BASE_DIR), BASE_DIR, db_type=db_type_arg, path=args.db)
        heads = read_revisions().heads
    except (BootstrapDBError, RevisionFolderError) as exc:
        say(f"[!] {exc}")
        return 1
    if len(heads) > 1:
        say(f"[!] This code has more than one newest revision: {', '.join(heads)}")
        return 1

    shown = []

    def show_once(seen):
        if not shown:
            shown.append(seen)
            say(f"    DB target: {seen.describe()}")

    deadline = time.monotonic() + max(args.wait, 0)
    last_found = None
    while True:
        try:
            versions = recorded_versions(target, show_once)
        except WrongTargetError as exc:
            say(f"[!] {exc}")
            return 1
        if versions == heads:
            say(f"    DB ready — version {heads[0]}.")
            return 0

        found = ", ".join(versions or ()) or "none"
        if found != last_found:
            say(f"    Waiting for version {heads[0]}... found: {found}")
            last_found = found

        if time.monotonic() >= deadline:
            if versions is None:
                say(f"[!] DB not readable yet: {target.describe()}")
            else:
                say(f"[!] The DB is not at version {heads[0]}: {found}")
            return 1
        time.sleep(max(args.interval, 0.05))


if __name__ == "__main__":
    sys.exit(main())
