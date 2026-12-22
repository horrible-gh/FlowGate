#!/usr/bin/env python
"""One-off data migration: copy every row from the SQLite ``flowgate.db`` into a
target PostgreSQL or MariaDB/MySQL database.

The target *schema* is built by ``db_migration``, as at a server start, so this
tool only moves DATA. Point it at an EMPTY target database (it will create the
tables, then load the rows).

Run from the ``server/`` directory::

    # Postgres
    python tools/migrate_data.py --target postgres \
        --host <host> --port 5432 --user <user> --password <password> \
        --database <database> --schema public

    # MariaDB / MySQL
    python tools/migrate_data.py --target mysql \
        --host <host> --port 3306 --user <user> --password <password> \
        --database <database>

Source defaults to ``./flowgate.db`` (override with ``--sqlite-path``).
``--schema`` has to be the schema the PostgreSQL account connects to.
Use ``--no-migrate`` to skip schema creation (target already has the schema).
Use ``--dry-run`` to print the plan and per-table row counts without writing.
"""

import argparse
import os
import sys
from typing import NamedTuple

# Make sure we can import the server's modules regardless of the invoking CWD.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SERVER_DIR = os.path.dirname(_THIS_DIR)
if _SERVER_DIR not in sys.path:
    sys.path.insert(0, _SERVER_DIR)

from db_migration.engine import create_migration_engine  # noqa: E402
from db_migration.errors import EXIT_NEEDS_PERSON, MigrationError  # noqa: E402
from db_migration.legacy import examine, explain, hand_over  # noqa: E402
from db_migration.lock import migration_lock  # noqa: E402
from db_migration.runner import apply_revisions  # noqa: E402
from db_migration.state import Step, read_catalog  # noqa: E402
from db_migration.target import (POSTGRES, SQLITE, BootstrapDBError, Target,  # noqa: E402
                                 WrongTargetError)

# Never import ``flowgate`` here: its database package loads ``config``, which
# prepares the database of this installation.

# Tables that must never be copied: ``alembic_version`` and ``migrations`` say
# what was applied to the target itself, and ``sqlite_sequence`` is a
# SQLite-internal bookkeeping table.
EXCLUDED_TABLES = {"alembic_version", "migrations", "sqlite_sequence"}


def fetch_all(engine, sql, params=None):
    with engine.connect() as connection:
        return [dict(row) for row in connection.exec_driver_sql(sql, params).mappings()]


# --------------------------------------------------------------------------- #
# Source (SQLite) introspection
# --------------------------------------------------------------------------- #
def list_source_tables(src):
    rows = fetch_all(
        src,
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )
    return [r["name"] for r in rows if r["name"] not in EXCLUDED_TABLES]


class ForeignKey(NamedTuple):
    columns: tuple
    parent: str
    parent_columns: tuple
    row_key: tuple      # primary key of the table that holds ``columns``
    can_wait: bool      # a row may be loaded without these values and get them later


def foreign_keys(src, tables):
    """``{table: [ForeignKey]}`` as the source declares them."""
    names = {t.lower(): t for t in tables}
    info = {t: fetch_all(src, f'PRAGMA table_info("{t}")') for t in tables}
    row_keys = {t: tuple(c["name"] for c in sorted(info[t], key=lambda c: c["pk"]) if c["pk"]) for t in tables}
    found = {}
    for t in tables:
        nullable = {c["name"] for c in info[t] if not c["notnull"] and not c["pk"]}
        by_id = {}
        for r in fetch_all(src, f'PRAGMA foreign_key_list("{t}")'):
            by_id.setdefault(r["id"], []).append(r)
        found[t] = []
        for parts in by_id.values():
            parts.sort(key=lambda r: r["seq"])
            columns = tuple(r["from"] for r in parts)
            parent = names.get(parts[0]["table"].lower(), parts[0]["table"])
            # SQLite reports no parent column when the declaration leaves it out: the primary key is meant.
            parent_columns = tuple(r["to"] for r in parts) if parts[0]["to"] else row_keys.get(parent, ())
            can_wait = parts[0]["on_delete"] == "SET NULL" and nullable.issuperset(columns) and bool(row_keys[t])
            found[t].append(ForeignKey(columns, parent, parent_columns, row_keys[t], can_wait))
    return found


def ancestors(table, parents):
    """The tables that ``table`` needs, directly or through others; itself too when it is in a cycle."""
    found, pending = set(), list(parents[table])
    while pending:
        t = pending.pop()
        if t not in found:
            found.add(t)
            pending.extend(parents[t])
    return found


