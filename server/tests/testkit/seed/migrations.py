"""Support for ``tests/migrations``: file rules, scratch databases on every engine and upgrade data.

The migration tests check the migrations themselves, so they need what the other test folders may
not have: their own database files and rows written with SQL. That code lives here, where the tree
rules allow it (``testkit`` is exempt), and the test files stay free of SQL writes and of direct
``sqlite3`` calls.

- :func:`migration_files`, :func:`index_clashes`, :func:`declared_tables`: static reading of
  ``sql/migrations/<engine>/*.sql``.
- :class:`Scratch` / :func:`open_scratch`: one empty scratch database of the engine under test
  (SQLite file, or a scratch database on the ``--db`` PostgreSQL / MySQL server) and plain DB-API
  access to read and seed it. ``install`` makes it a new installation; ``apply_old_files`` makes it a
  database of the previous method, up to any file.
- ``seed_*`` functions: representative rows the upgrade and backfill tests start from.

The previous release is pinned by :data:`PREVIOUS_RELEASE_LAST`: the migration files up to and
including that name are what an installation of the release before this one has applied.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from testkit import db as testdb
from tools import legacy_sql

MIGRATIONS_ROOT = testdb.MIGRATIONS_ROOT
DIALECTS = ("sqlite", "postgres", "mysql")

# Engine-specific repairs: shipped for one engine only, so they are left out of the parity checks.
DIALECT_ONLY = {
    "sqlite": {"114_repair_user_chat_source_access_token_fk.sql"},
    "postgres": {
        "046a_pg_document_types_sequence_realign.sql",
        "189_repair_pg_conversation_work_plan_doctypes.sql",
    },
    "mysql": set(),
}

# NNN, optionally one lowercase letter, then a slug: the loader applies files in plain name order.
FILE_NAME = re.compile(r"^\d{3}[a-z]?_[A-Za-z0-9_]+\.sql$")

# The last migration file of the previous release (an installation that has applied the files up to
# and including this one is the "previous release" schema the upgrade tests start from).
PREVIOUS_RELEASE_LAST = "216_os_users.sql"

CORE_TABLES = (
    "users", "roles", "permissions", "role_permissions", "projects", "project_settings", "groups",
    "sub_groups", "user_project_roles", "documents", "events", "tv_scenarios", "document_types",
    "document_type_templates", "id_counter", "token_blacklist", "refresh_tokens", "workflow_events",
    "numbering_jobs", "system_settings", "migrations",
)

_STAMP = "2026-01-01T00:00:00Z"


# ── static reading of the migration files ───────────────────────────────────────────────────────

def migration_files(dialect: str) -> list[Path]:
    """The engine's migration files in the order the loader applies them (plain name order)."""
    return sorted((MIGRATIONS_ROOT / dialect).glob("*.sql"), key=lambda path: path.name)


def migration_names(dialect: str) -> set[str]:
    return {path.name for path in migration_files(dialect)}


def shared_names(dialect: str) -> set[str]:
    """File names every engine ships: the engine's files without its own repairs."""
    return migration_names(dialect) - DIALECT_ONLY[dialect]


