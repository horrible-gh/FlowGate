#!/usr/bin/env python3
"""Engine-neutral database access for installation and readiness checks.

Use the pinned DB-API drivers directly: importing config runs migrations, while
bootstrap and readiness checks must inspect partially migrated databases without
changing their schema. Shared helpers normalize placeholders, upserts and rows
across SQLite, MySQL and PostgreSQL.
"""

from __future__ import annotations

import os
import re
from typing import Any, Iterable
from urllib.parse import quote

from db_migration import target as db_target
from db_migration.target import MYSQL, POSTGRES, SQLITE, BootstrapDBError, Target

# create_dev_user.py starts without stg.py or config.py, which apply the saved start settings.
# Applying them on import, not in connect(), keeps the values the install wizard sets later.
db_target.apply_start_settings(os.path.dirname(os.path.abspath(__file__)))


def resolve_db_type(raw: str | None = None) -> str:
    """Normalize `raw`, or the DB_TYPE of the environment, to one of sqlite / mysql / postgres."""
    return db_target.resolve_kind(raw if raw is not None else db_target.database_values(os.environ).get("DB_TYPE", ""))


def sqlite_db_path(base_dir: str) -> str:
    """The SQLite file the environment names."""
    return db_target.resolve(os.environ, base_dir, db_type=SQLITE).path


def connect(db_type: str, base_dir: str, readonly: bool = False):
    """Open a DB-API connection for `db_type` with the DB_* values of the environment."""
    target = db_target.resolve(os.environ, base_dir, db_type=db_type)
    if target.kind != SQLITE and not target.database:
        raise BootstrapDBError("DB_DATABASE is required for mysql/postgres.")
    return open_target(target, readonly)[0]


def open_target(target: Target, readonly: bool = False) -> tuple[Any, Target]:
    """Open a DB-API connection; returns it with the target as the connection sees it.

    `readonly` is honoured for SQLite only, where it matters: opening a missing
    file read-write CREATES it, which would make check_db_ready.py manufacture
    the very empty-DB state it exists to detect. The networked engines cannot
    be brought into existence by connecting, so the flag is a no-op there.
    """
    if target.kind == SQLITE:
        import sqlite3

        path = target.path
        if not os.path.exists(path):
            raise BootstrapDBError(f"DB file not found: {path}")
        if readonly:
            # Every reserved character is encoded, "/" too: "file://" would start a host name.
            conn = sqlite3.connect(f"file:{quote(os.fsencode(path), safe='')}?mode=ro", uri=True, timeout=5)
        else:
            conn = sqlite3.connect(path)
            conn.execute("PRAGMA foreign_keys = ON")
        return conn, target

    if target.kind == MYSQL:
        try:
            import pymysql
        except ImportError as exc:  # pragma: no cover - driver is pinned
            raise BootstrapDBError(f"PyMySQL is not installed: {exc}") from exc
        try:
            return pymysql.connect(
                host=target.host,
                port=target.port,
                user=target.user,
                password=target.password,
                database=target.database,
                charset="utf8mb4",
                autocommit=False,
            ), target
        except Exception as exc:
            raise BootstrapDBError(f"MySQL connection failed: {exc}") from exc

    try:
        import psycopg2
    except ImportError as exc:  # pragma: no cover - driver is pinned
        raise BootstrapDBError(f"psycopg2 is not installed: {exc}") from exc
    try:
        conn = psycopg2.connect(
            host=target.host,
            port=target.port,
            user=target.user,
            password=target.password,
            dbname=target.database,
        )
    except Exception as exc:
        raise BootstrapDBError(f"PostgreSQL connection failed: {exc}") from exc
    try:
        return conn, db_target.check_schema(conn, target)
    except BootstrapDBError:
        conn.close()
        raise
    except Exception as exc:
        conn.close()
        raise BootstrapDBError(f"PostgreSQL schema check failed: {exc}") from exc


def q(sql: str, db_type: str) -> str:
    """Translate SQLite-style '?' placeholders to the engine's native form.

    Mirrors what SQLoader does for the shared query files (config.py declares
    "placeholder": "?" for exactly this reason), so the SQL in the bootstrap
    scripts stays written one way. Only bare '?' outside string literals is
    rewritten — the bootstrap SQL contains no literal question marks, and the
    guard keeps that assumption from silently breaking if one is added.
    """
    if db_type == SQLITE:
        return sql
    return re.sub(r"\?(?=(?:[^']*'[^']*')*[^']*$)", "%s", sql)


def rows(cursor) -> list[dict]:
    """Fetch all rows as plain dicts, regardless of driver row type."""
    if cursor.description is None:
        return []
    columns = [d[0] for d in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def one(cursor) -> dict | None:
    result = rows(cursor)
    return result[0] if result else None


def execute(conn, db_type: str, sql: str, params: Iterable[Any] = ()):
    """Run a statement with placeholder translation and return the cursor."""
    cursor = conn.cursor()
    cursor.execute(q(sql, db_type), tuple(params))
    return cursor


def upsert_user_project_role(conn, db_type: str, params: tuple) -> None:
    """Grant a project role, replacing any existing grant for the same user.

    `INSERT OR REPLACE` is SQLite-only; the other engines need their own upsert
    spelling against the (user_id, project_id) primary key.
    """
    if db_type == SQLITE:
        sql = (
            "INSERT OR REPLACE INTO user_project_roles "
            "(user_id, project_id, role_id, granted_at) VALUES (?, ?, ?, ?)"
        )
    elif db_type == MYSQL:
        sql = (
            "INSERT INTO user_project_roles "
            "(user_id, project_id, role_id, granted_at) VALUES (?, ?, ?, ?) "
            "ON DUPLICATE KEY UPDATE role_id = VALUES(role_id), "
            "granted_at = VALUES(granted_at)"
        )
    else:
        sql = (
            "INSERT INTO user_project_roles "
            "(user_id, project_id, role_id, granted_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (user_id, project_id) DO UPDATE SET "
            "role_id = EXCLUDED.role_id, granted_at = EXCLUDED.granted_at"
        )
    execute(conn, db_type, sql, params)


def role_aggregate(db_type: str) -> str:
    """Comma-joined role list expression for the --list query."""
    if db_type == POSTGRES:
        return "STRING_AGG(upr.role_id, ',')"
    return "GROUP_CONCAT(upr.role_id)"


def describe_target(db_type: str, base_dir: str) -> str:
    """Human-readable connection target, for progress output."""
    try:
        return db_target.resolve(os.environ, base_dir, db_type=db_type).describe()
    except BootstrapDBError as exc:
        return f"{db_type} ({exc})"


def migrations_dirname(db_type: str) -> str:
    """Migration subdirectory sqloader applies for this engine (config.py)."""
    return {SQLITE: "sqlite", MYSQL: "mysql", POSTGRES: "postgres"}[db_type]