def load_order(keys):
    """Order tables so a parent is loaded before its children.

    Returns ``(order, postponed, stuck)``. In a cycle, ``postponed`` maps a table
    to the foreign keys whose values have to wait until every table is loaded.
    ``stuck`` lists the tables of a cycle that has no such key. Self-references
    are ignored (handled by the row-wise multi-pass loader).
    """
    def parents_of(t, without=()):
        return {k.parent for k in keys[t] if k not in without and k.parent in keys and k.parent != t}

    parents = {t: parents_of(t) for t in keys}
    postponed = {}
    for t in keys:
        waiting = [k for k in keys[t] if k.can_wait and k.parent in parents[t] and t in ancestors(k.parent, parents)]
        if waiting:
            postponed[t] = waiting
    parents = {t: parents_of(t, postponed.get(t, ())) for t in keys}

    order, placed = [], set()
    while len(order) < len(keys):
        ready = [t for t in keys if t not in placed and parents[t] <= placed]
        if not ready:
            remaining = sorted(t for t in keys if t not in placed)
            return order + remaining, postponed, [t for t in remaining if t in ancestors(t, parents)]
        order.extend(ready)
        placed.update(ready)
    return order, postponed, []


def has_parent(connection, key, row, left_out):
    """Whether the source holds the parent of ``row`` and that parent is not in ``left_out``."""
    values = tuple(row[c] for c in key.columns)
    if None in values:
        return True
    if key.parent not in left_out:
        return False
    where = " AND ".join(f'"{c}" = ?' for c in key.parent_columns)
    parent = connection.exec_driver_sql(f'SELECT * FROM "{key.parent}" WHERE {where}', values).first()
    return parent is not None and tuple(parent) not in left_out[key.parent]


def find_orphans(src, table, keys, rows, left_out):
    """Positions in ``rows`` of those whose parent the source lacks, or left out for that reason.

    ``left_out`` maps every source table to such rows; the ones found are added.
    """
    found, pending = set(), dict(enumerate(rows))
    with src.connect() as connection:
        while True:
            orphans = [i for i, row in pending.items()
                       if not all(has_parent(connection, k, row, left_out) for k in keys)]
            if not orphans:
                return found
            found.update(orphans)
            left_out[table].update(tuple(pending.pop(i).values()) for i in orphans)


# --------------------------------------------------------------------------- #
# Target schema introspection (for type coercion)
# --------------------------------------------------------------------------- #
def target_tables(tgt, db_type, schema, database):
    """Tables that actually exist on the target.

    Some source tables (e.g. the 2FA ``totp_auth`` / ``backup_codes``) are
    created at app runtime by the auth2fa library, not by the revisions, so a
    freshly prepared target may not have them.
    """
    where = "table_schema = %s"
    arg = database if db_type == "mysql" else (schema or "public")
    rows = fetch_all(
        tgt,
        f"SELECT table_name FROM information_schema.tables WHERE {where}",
        (arg,),
    )
    return {r["table_name"] for r in rows}


def target_boolean_columns(tgt, db_type, schema, database):
    """Map ``table -> {boolean column names}`` on the target.

    Only Postgres has a native BOOLEAN type that rejects integer 0/1; MySQL
    stores booleans as TINYINT(1) and accepts 0/1 directly, so this is a no-op
    there.
    """
    if db_type != "postgres":
        return {}
    rows = fetch_all(
        tgt,
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = %s AND data_type = 'boolean'",
        (schema or "public",),
    )
    out = {}
    for r in rows:
        out.setdefault(r["table_name"], set()).add(r["column_name"])
    return out


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
def quote_ident(name, db_type):
    if db_type == "mysql":
        return f"`{name}`"
    return f'"{name}"'


def coerce_row(row, columns, bool_cols):
    vals = []
    for c in columns:
        v = row[c]
        if c in bool_cols and v is not None:
            v = bool(v)
        vals.append(v)
    return tuple(vals)


def reason_of(error):
    return (str(error).splitlines() or [type(error).__name__])[0]