def without_comments(sql: str) -> str:
    """The executable text: ``/* */`` and ``--`` comments removed."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def without_strings(sql: str) -> str:
    """The statements with every single-quoted string literal emptied (text may mention CREATE TABLE)."""
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


_CREATE_INDEX = re.compile(
    r"CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"]?(\w+)[`\"]?\s+ON\s+[`\"]?(\w+)[`\"]?",
    re.IGNORECASE)
_DROP_INDEX = re.compile(r"DROP\s+INDEX\s+(?:IF\s+EXISTS\s+)?[`\"]?(\w+)", re.IGNORECASE)
_RENAMED_AWAY = re.compile(r"ALTER\s+TABLE\s+[`\"]?(\w+)[`\"]?\s+RENAME\s+TO", re.IGNORECASE)
_DROPPED_TABLE = re.compile(r"DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?[`\"]?(\w+)", re.IGNORECASE)
_TABLE_STATEMENT = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"]?(?P<create>\w+)[`\"]?"
    r"|DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?[`\"]?(?P<drop>\w+)[`\"]?"
    r"|ALTER\s+TABLE\s+[`\"]?(?P<alter>\w+)[`\"]?\s+RENAME\s+TO\s+[`\"]?(?P<alter_to>\w+)[`\"]?"
    r"|RENAME\s+TABLE\s+[`\"]?(?P<rename>\w+)[`\"]?\s+TO\s+[`\"]?(?P<rename_to>\w+)[`\"]?",
    re.IGNORECASE)


def index_clashes(dialect: str) -> list[str]:
    """Indexes a later file defines again while the earlier definition is still live.

    An index ends its life when it is dropped or when its table is dropped or renamed away (a table
    rebuild), so rebuilding a table and recreating its indexes in the same file is not a clash.
    """
    live: dict[str, tuple[str, str]] = {}   # index name -> (file, table)
    clashes = []
    for path in migration_files(dialect):
        body = without_comments(path.read_text(encoding="utf-8"))
        for name in _DROP_INDEX.findall(body):
            live.pop(name, None)
        gone = set(_RENAMED_AWAY.findall(body)) | set(_DROPPED_TABLE.findall(body))
        for name, (_file, table) in list(live.items()):
            if table in gone:
                del live[name]
        for name, table in _CREATE_INDEX.findall(body):
            if name in live:
                clashes.append(f"{name} ({live[name][0]} -> {path.name})")
            else:
                live[name] = (path.name, table)
    return clashes


def declared_tables(dialect: str) -> set[str]:
    """Tables the engine's files leave behind, read from the CREATE / DROP / RENAME statements."""
    live: set[str] = set()
    for path in migration_files(dialect):
        body = without_strings(without_comments(path.read_text(encoding="utf-8")))
        for match in _TABLE_STATEMENT.finditer(body):
            if match.group("create"):
                live.add(match.group("create").lower())
            elif match.group("drop"):
                live.discard(match.group("drop").lower())
            elif match.group("alter"):
                live.discard(match.group("alter").lower())
                live.add(match.group("alter_to").lower())
            else:
                live.discard(match.group("rename").lower())
                live.add(match.group("rename_to").lower())
    return live


def previous_release_directory(dialect: str, workdir: Path) -> Path:
    """A folder with the engine's migration files up to :data:`PREVIOUS_RELEASE_LAST`."""
    target = Path(workdir) / f"previous-release-{dialect}"
    target.mkdir()
    for path in migration_files(dialect):
        if path.name <= PREVIOUS_RELEASE_LAST:
            shutil.copyfile(path, target / path.name)
    return target


def directory_before(dialect: str, workdir: Path, first_file: str) -> Path:
    """A folder with the engine's migration files that sort before ``first_file`` (the state a backfill starts from)."""
    target = Path(workdir) / f"before-{dialect}-{Path(first_file).stem}"
    target.mkdir()
    for path in migration_files(dialect):
        if path.name < first_file:
            shutil.copyfile(path, target / path.name)
    return target


# ── scratch databases ───────────────────────────────────────────────────────────────────────────