def _row_multipass(tgt, table, insert_sql, data, db_type):
    """Row-wise multi-pass loader, used when the bulk insert fails.

    Inserts every row it can, retrying across passes so self-referential / out-
    of-order rows still land. Rows that never succeed (e.g. orphaned FK
    references — SQLite does not enforce FKs, the target does) are returned as
    ``rejected`` rather than aborting the whole migration.

    Returns ``(inserted, rejected)``; ``rejected`` maps the position of a row in
    ``data`` to the reason.
    """
    with tgt.begin() as tx:
        if db_type == "mysql":
            tx.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
        pending, inserted = range(len(data)), 0
        while pending:
            failed = {}
            for position in pending:
                if db_type == "postgres":
                    tx.exec_driver_sql("SAVEPOINT sp_row")
                try:
                    tx.exec_driver_sql(insert_sql, data[position])
                    if db_type == "postgres":
                        tx.exec_driver_sql("RELEASE SAVEPOINT sp_row")
                    inserted += 1
                except Exception as e:
                    if db_type == "postgres":
                        tx.exec_driver_sql("ROLLBACK TO SAVEPOINT sp_row")
                    failed[position] = reason_of(e)
            if len(failed) == len(pending):
                # No progress this pass: the rest are genuinely unloadable.
                # Keep what we have, report the rest.
                return inserted, failed
            pending = list(failed)
    return inserted, {}


def load_table(tgt, table, rows, db_type, bool_cols):
    """Insert ``rows`` (list of dicts) into ``table`` in its own transaction.

    Fast path is a single executemany; because tables are truncated first and
    loaded parents-before-children, FK constraints are satisfied without needing
    to disable enforcement. A per-table transaction also bounds lock usage
    (avoids ``max_locks_per_transaction`` exhaustion on big tables). If the bulk
    insert fails (e.g. an intra-table self-reference ordering issue) we fall
    back to a row-wise multi-pass loader, whose result this returns.
    """
    columns = list(rows[0].keys())
    col_sql = ", ".join(quote_ident(c, db_type) for c in columns)
    placeholders = ", ".join(["%s"] * len(columns))
    insert_sql = (
        f"INSERT INTO {quote_ident(table, db_type)} ({col_sql}) "
        f"VALUES ({placeholders})"
    )
    data = [coerce_row(r, columns, bool_cols) for r in rows]

    # Fast path: chunked multi-row INSERT — one network round-trip per chunk
    # (``INSERT INTO t (...) VALUES (...),(...),...``). Driver executemany helpers
    # round-trip per row over the network, which is the slow part here.
    one_row = "(" + ", ".join(["%s"] * len(columns)) + ")"
    base_sql = f"INSERT INTO {quote_ident(table, db_type)} ({col_sql}) VALUES "
    # Keep bound params under the protocol limit (~65535 for psycopg2).
    chunk_rows = max(1, 60000 // max(1, len(columns)))

    try:
        with tgt.begin() as tx:
            if db_type == "mysql":
                tx.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
            for i in range(0, len(data), chunk_rows):
                chunk = data[i:i + chunk_rows]
                sql = base_sql + ", ".join([one_row] * len(chunk))
                flat = tuple(v for row in chunk for v in row)
                tx.exec_driver_sql(sql, flat)
        return len(data), {}
    except Exception:
        # Fall back to the resilient row-wise path (isolates bad rows).
        return _row_multipass(tgt, table, insert_sql, data, db_type)


def fill_postponed(tgt, table, key, rows, bool_cols):
    """Give loaded rows the values of ``key`` that had to wait; returns a reason for each value refused."""
    assigned = ", ".join(f'"{c}" = %s' for c in key.columns)
    where = " AND ".join(f'"{c}" = %s' for c in key.row_key)
    refused = []
    with tgt.begin() as tx:
        for row in rows:
            try:
                with tx.begin_nested():
                    changed = tx.exec_driver_sql(f'UPDATE "{table}" SET {assigned} WHERE {where}',
                                                 coerce_row(row, key.columns + key.row_key, bool_cols)).rowcount
                if changed != 1:
                    refused.append(f"{changed} rows have this primary key")
            except Exception as e:
                refused.append(reason_of(e))
    return refused


def truncate_target(tgt, tables, db_type):
    """Empty all target tables before loading.

    The baseline seeds reference data (permissions, roles, …), so
    a freshly prepared target is NOT empty and a plain INSERT collides on PK. The
    same seed rows also live in the SQLite source, so wiping and reloading from
    SQLite yields a faithful, complete copy.
    """
    if not tables:
        return
    if db_type == "postgres":
        ids = ", ".join(quote_ident(t, db_type) for t in tables)
        with tgt.begin() as tx:
            tx.exec_driver_sql(f"TRUNCATE {ids} RESTART IDENTITY CASCADE")
    else:  # mysql — TRUNCATE is non-transactional; disable FK on the session
        with tgt.begin() as tx:
            tx.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
            for t in tables:
                tx.exec_driver_sql(f"TRUNCATE TABLE {quote_ident(t, db_type)}")
            tx.exec_driver_sql("SET FOREIGN_KEY_CHECKS=1")


def reset_postgres_sequences(tgt, tables, schema):
    """Advance SERIAL/identity sequences past the max id we just inserted."""
    with tgt.begin() as tx:
        for t in tables:
            cols = tx.exec_driver_sql(
                "SELECT column_name, column_default FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s "
                "AND column_default LIKE 'nextval%%'",
                (schema or "public", t),
            ).mappings().all()
            for c in cols:
                col = c["column_name"]
                tx.exec_driver_sql(
                    f"SELECT setval(pg_get_serial_sequence(%s, %s), "
                    f'(SELECT COALESCE(MAX("{col}"), 1) FROM "{t}"), true)',
                    (f'{schema or "public"}.{t}', col),
                )


# --------------------------------------------------------------------------- #
# Target wiring
# --------------------------------------------------------------------------- #
def connected_target(args):
    """The target as its connection sees it. Nothing is written."""
    target, _catalog = read_catalog(
        Target(args.target, host=args.host, port=args.port, user=args.user,
               password=args.password, database=args.database), {})
    if target.kind == POSTGRES and args.schema and args.schema != target.schema:
        raise WrongTargetError(
            f"--schema {args.schema}, but the connection is in schema {target.schema}. "
            "Change the default search_path of the database account, or correct --schema.")
    return target


def prepare_target(target):
    """Bring the target to the version of the code, as a server start does.

    Returns the last judgement; its next step is START only when that worked.
    """
    with migration_lock(target):
        while True:
            judgement = examine(target).judgement
            step = judgement.next_step(True)
            if step is Step.HAND_OVER:
                hand_over(judgement)
            elif step is Step.APPLY:
                apply_revisions(judgement)
            else:
                return judgement


def stop(lines, exit_code):
    print("[!] " + "\n    ".join(lines), file=sys.stderr)
    sys.exit(exit_code)


def open_target(args):
    """Check and, unless ``--no-migrate``, prepare the target; ``(engine, schema)``."""
    try:
        target = connected_target(args)
        print(f"DB target: {target.describe()}")
        if not args.no_migrate:
            judgement = prepare_target(target)
            if judgement.next_step(True) is not Step.START:
                stop([judgement.state.value, *explain(judgement)], judgement.exit_code)
    except (BootstrapDBError, MigrationError, OSError) as error:
        stop([str(error)], getattr(error, "exit_code", EXIT_NEEDS_PERSON))
    return create_migration_engine(target), target.schema


# --------------------------------------------------------------------------- #
def main(arguments=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True, choices=["postgres", "mysql"])
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--database", required=True)
    ap.add_argument("--schema", default="public")
    ap.add_argument("--sqlite-path", default="flowgate.db")
    ap.add_argument("--no-migrate", action="store_true",
                    help="target already has the schema; do not prepare it")
    ap.add_argument("--keep-existing", action="store_true",
                    help="do NOT truncate target tables before load "
                         "(default: wipe seeded/old rows for a faithful copy)")
    ap.add_argument("--dry-run", action="store_true",
                    help="report tables and row counts, write nothing")
    args = ap.parse_args(arguments)

    # Windows consoles may default to a legacy codepage (cp932/cp949); force
    # UTF-8 so summary output never crashes on a non-ASCII character.
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    if not os.path.exists(args.sqlite_path):
        sys.exit(f"source not found: {args.sqlite_path} "
                 f"(run from server/ or pass --sqlite-path)")

    print(f"Source : sqlite  {os.path.abspath(args.sqlite_path)}")
    print(f"Target : {args.target}  {args.user}@{args.host}:{args.port}/{args.database}")
    print("-" * 60)

    src = create_migration_engine(Target(SQLITE, path=args.sqlite_path), read_only=True)
    keys = foreign_keys(src, list_source_tables(src))
    tables, postponed, stuck = load_order(keys)
    if args.target == "mysql":
        postponed = {}      # loaded without foreign key checks, so nothing has to wait
    elif stuck:
        stop([f"No order loads these tables, which refer to each other: {', '.join(stuck)}"], 1)
    counts = {t: fetch_all(src, f'SELECT COUNT(*) AS n FROM "{t}"')[0]["n"]
              for t in tables}
    total = sum(counts.values())
    print(f"Tables : {len(tables)}   Rows : {total}")

    if args.dry_run:
        for t in tables:
            print(f"  {t:<34} {counts[t]:>8}")
        print("-" * 60)
        print("[dry-run] nothing written")
        return

    tgt, schema = open_target(args)

    # Only operate on tables that exist on BOTH sides.
    tgt_set = target_tables(tgt, args.target, schema, args.database)
    absent = [t for t in tables if t not in tgt_set]
    failed = [(f"{t}: {counts[t]} row(s)", "the target has no such table") for t in absent if counts[t]]
    if absent:
        print("Tables in source but NOT on target (skipped):")
        for t in absent:
            flag = "  <-- HAS DATA" if counts[t] else ""
            print(f"  {t:<34} {counts[t]:>8}{flag}")
        tables = [t for t in tables if t in tgt_set]
        print("-" * 60)

    bool_cols = target_boolean_columns(tgt, args.target, schema, args.database)

    if not args.keep_existing:
        print("Truncating target tables (RESTART IDENTITY / FK-safe) ...")
        truncate_target(tgt, tables, args.target)

    loaded, skipped, waiting = {}, {}, []
    left_out = {t: set() for t in keys}
    for t in tables:
        if counts[t] == 0:
            loaded[t] = 0
            continue
        rows = fetch_all(src, f'SELECT * FROM "{t}"')
        later = postponed.get(t, [])
        emptied = dict.fromkeys(c for k in later for c in k.columns)
        n, rejected = load_table(tgt, t, [{**r, **emptied} for r in rows], args.target,
                                 bool_cols.get(t, set()))
        loaded[t] = n
        orphans = set()
        if rejected and args.target == "postgres":      # MariaDB never refuses a row for its parent
            positions = list(rejected)
            found = find_orphans(src, t, [k for k in keys[t] if k not in later],
                                 [rows[i] for i in positions], left_out)
            orphans = {positions[i] for i in found}
        notes = []
        if orphans:
            skipped[t] = (len(orphans), rejected[min(orphans)])
            notes.append(f"{len(orphans)} orphan row(s) skipped")
        refused = [reason for i, reason in rejected.items() if i not in orphans]
        if refused:
            failed.append((f"{t}: {len(refused)} row(s)", refused[0]))
            notes.append(f"{len(refused)} row(s) refused")
        if n + len(rejected) != counts[t]:
            failed.append((f"{t}: unexplained row count", f"source={counts[t]} loaded={n}"))
        print(f"  {t:<34} {n:>8}" + (f"   (! {', '.join(notes)})" if notes else ""))
        waiting.extend((t, k, [r for i, r in enumerate(rows) if i not in rejected]) for k in later)

    without_parent = {}
    for t, key, rows in waiting:
        with src.connect() as connection:
            rows = [r for r in rows if None not in [r[c] for c in key.columns]]
            found = [r for r in rows if has_parent(connection, key, r, left_out)]
        place = f"{t}.{', '.join(key.columns)}"
        if len(found) < len(rows):
            without_parent[place] = len(rows) - len(found)
        refused = fill_postponed(tgt, t, key, found, bool_cols.get(t, set()))
        if refused:
            failed.append((f"{place}: {len(refused)} value(s)", refused[0]))

    if args.target == "postgres":
        print("Resetting sequences ...")
        reset_postgres_sequences(tgt, tables, schema)

    print("-" * 60)
    if skipped:
        print("Orphan rows skipped (FK target missing in SQLite source - "
              "SQLite does not enforce FKs):")
        for t, (n, reason) in skipped.items():
            print(f"  {t}: {n} row(s)  e.g. {reason}")
        print("-" * 60)
    if without_parent:
        print("Values left empty (FK target missing in SQLite source):")
        for place, n in without_parent.items():
            print(f"  {place}: {n} value(s)")
        print("-" * 60)

    if failed:
        print("[FAIL] not everything in the source is on the target:")
        for what, reason in failed:
            print(f"  {what} - {reason}")
        sys.exit(1)

    total_skipped = sum(n for n, _ in skipped.values())
    print(f"[OK] migrated {sum(loaded.values())} rows across "
          f"{sum(1 for t in tables if loaded[t])} non-empty tables"
          + (f"; {total_skipped} orphan row(s) skipped" if total_skipped else ""))


if __name__ == "__main__":
    main()