class Scratch:
    """One scratch database: the two ways to make its structure plus plain DB-API access.

    ``query`` / ``execute`` use a DB-API connection of their own with ``?`` placeholders on every engine,
    autocommitting, so a statement the database refuses leaves nothing open.
    """

    def __init__(self, kind: str, *, path: "Path | None" = None, server=None, database: "str | None" = None):
        self.kind = kind
        self.path = path
        self.database = database
        self._server = server
        self._product_backend = None
        self._conn = None

    # connections -------------------------------------------------------------------------------
    def product_backend(self):
        """The default backend of a run for the product's queries, on this database."""
        if self._product_backend is None:
            self._product_backend = (testdb.open_sqlite_backend(self.path, "") if self.kind == "sqlite"
                                     else self._server.open_product_backend(self.database, ""))
        return self._product_backend

    @property
    def connection(self):
        if self._conn is None:
            if self.kind == "sqlite":
                conn = sqlite3.connect(str(self.path), timeout=15)
                conn.execute("PRAGMA foreign_keys = ON")
            else:
                target = self._server.target
                if self.kind == "postgres":
                    import psycopg2

                    conn = psycopg2.connect(host=target["host"], port=target["port"], user=target["user"],
                                            password=target["password"], dbname=self.database)
                    conn.autocommit = True
                else:
                    import pymysql

                    conn = pymysql.connect(host=target["host"], port=target["port"], user=target["user"],
                                           password=target["password"], database=self.database,
                                           charset="utf8mb4", autocommit=True)
            self._conn = conn
        return self._conn

    def _drop_connection(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def close(self) -> None:
        self._drop_connection()
        if self._product_backend is not None:
            testdb._close_backend(self._product_backend)
            self._product_backend = None

    @property
    def rejection(self) -> tuple:
        """The exceptions this engine's driver raises when the database refuses a statement."""
        if self.kind == "sqlite":
            return (sqlite3.DatabaseError,)
        if self.kind == "postgres":
            import psycopg2

            return (psycopg2.DatabaseError,)
        import pymysql

        return (pymysql.err.DatabaseError,)

    # plain SQL ---------------------------------------------------------------------------------
    def _native(self, sql: str) -> str:
        return sql if self.kind == "sqlite" else sql.replace("?", "%s")

    def execute(self, sql: str, params=()) -> int:
        """Run one statement and commit; returns the affected row count."""
        cursor = self.connection.cursor()
        try:
            cursor.execute(self._native(sql), tuple(params))
            count = cursor.rowcount
            if self.kind == "sqlite":
                self.connection.commit()
            return count
        except Exception:
            if self.kind == "sqlite":
                self.connection.rollback()
            raise
        finally:
            cursor.close()

    def query(self, sql: str, params=()) -> list[dict]:
        """Rows as dicts with lower-case keys."""
        cursor = self.connection.cursor()
        try:
            cursor.execute(self._native(sql), tuple(params))
            if cursor.description is None:
                return []
            names = [column[0].lower() for column in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]
        finally:
            cursor.close()

    # the structure -----------------------------------------------------------------------------
    def install(self) -> list[str]:
        """What a start does on this database: run the revisions it lacks; returns their names."""
        self._drop_connection()
        if self.kind == "sqlite":
            return testdb.install("sqlite", path=str(self.path))
        return self._server.install(self.database)

    def apply_old_files(self, directory: "Path | None" = None, *, repair: bool = True) -> list[tuple[str, str]]:
        """What a start of the previous method did: record the names of renamed files, apply what is pending.

        ``legacy_sql`` fills an empty database with the shipped files. A folder of other files, and a database that
        already has some, are handled here. Returns the ``(applied_as, shipped_as)`` pairs recorded.
        """
        if self.kind == "mysql":
            pytest.skip("the files of the previous method do not install on MariaDB")
        self._drop_connection()
        try:
            recorded = self._has_ledger()
            if not recorded and directory is None:
                if self.kind == "sqlite":
                    legacy_sql.apply_to_sqlite(self.path)
                else:
                    legacy_sql.apply_to_postgres(self.connection)
                return []
            if not recorded:
                types = ("TEXT", "DATETIME") if self.kind == "sqlite" else ("VARCHAR(255)", "TIMESTAMP")
                self.execute(legacy_sql._LEDGER.format(*types))
            files = sorted(Path(directory or MIGRATIONS_ROOT / self.kind).glob("*.sql"), key=lambda path: path.name)
            pairs = self._record_renamed_files({path.name for path in files}) if repair else []
            applied = self.applied_files()
            for path in files:
                if path.name not in applied:
                    self._apply_old_file(path)
            return pairs
        finally:
            self._drop_connection()   # a file can leave a setting changed or, when it fails, a transaction open

    def _has_ledger(self) -> bool:
        if self.kind == "sqlite":
            return bool(self.query("SELECT 1 AS found FROM sqlite_master WHERE type = 'table' AND name = 'migrations'"))
        return self.query("SELECT to_regclass('migrations') IS NOT NULL AS found")[0]["found"]

    def _record_renamed_files(self, shipped: set[str]) -> list[tuple[str, str]]:
        from db_migration.renames import find_renamed_migrations

        pairs = find_renamed_migrations(self.applied_files(), shipped)
        for _applied_as, name in pairs:
            self.execute("INSERT INTO migrations (filename) VALUES (?)", [name])
        return pairs

    def _apply_old_file(self, path: Path) -> None:
        """One file and its ledger row, sent the way ``legacy_sql`` sends them."""
        text = path.read_text(encoding="utf-8")
        if self.kind == "sqlite":
            with closing(sqlite3.connect(self.path)) as connection:
                connection.execute("PRAGMA synchronous = OFF")
                connection.executescript(text)
                connection.execute("INSERT INTO migrations (filename) VALUES (?)", (path.name,))
                connection.commit()
            return
        if without_comments(text).strip():   # the driver refuses a text without a statement
            with self.connection.cursor() as cursor:
                cursor.execute(text)   # no parameters: the text holds % and $ signs of its own
        self.execute("INSERT INTO migrations (filename) VALUES (?)", [path.name])

    # ledger ------------------------------------------------------------------------------------
    def applied_files(self) -> set[str]:
        return {row["filename"] for row in self.query("SELECT filename FROM migrations")}

    def rename_ledger_row(self, current: str, new_name: str) -> int:
        """Rewrite one ledger row, as a database that applied the file under another name looks."""
        return self.execute("UPDATE migrations SET filename = ? WHERE filename = ?", [new_name, current])

    def create_ledger(self, names) -> None:
        """A ``migrations`` table holding exactly ``names``."""
        self.execute("CREATE TABLE migrations (filename VARCHAR(255) NOT NULL PRIMARY KEY)")
        for name in names:
            self.execute("INSERT INTO migrations (filename) VALUES (?)", [name])

    def create_unrelated_table(self) -> None:
        self.execute("CREATE TABLE unrelated (x INTEGER)")

    # schema ------------------------------------------------------------------------------------
    def schema(self) -> dict:
        """``{"tables": {table: {columns}}, "indexes": {(table, index)}}`` with lower-case names.

        Indexes that only back a constraint (primary key, unique constraint, foreign key) are left
        out: engines create those under names of their own.
        """
        if self.kind == "sqlite":
            return self._sqlite_schema()
        if self.kind == "postgres":
            tables = self.query("SELECT table_name AS t FROM information_schema.tables "
                                "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'")
            columns = self.query("SELECT table_name AS t, column_name AS c FROM information_schema.columns "
                                 "WHERE table_schema = current_schema()")
            indexes = self.query(
                "SELECT t.relname AS t, i.relname AS i FROM pg_index x "
                "JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid "
                "JOIN pg_namespace n ON n.oid = t.relnamespace "
                "WHERE n.nspname = current_schema() "
                "AND NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid = x.indexrelid)")
        else:
            tables = self.query("SELECT table_name AS t FROM information_schema.tables "
                                "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE'")
            columns = self.query("SELECT table_name AS t, column_name AS c FROM information_schema.columns "
                                 "WHERE table_schema = DATABASE()")
            indexes = self.query("SELECT DISTINCT table_name AS t, index_name AS i FROM information_schema.statistics "
                                 "WHERE table_schema = DATABASE() AND index_name <> 'PRIMARY'")
        by_table = {row["t"].lower(): set() for row in tables}
        for row in columns:
            if row["t"].lower() in by_table:
                by_table[row["t"].lower()].add(row["c"].lower())
        return {"tables": by_table, "indexes": {(row["t"].lower(), row["i"].lower()) for row in indexes}}

    def _sqlite_schema(self) -> dict:
        tables = self.query("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
        by_table = {}
        for row in tables:
            quoted = '"' + row["name"].replace('"', '""') + '"'
            by_table[row["name"].lower()] = {col["name"].lower() for col in self.query(f"PRAGMA table_info({quoted})")}
        indexes = self.query("SELECT tbl_name, name FROM sqlite_master "
                             "WHERE type = 'index' AND name NOT LIKE 'sqlite_autoindex_%'")
        return {"tables": by_table, "indexes": {(row["tbl_name"].lower(), row["name"].lower()) for row in indexes}}

    def foreign_key_violations(self) -> list:
        """Rows that break a foreign key. The server engines enforce keys on write, so only SQLite can hold any."""
        if self.kind != "sqlite":
            return []
        return self.query("PRAGMA foreign_key_check")

    # rows the constraint tests write -----------------------------------------------------------
    def add_project(self, project_id: str) -> None:
        self.execute("INSERT INTO projects (project_id, project_name, is_active, created_at, updated_at) "
                     "VALUES (?, ?, 1, ?, ?)", [project_id, project_id, _STAMP, _STAMP])

    def add_document(self, project_id: str, doc_id: str, status: str) -> None:
        self.execute("INSERT INTO documents (doc_id, project_id, module, type_code, seq, title, status, "
                     "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     [doc_id, project_id, "none", "R", 1, "Constraint probe", status, _STAMP, _STAMP])

    def add_group(self, project_id: str, group_id: str, status: str) -> None:
        self.execute("INSERT INTO groups (group_id, project_id, module, title, status, created_at, updated_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     [group_id, project_id, "none", "Constraint probe", status, _STAMP, _STAMP])

    def add_project_settings(self, project_id: str) -> None:
        self.execute("INSERT INTO project_settings (project_id, updated_at) VALUES (?, ?)", [project_id, _STAMP])

    def add_team(self, team_id: str, workspace_id: str, name: str) -> None:
        self.execute("INSERT INTO teams (team_id, workspace_id, name, created_at, updated_at) "
                     "VALUES (?, ?, ?, ?, ?)", [team_id, workspace_id, name, _STAMP, _STAMP])

    def add_global_team(self, team_id: str, name: str) -> None:
        """A team of the shape migration 217 leaves: no workspace column, one name per install."""
        self.execute("INSERT INTO teams (team_id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
                     [team_id, name, _STAMP, _STAMP])

    def delete_project(self, project_id: str) -> int:
        """Delete one project row (its dependent rows follow through their foreign keys)."""
        return self.execute("DELETE FROM projects WHERE project_id = ?", [project_id])

    def add_user(self, user_id: str) -> None:
        self.execute(
            "INSERT INTO users (user_id, username, email, password, is_active, is_admin, first_login_required, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, 1, 0, 0, ?, ?)",
            [user_id, user_id, f"{user_id}@example.test", "x", _STAMP, _STAMP])

    # rows the data-backfill tests write (columns every engine has before the backfill file runs) ----------
    def add_backfill_document(self, project_id: str, doc_id: str, seq: int, type_code: str, *,
                              review_status=None, workflow_steps=None) -> None:
        self.execute(
            "INSERT INTO documents (doc_id, project_id, module, type_code, seq, title, status, doc_review_status, "
            "workflow_steps, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [doc_id, project_id, "none", type_code, seq, "Backfill probe", "draft", review_status, workflow_steps,
             _STAMP, _STAMP])

    def set_document_origin(self, doc_id: str, provider_name: str, run_id: str) -> None:
        self.execute("UPDATE documents SET origin_provider_name = ?, origin_ai_run_id = ? WHERE doc_id = ?",
                     [provider_name, run_id, doc_id])

    def add_ai_run(self, project_id: str, group_id: str, run_id: str, *, provider_name, reached_doc_ids,
                   finished_at: str) -> None:
        """A finished AI run as the schema before migration 086b stores it (``reached_doc_ids`` is a JSON array)."""
        self.execute(
            "INSERT INTO ai_invoke_runs (run_id, group_id, project_id, doc_ref, mode, reached_doc_ids, "
            "provider_name, started_at, finished_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [run_id, group_id, project_id, "doc-ref", "single", json.dumps(reached_doc_ids), provider_name,
             _STAMP, finished_at, _STAMP, _STAMP])

    def add_workflow_sequence(self, sequence_id: int, doc_id: str) -> None:
        self.execute("INSERT INTO workflow_sequences (id, doc_id, created_at, updated_at) VALUES (?, ?, ?, ?)",
                     [sequence_id, doc_id, _STAMP, _STAMP])

    def add_workflow_item(self, item_id: int, sequence_id: int, item_seq: int) -> None:
        self.execute(
            "INSERT INTO workflow_sequence_items (id, sequence_id, item_seq, type, label, doc_class, sort_order, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [item_id, sequence_id, item_seq, "T", "Task", "R", item_seq - 1, _STAMP, _STAMP])

    def add_item_result(self, result_id: int, item_id: int, registered_doc_id: str, registered_at: str) -> None:
        self.execute(
            "INSERT INTO workflow_item_results (id, item_id, registered_path, registered_doc_id, registered_at, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [result_id, item_id, f"docs/{registered_doc_id}.md", registered_doc_id, registered_at, _STAMP, _STAMP])

    # rows and probes of the engine-specific repair files --------------------------------------------
    def add_chat_source_access(self, user_id: str, mode: str) -> None:
        self.execute("INSERT INTO user_chat_source_access (user_id, source_access_mode, created_at, updated_at) "
                     "VALUES (?, ?, ?, ?)", [user_id, mode, _STAMP, _STAMP])

    def foreign_key_targets(self, table: str) -> set[str]:
        """The tables ``table`` references, as the SQLite schema text says (a rewritten reference shows here)."""
        return {row["target"].lower() for row in self.query(
            'SELECT "table" AS target FROM pragma_foreign_key_list(?)', [table])}

    def run_migration_file(self, name: str) -> None:
        """Run one shipped migration file's text again, by itself (the ledger is not touched)."""
        sql = (MIGRATIONS_ROOT / self.kind / name).read_text(encoding="utf-8")
        if self.kind == "sqlite":
            self.connection.executescript(sql)
            return
        cursor = self.connection.cursor()
        try:
            cursor.execute(sql)   # no parameters: the text holds % and $ signs of its own
        finally:
            cursor.close()

    def document_types_next_id(self) -> int:
        """PostgreSQL: the id the ``document_types`` sequence would hand out next (not consumed)."""
        name = self.query("SELECT pg_get_serial_sequence('document_types', 'id') AS name")[0]["name"]
        state = self.query(f"SELECT last_value, is_called FROM {name}")[0]
        return state["last_value"] + 1 if state["is_called"] else state["last_value"]

    def move_document_types_sequence(self, next_id: int) -> None:
        """PostgreSQL: make ``next_id`` the id the ``document_types`` sequence hands out next."""
        self.query("SELECT setval(pg_get_serial_sequence('document_types', 'id'), ?, false) AS value", [next_id])

    def delete_system_document_types(self, type_codes) -> None:
        marks = ", ".join("?" for _ in type_codes)
        self.execute(f"DELETE FROM document_types WHERE project_id IS NULL AND type_code IN ({marks})",
                     list(type_codes))

    def rename_system_document_type(self, type_code: str, locale: str, name: str) -> None:
        self.execute(
            "UPDATE document_type_names SET type_name = ? WHERE locale = ? AND document_type_id = "
            "(SELECT id FROM document_types WHERE project_id IS NULL AND type_code = ?)", [name, locale, type_code])


@contextmanager
def open_scratch(kind: str, workdir: Path, template: "Path | None" = None, keep: bool = False):
    """An empty scratch database of ``kind``; with ``template`` (SQLite) a copy of that file.

    A SQLite file is removed on exit unless ``keep`` (the caller then owns the file)."""
    if kind == "sqlite":
        path = Path(workdir) / f"scratch-{uuid.uuid4().hex[:8]}.db"
        if template is not None:
            shutil.copyfile(template, path)
        scratch = Scratch("sqlite", path=path)
        try:
            yield scratch
        finally:
            scratch.close()
            if not keep:   # every test has its own copy of a multi-megabyte file: free it at once
                for suffix in ("", "-wal", "-shm", "-journal"):
                    Path(f"{path}{suffix}").unlink(missing_ok=True)
        return
    dsn = os.environ.get(testdb.DB_DSN_ENV[kind])
    if not dsn:
        pytest.fail(f"{testdb.DB_KIND_ENV}={kind} needs {testdb.DB_DSN_ENV[kind]}", pytrace=False)
    server = testdb.ServerDatabase(kind, dsn)
    database = f"{server.prefix}_mig_{uuid.uuid4().hex[:8]}"
    server._create(database)
    scratch = Scratch(kind, server=server, database=database)
    try:
        yield scratch
    finally:
        scratch.close()
        server.cleanup()


# ── upgrade data: the previous release's workspaces and teams ─────────────────────────────────────

TEAM_NAMES_AFTER_UPGRADE = {
    "team_a1": "Core (WS A) #team_a1",   # "Core" in two workspaces -> "(workspace)"; then clashes with team_b2
    "team_a2": "Solo",                   # unique name: untouched
    "team_b1": "Core (WS B)",
    "team_b2": "Core (WS A) #team_b2",   # already named like a renamed team: both get the id suffix
}


def seed_workspace_teams(scratch: Scratch) -> None:
    """Teams as the previous release stores them: unique per workspace, not across the install.

    Migration 217 makes team names unique across the install and moves the workspace link into
    ``workspace_teams``. The rows hold every case of its renaming rule.
    """
    for user_id in ("u1", "u2"):
        scratch.add_user(user_id)
    for workspace_id, name in (("ws_a", "WS A"), ("ws_b", "WS B")):
        scratch.execute(
            "INSERT INTO workspaces (workspace_id, name, name_key, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            [workspace_id, name, name.lower(), _STAMP, _STAMP])
    for team_id, workspace_id, name in (("team_a1", "ws_a", "Core"), ("team_a2", "ws_a", "Solo"),
                                        ("team_b1", "ws_b", "Core"), ("team_b2", "ws_b", "Core (WS A)")):
        scratch.add_team(team_id, workspace_id, name)
    for team_id, user_id in (("team_a1", "u1"), ("team_a1", "u2"), ("team_b1", "u1")):
        scratch.execute("INSERT INTO team_members (team_id, user_id, created_at) VALUES (?, ?, ?)",
                        [team_id, user_id, _STAMP])
    scratch.add_project("proj_a")
    role_id = scratch.query("SELECT role_id FROM roles ORDER BY role_id")[0]["role_id"]
    scratch.execute("INSERT INTO team_project_roles (team_id, project_id, role_id, granted_at) VALUES (?, ?, ?, ?)",
                    ["team_a2", "proj_a", role_id, _STAMP])


# ── backfill data: rows a migration file's own UPDATE rewrites ───────────────────────────────────
#
# Each ``seed_*`` function runs on a database migrated up to (not including) the backfill's file and
# writes representative rows; the matching ``*_EXPECTED`` table is what the file must leave behind.

REVIEW_STATUS_BACKFILL_FILE = "034_t824_backfill_null_doc_review_status.sql"
DOCUMENT_ORIGIN_BACKFILL_FILE = "082_document_origin_backfill.sql"
RESULT_DOC_BACKFILL_FILE = "032_workflow_result_doc_id.sql"

# doc_id -> (type_code, review status before, workflow_steps before) and the status 034 leaves
REVIEW_STATUS_ROWS = {
    "rs-task-null": ("T", None, None),
    "rs-report-decided": ("R", None, '[{"type": "T"}]'),
    "rs-report-undecided-null": ("R", None, None),
    "rs-report-undecided-empty": ("R", None, "[]"),
    "rs-manual-null": ("M", None, None),
    "rs-task-approved": ("T", "approved", None),
    "rs-task-rejected": ("T", "rejected", None),
}
REVIEW_STATUS_EXPECTED = {
    "rs-task-null": "pending_review",
    "rs-report-decided": "pending_review",
    "rs-report-undecided-null": None,
    "rs-report-undecided-empty": None,
    "rs-manual-null": None,
    "rs-task-approved": "approved",
    "rs-task-rejected": "rejected",
}

# doc_id -> (provider_name, run_id) the document origin holds after 082; None = left empty
DOCUMENT_ORIGIN_EXPECTED = {
    "do-single": ("Provider A", "run_a"),
    "do-two-runs": ("Provider Early", "run_early"),
    "do-blank-only": None,
    "do-nameless-only": None,
    "do-skips-blank": ("Provider Named", "run_named_late"),
    "do-human": None,
    "do-kept": ("Kept Provider", "run_kept"),
    "do-prefix": None,
    "do-prefix-longer": ("Provider Prefix", "run_prefix"),
}

# item id -> the registered doc 032 copies into result_doc_id (None: no result registered)
RESULT_DOC_EXPECTED = {1: "wf-new", 2: "wf-single", 3: None}


def seed_review_status_rows(scratch: Scratch) -> None:
    scratch.add_project("p_review")
    for seq, (doc_id, (type_code, status, steps)) in enumerate(REVIEW_STATUS_ROWS.items(), start=1):
        scratch.add_backfill_document("p_review", doc_id, seq, type_code, review_status=status, workflow_steps=steps)


def seed_document_origin_rows(scratch: Scratch) -> None:
    scratch.add_project("p_origin")
    scratch.add_group("p_origin", "g_origin", "OPEN")
    for seq, doc_id in enumerate(DOCUMENT_ORIGIN_EXPECTED, start=1):
        scratch.add_backfill_document("p_origin", doc_id, seq, "T")
    scratch.set_document_origin("do-kept", "Kept Provider", "run_kept")

    def run(run_id, provider, doc_ids, finished_at):
        scratch.add_ai_run("p_origin", "g_origin", run_id, provider_name=provider, reached_doc_ids=doc_ids,
                           finished_at=finished_at)

    run("run_a", "Provider A", ["do-single", "do-kept"], "2026-01-10T00:00:00Z")
    run("run_late", "Provider Late", ["do-two-runs"], "2026-03-01T00:00:00Z")      # stored first, finished last
    run("run_early", "Provider Early", ["do-two-runs"], "2026-02-01T00:00:00Z")
    run("run_blank", "   ", ["do-blank-only", "do-skips-blank"], "2026-01-01T00:00:00Z")
    run("run_named_late", "Provider Named", ["do-skips-blank"], "2026-04-01T00:00:00Z")
    run("run_nameless", None, ["do-nameless-only"], "2026-01-02T00:00:00Z")
    run("run_prefix", "Provider Prefix", ["do-prefix-longer"], "2026-01-03T00:00:00Z")


def seed_result_doc_rows(scratch: Scratch) -> None:
    scratch.add_project("p_result")
    for seq, doc_id in enumerate(("wf-old", "wf-new", "wf-single"), start=1):
        scratch.add_backfill_document("p_result", doc_id, seq, "R")
    scratch.add_workflow_sequence(1, "wf-parent")
    for item_id in (1, 2, 3):
        scratch.add_workflow_item(item_id, 1, item_id)
    # item 1: two results; the one with the higher result id wins although it was registered earlier
    scratch.add_item_result(11, 1, "wf-old", "2026-03-01T00:00:00Z")
    scratch.add_item_result(12, 1, "wf-new", "2026-01-01T00:00:00Z")
    scratch.add_item_result(13, 2, "wf-single", "2026-02-01T00:00:00Z")


@contextmanager
def migrated_before(kind: str, workdir: Path, first_file: str):
    """A scratch database with exactly the files that sort before ``first_file`` applied."""
    with open_scratch(kind, workdir) as scratch:
        scratch.apply_old_files(directory_before(kind, workdir, first_file))
        yield scratch


@contextmanager
def upgraded_with_rows(kind: str, workdir: Path, first_file: str, seed):
    """A scratch database with the files before ``first_file``, seeded by ``seed(scratch)``, then with every file."""
    with open_scratch(kind, workdir) as scratch:
        scratch.apply_old_files(directory_before(kind, workdir, first_file))
        seed(scratch)
        scratch.apply_old_files()
        yield scratch


# ── backfill data: rows the live ``store`` fixture holds ─────────────────────────────────────────

def store_backend(store):
    """The live backend of the ``store`` fixture, the object the boot-time backfills receive."""
    return store._db


def set_rejection_history(store, doc_id: str, history) -> None:
    """Store ``history`` (a list, or a raw string for an unusable value) as the document's rejection history."""
    raw = history if history is None or isinstance(history, str) else json.dumps(history, ensure_ascii=False)
    store._execute("UPDATE documents SET rejection_history = ? WHERE doc_id = ?", [raw, doc_id])


def rejection_history(store, doc_id: str):
    row = store._fetch_one("SELECT rejection_history FROM documents WHERE doc_id = ?", [doc_id])
    return json.loads(row["rejection_history"])


def add_finished_run(flow: dict, document: dict, register_errors) -> str:
    """A finished AI run of ``flow`` whose ``register_errors`` hold ``register_errors``; returns its run id."""
    from flowgate.ai.invoke.repository import ai_invoke_runs

    run_id = f"aiv_20260101_{uuid.uuid4().hex[:6]}"
    ai_invoke_runs.upsert({
        "run_id": run_id, "group_id": flow["group_id"], "project_id": flow["project_id"],
        "doc_ref": document["doc_id"], "mode": "single", "register_errors": register_errors,
        "started_at": _STAMP, "finished_at": _STAMP, "created_at": _STAMP, "updated_at": _STAMP})
    return run_id


def stored_register_errors(store, run_id: str):
    row = store._fetch_one("SELECT register_errors FROM ai_invoke_runs WHERE run_id = ?", [run_id])
    return json.loads(row["register_errors"])


# ── legacy database for the one-time migration script ─────────────────────────────────────────

@contextmanager
def sqlite_connection(path: Path):
    """A plain connection to a SQLite file (for functions that take one); closed on exit."""
    conn = sqlite3.connect(str(path))
    try:
        yield conn
    finally:
        conn.close()


def sqlite_rows(path: Path, sql: str, params=()) -> list[dict]:
    """Rows of a SQLite file as dicts."""
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute(sql, tuple(params)).fetchall()]
    finally:
        conn.close()


def carry_over_legacy_rows(legacy: Path, target: Path) -> None:
    """Runs ``migrate_legacy_data`` from a legacy file into a target file, as ``run`` hands it two connections."""
    from flowgate.infra.db.migrations import migrate

    with sqlite_connection(legacy) as old, sqlite_connection(target) as new:
        new.execute("PRAGMA foreign_keys = ON")
        migrate.migrate_legacy_data(old, new)
        new.commit()


def legacy_database(path: Path, *, documents=(), groups=(), events=()) -> Path:
    """A database file in the shape the one-time migration reads: three loose tables, no constraints."""
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            "CREATE TABLE documents (doc_id TEXT, project TEXT, module TEXT, type TEXT, seq_num INTEGER, "
            "title TEXT, status TEXT, created_at TEXT, updated_at TEXT);"
            "CREATE TABLE groups (group_id TEXT, project TEXT, module TEXT, title TEXT, priority TEXT, "
            "status TEXT, created_at TEXT, updated_at TEXT, closed_at TEXT);"
            "CREATE TABLE events (doc_id TEXT, event_type TEXT, note TEXT, created_at TEXT);")
        conn.executemany(
            "INSERT INTO documents (doc_id, project, module, type, seq_num, title, status, created_at, updated_at) "
            "VALUES (:doc_id, :project, :module, :type, :seq_num, :title, :status, :created_at, :updated_at)",
            [{"module": None, "type": None, "seq_num": None, "title": None, "status": None, "created_at": None,
              "updated_at": None, **row} for row in documents])
        conn.executemany(
            "INSERT INTO groups (group_id, project, module, title, priority, status, created_at, updated_at, closed_at) "
            "VALUES (:group_id, :project, :module, :title, :priority, :status, :created_at, :updated_at, :closed_at)",
            [{"module": None, "title": None, "priority": None, "status": None, "created_at": None,
              "updated_at": None, "closed_at": None, **row} for row in groups])
        conn.executemany(
            "INSERT INTO events (doc_id, event_type, note, created_at) "
            "VALUES (:doc_id, :event_type, :note, :created_at)",
            [{"event_type": None, "note": None, "created_at": None, **row} for row in events])
        conn.commit()
    finally:
        conn.close()
    return Path(path)
