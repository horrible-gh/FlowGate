#!/usr/bin/env python
"""Compare the speed of the server before and after a change of its database code.

Three commands that run on their own::

    python server/tools/db_perf_baseline.py data    --sqlite perf.db
    python server/tools/db_perf_baseline.py measure --sqlite perf.db --out before.json
    python server/tools/db_perf_baseline.py compare before.json after.json

``data`` fills a database with rows that depend only on ``--seed`` and the row counts. ``measure`` starts the server of
this checkout on that database and times requests and starts. Both save their progress: a run stopped by
``--max-seconds`` goes on when the same command is given again. ``measure`` works in rounds, each on a server of its
own, and stops only between them, so its requests are the same however often it stops. After a round that broke off it
needs a fresh copy of the database. ``compare`` exits with 0 when the second result passes, 1 when it does not and 2
when the two cannot be compared.

The database is named only by ``--sqlite PATH`` or ``--postgres postgresql://user:password@host:port/database``. One
that is neither empty nor made by this tool is refused. The schema comes from starting the server of this checkout.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import http.client
import io
import json
import math
import os
import platform
import random
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

SERVER = Path(__file__).resolve().parents[1]
DEFAULT_ROWS = {"documents": 100_000, "revisions": 200_000, "turns": 500_000, "ai_runs": 100_000, "events": 500_000}
DEFAULT_SEED = 1
FORMAT = 2
# A table as the mark would make the database one that a schema check refuses.
SQLITE_MARK = 0x46475046
POSTGRES_MARK = "flowgate db_perf_baseline"
PLAN_KEY = "db_perf_baseline"
BATCH = 5_000
USERS = 50
DOCUMENTS_PER_GROUP = 20
TURNS_PER_CONVERSATION = 500
TYPES = ("N", "T", "D", "TR", "NR")
PASSWORD = "Perf-baseline-1"
WARM_UP = 5
ROUND_CALLS = 5
SLOWER_LIMIT = 1.10
START_TIMEOUT = 600
CONTEXT = "/flowgate"
STATE_PATH = "/__perf__/state"
HOLD_PATH = "/__perf__/hold"
QUERIES_HEADER = "x-perf-queries"
STARTUP_THREADS = ("startup-", "voice-startup")


class Stop(Exception):
    """Ends the command with a message and exit code 2."""


# ── databases ────────────────────────────────────────────────────────────────

class SqliteTarget:
    kind = "sqlite"
    secrets: tuple = ()

    def __init__(self, path: str):
        self.path = Path(path).resolve()

    @contextmanager
    def _reading(self):
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True)) as connection:
            yield connection

    @contextmanager
    def loading(self):
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("PRAGMA synchronous = OFF")
            connection.execute("PRAGMA cache_size = -200000")
            yield connection

    def claimed(self) -> bool:
        if not self.path.exists():
            return False
        with self._reading() as connection:
            return connection.execute("PRAGMA application_id").fetchone()[0] == SQLITE_MARK

    def empty(self) -> bool:
        if not self.path.exists():
            return True
        with self._reading() as connection:
            return (connection.execute("PRAGMA application_id").fetchone()[0] == 0
                    and connection.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0)

    def claim(self) -> None:
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute(f"PRAGMA application_id = {SQLITE_MARK}")
            connection.commit()

    def plan(self) -> "dict | None":
        if not self.path.exists():
            return None
        with self._reading() as connection:
            if not connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'system_settings'").fetchone():
                return None
            return read_plan(connection.execute(PLAN_QUERY, (PLAN_KEY,)).fetchone())

    def run(self, connection, sql: str, values: tuple = ()) -> None:
        connection.execute(sql, values)

    def insert(self, connection, table: str, columns: tuple, rows: list) -> None:
        connection.executemany(
            f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", rows)

    def finish(self) -> None:
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()

    def counts(self, tables: list) -> dict:
        with self._reading() as connection:
            return {table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in tables}

    def version(self) -> str:
        return sqlite3.sqlite_version

    def size(self) -> int:
        files = (self.path, self.path.with_name(self.path.name + "-wal"))
        return sum(file.stat().st_size for file in files if file.exists())

    def server_settings(self) -> dict:
        return {"DB_TYPE": "sqlite3", "DB_PATH": str(self.path)}


class PostgresTarget:
    kind = "postgres"

    def __init__(self, url: str):
        try:
            parts = urlsplit(url)
            port = parts.port or 5432
        except ValueError:
            raise Stop("--postgres must look like postgresql://user:password@host:port/database") from None
        self.host, self.port = parts.hostname or "", port
        self.user, self.password = unquote(parts.username or ""), unquote(parts.password or "")
        self.database = unquote(parts.path.lstrip("/"))
        if (parts.scheme not in ("postgres", "postgresql") or not self.host or not self.database
                or parts.query or parts.fragment):
            raise Stop("--postgres must look like postgresql://user:password@host:port/database")
        self.secrets = tuple(filter(None, (url, self.password, self.host, self.user, self.database)))

    @contextmanager
    def loading(self):
        import psycopg2

        with closing(psycopg2.connect(host=self.host, port=self.port, user=self.user, password=self.password,
                                      dbname=self.database)) as connection:
            yield connection

    def _value(self, sql: str, values: tuple = ()):
        with self.loading() as connection:
            connection.set_session(readonly=True)
            with connection.cursor() as cursor:
                cursor.execute(sql, values)
                return cursor.fetchone()[0]

    def _comment(self) -> "str | None":
        return self._value("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                           "WHERE datname = current_database()")

    def claimed(self) -> bool:
        return self._comment() == POSTGRES_MARK

    def empty(self) -> bool:
        relations = self._value("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                "WHERE left(n.nspname, 3) <> 'pg_' AND n.nspname <> 'information_schema'")
        return relations == 0 and self._comment() is None

    def claim(self) -> None:
        from psycopg2 import sql

        with self.loading() as connection:
            with connection.cursor() as cursor:
                cursor.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                    sql.Identifier(self.database), sql.Literal(POSTGRES_MARK)))
            connection.commit()

    def plan(self) -> "dict | None":
        if self._value("SELECT to_regclass('system_settings') IS NULL"):
            return None
        with self.loading() as connection, connection.cursor() as cursor:
            cursor.execute(PLAN_QUERY.replace("?", "%s"), (PLAN_KEY,))
            return read_plan(cursor.fetchone())

    def run(self, connection, sql: str, values: tuple = ()) -> None:
        with connection.cursor() as cursor:
            cursor.execute(sql.replace("?", "%s"), values)

    def insert(self, connection, table: str, columns: tuple, rows: list) -> None:
        text = io.StringIO()
        csv.writer(text).writerows(rows)
        text.seek(0)
        with connection.cursor() as cursor:
            cursor.copy_expert(f"COPY {table} ({', '.join(columns)}) FROM STDIN WITH (FORMAT csv)", text)

    def finish(self) -> None:
        with self.loading() as connection:
            connection.autocommit = True
            self.run(connection, "VACUUM ANALYZE")

    def counts(self, tables: list) -> dict:
        return {table: self._value(f"SELECT count(*) FROM {table}") for table in tables}

    def version(self) -> str:
        return self._value("SHOW server_version")

    def size(self) -> int:
        return self._value("SELECT pg_database_size(current_database())")

    def server_settings(self) -> dict:
        return {"DB_TYPE": "postgres", "DB_HOST": self.host, "DB_PORT": str(self.port), "DB_USER": self.user,
                "DB_PASSWORD": self.password, "DB_DATABASE": self.database,
                "DB_SCHEMA": self._value("SELECT current_schema()") or ""}


PLAN_QUERY = "SELECT setting_value FROM system_settings WHERE setting_key = ?"


def read_plan(row) -> "dict | None":
    return json.loads(row[0]) if row else None


def write_plan(target, connection, plan: dict) -> None:
    target.run(connection, "DELETE FROM system_settings WHERE setting_key = ?", (PLAN_KEY,))
    target.run(connection, "INSERT INTO system_settings (setting_key, setting_value, value_type, updated_at) "
                           "VALUES (?, ?, 'json', ?)", (PLAN_KEY, json.dumps(plan, sort_keys=True), stamp(0)))


def open_target(options) -> "SqliteTarget | PostgresTarget":
    return SqliteTarget(options.sqlite) if options.sqlite else PostgresTarget(options.postgres)


def owned_plan(target) -> "tuple[bool, dict | None]":
    """``(already claimed, plan)``; stops on a database that holds anything of someone else."""
    plan = target.plan()
    if plan is not None or target.claimed():
        return True, plan
    if not target.empty():
        raise Stop("The database is not empty and was not made by this tool. Nothing was written.")
    return False, None


# ── rows ─────────────────────────────────────────────────────────────────────

START = datetime(2025, 1, 1, tzinfo=timezone(timedelta(hours=9)))
SPAN = 365 * 24 * 3600


def stamp(seconds: int) -> str:
    return (START + timedelta(seconds=seconds)).isoformat()


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def user_id(number: int) -> str:
    return f"perf-user-{number:02d}"


class Rows:
    """Every generated row, each a function of the seed, its table and its position alone."""

    def __init__(self, seed: int, rows: dict):
        self.seed, self.rows = seed, rows
        self.documents = rows["documents"]
        self.groups = math.ceil(self.documents / DOCUMENTS_PER_GROUP)
        self.projects = min(20, self.groups)
        self.conversations = max(1, min(rows["turns"] // TURNS_PER_CONVERSATION, self.documents // DOCUMENTS_PER_GROUP))
        self.stride = self.documents // self.conversations
        words = random.Random(f"{seed}:words")
        self.text = " ".join("".join(words.choices("abcdefghijklmnopqrstuvwxyz", k=words.randint(2, 10)))
                             for _ in range(12_000))
        self.tables = {
            "users": (USERS, ("user_id", "username", "email", "password", "is_active", "is_admin",
                              "first_login_required", "created_at", "updated_at"), self.user),
            "projects": (self.projects, ("project_id", "project_name", "is_active", "created_at", "updated_at"),
                         self.project),
            "user_project_roles": (USERS, ("user_id", "project_id", "role_id", "granted_at"), self.role),
            "groups": (self.groups, ("group_id", "project_id", "module", "title", "status", "created_at",
                                     "updated_at"), self.group),
            "documents": (self.documents, ("doc_id", "project_id", "module", "group_id", "type_code", "seq", "title",
                                           "file_path", "filename", "status", "owner_id", "revision_no",
                                           "created_at", "updated_at"), self.document),
            "document_revisions": (rows["revisions"], ("doc_id", "revision_no", "backup_path", "edit_reason",
                                                       "created_by", "created_at"), self.revision),
            "conversation_docs": (self.conversations, ("doc_id", "migration_state", "turns_migrated", "migrated_at",
                                                       "created_at", "updated_at"), self.conversation),
            "conversation_participants": (2 * self.conversations, (
                "doc_id", "participant_key", "kind", "display_name", "first_seen_seq", "last_read_seq",
                "last_viewed_seq", "last_written_seq", "last_seen_at"), self.participant),
            "conversation_turns": (rows["turns"], (
                "doc_id", "seq", "speaker", "participant_key", "display_name", "locale", "body", "body_hash",
                "based_on_seq", "idempotency_key", "idempotency_hash", "created_at"), self.turn),
            "ai_invoke_runs": (rows["ai_runs"], (
                "run_id", "group_id", "project_id", "doc_ref", "mode", "status", "outcome", "docs_reached",
                "last_message", "last_message_excerpt", "provider_name", "issued_to", "started_at", "finished_at",
                "duration_ms", "created_at", "updated_at"), self.ai_run),
            "events": (rows["events"], ("doc_id", "event_type", "actor_user_id", "note", "created_at"), self.event),
        }

    def dice(self, table: str, i: int) -> random.Random:
        return random.Random(f"{self.seed}:{table}:{i}")

    def words(self, dice: random.Random, low: int, high: int) -> str:
        length = dice.randint(low, high)
        begin = dice.randrange(len(self.text) - length)
        return self.text[begin:begin + length].strip()

    def project_id(self, i: int) -> str:
        return f"perf{i + 1:02d}"

    def group_id(self, i: int) -> str:
        return f"{self.project_id(i % self.projects)}.v001.{i // self.projects + 1:04d}"

    def is_conversation(self, i: int) -> bool:
        return i % self.stride == self.stride - 1 and i // self.stride < self.conversations

    def conversation_document(self, conversation: int) -> int:
        return (conversation + 1) * self.stride - 1

    def type_code(self, i: int) -> str:
        return "CH" if self.is_conversation(i) else TYPES[i % len(TYPES)]

    def doc_id(self, i: int) -> str:
        return f"{self.group_id(i // DOCUMENTS_PER_GROUP)}.{i % DOCUMENTS_PER_GROUP + 1:04d}-{self.type_code(i)}"

    def file_path(self, i: int) -> str:
        group = i // DOCUMENTS_PER_GROUP
        name = self.doc_id(i).rpartition(".")[2]
        return f"documents/{self.project_id(group % self.projects)}/main/none/{self.group_id(group)}/{name}_perf.md"

    def user(self, i: int) -> tuple:
        import bcrypt

        password = bcrypt.hashpw(PASSWORD.encode(), b"$2b$04$" + b"." * 22).decode()
        return (user_id(i), f"perf{i:02d}", f"perf{i:02d}@example.invalid", password, 1, int(i == 0), 0, stamp(i),
                stamp(i))

    def project(self, i: int) -> tuple:
        return self.project_id(i), f"Performance {i + 1:02d}", 1, stamp(i), stamp(i)

    def role(self, i: int) -> tuple:
        return user_id(i), self.project_id(i % self.projects), "role_viewer" if i else "role_admin", stamp(i)

    def group(self, i: int) -> tuple:
        at = stamp(i * SPAN // self.groups)
        return (self.group_id(i), self.project_id(i % self.projects), "v001",
                self.words(self.dice("groups", i), 20, 80), "in_progress", at, at)

    def document(self, i: int) -> tuple:
        dice = self.dice("documents", i)
        group = i // DOCUMENTS_PER_GROUP
        path = self.file_path(i)
        kind = self.type_code(i)
        created = dice.randrange(SPAN)
        revisions = self.rows["revisions"] // self.documents + (i < self.rows["revisions"] % self.documents)
        return (self.doc_id(i), self.project_id(group % self.projects), "v001", self.group_id(group), kind,
                i % DOCUMENTS_PER_GROUP + 1, self.words(dice, 20, 90), path, path.rpartition("/")[2],
                "draft" if kind == "N" else "open", user_id(dice.randrange(USERS)), revisions, stamp(created),
                stamp(created + dice.randrange(SPAN)))

    def revision(self, i: int) -> tuple:
        dice = self.dice("document_revisions", i)
        document, number = i % self.documents, i // self.documents
        folder = self.file_path(document).rpartition("/")[0]
        return (self.doc_id(document), number, f"{folder}/revisions/{self.doc_id(document)}.r{number}.md",
                dice.choice(("rejected", "qna_followup", "user_comment", "worker_self")),
                user_id(dice.randrange(USERS)), stamp(dice.randrange(SPAN)))

    def turns_of(self, conversation: int) -> int:
        return (self.rows["turns"] - conversation - 1) // self.conversations + 1

    def conversation(self, i: int) -> tuple:
        at = stamp(i)
        return self.doc_id(self.conversation_document(i)), "migrated", 0, at, at, at

    def speaker(self, conversation: int, seq: int) -> tuple:
        if seq % 2:
            number = conversation % USERS
            return "user", f"user:{user_id(number)}", f"perf{number:02d}"
        return "ai", f"provider:perf-{conversation % 4}", f"Provider {conversation % 4}"

    def participant(self, i: int) -> tuple:
        conversation, side = divmod(i, 2)
        kind, key, name = self.speaker(conversation, side + 1)
        last = self.turns_of(conversation)
        written = max(0, last - (last - side - 1) % 2)
        return (self.doc_id(self.conversation_document(conversation)), key, kind, name, min(last, side + 1), last, last,
                written, stamp(SPAN))

    def turn(self, i: int) -> tuple:
        dice = self.dice("conversation_turns", i)
        conversation, seq = i % self.conversations, i // self.conversations + 1
        kind, key, name = self.speaker(conversation, seq)
        body = self.words(dice, 100, 1200)
        return (self.doc_id(self.conversation_document(conversation)), seq, kind, key, name, "en", body, sha256(body),
                seq - 1, f"perf-{i}", sha256(f"perf-{i}"), stamp(i * SPAN // self.rows["turns"]))

    def ai_run(self, i: int) -> tuple:
        dice = self.dice("ai_invoke_runs", i)
        document = dice.randrange(self.documents)
        group = document // DOCUMENTS_PER_GROUP
        began, seconds = i * SPAN // self.rows["ai_runs"], dice.randint(5, 3600)
        message = self.words(dice, 200, 800)
        return (f"perf-run-{i:07d}", self.group_id(group), self.project_id(group % self.projects),
                self.doc_id(document), dice.choice(("single", "continuous")), "finished",
                dice.choice(("complete", "partial", "none")), dice.randrange(4), message, message[:160],
                f"Provider {dice.randrange(4)}", user_id(dice.randrange(USERS)), stamp(began), stamp(began + seconds),
                seconds * 1000, stamp(began), stamp(began + seconds))

    def event(self, i: int) -> tuple:
        dice = self.dice("events", i)
        first = i < self.documents
        document = i if first else dice.randrange(self.documents)
        return (self.doc_id(document), "created" if first else dice.choice(("opened", "status_changed", "commented")),
                user_id(dice.randrange(USERS)), self.words(dice, 20, 120), stamp(i * SPAN // self.rows["events"]))


# ── data ─────────────────────────────────────────────────────────────────────

STEPS = ("schema", "users", "projects", "user_project_roles", "groups", "documents", "document_revisions",
         "conversation_docs", "conversation_participants", "conversation_turns", "ai_invoke_runs", "events", "finish")


def wanted_plan(options, saved: "dict | None") -> dict:
    given = {name: getattr(options, name) for name in DEFAULT_ROWS}
    if saved is None:
        rows = {name: DEFAULT_ROWS[name] if value is None else value for name, value in given.items()}
        if rows["documents"] < DOCUMENTS_PER_GROUP or min(rows.values()) < 1:
            raise Stop(f"--documents must be at least {DOCUMENTS_PER_GROUP}, the other row counts at least 1.")
        return {"format": FORMAT, "seed": DEFAULT_SEED if options.seed is None else options.seed, "rows": rows,
                "done": {}}
    if saved["format"] != FORMAT:
        raise Stop("The data was made by another version of this tool.")
    changed = [name for name, value in {"seed": options.seed, **given}.items()
               if value is not None and value != {"seed": saved["seed"], **saved["rows"]}[name]]
    if changed:
        raise Stop(f"The database already holds data made with another value of: {', '.join(changed)}.")
    return saved


def step_complete(plan: dict, rows: Rows, step: str) -> bool:
    total = rows.tables[step][0] if step in rows.tables else 1
    return plan["done"].get(step, 0) >= total


def load_table(target, plan: dict, rows: Rows, table: str, deadline: float) -> None:
    total, columns, make = rows.tables[table]
    done = first = plan["done"].get(table, 0)
    began = time.perf_counter()
    with target.loading() as connection:
        while done < total:
            batch = [make(i) for i in range(done, min(done + BATCH, total))]
            target.insert(connection, table, columns, batch)
            done += len(batch)
            plan["done"][table] = done
            write_plan(target, connection, plan)
            connection.commit()
            if time.monotonic() >= deadline:
                break
    print(f"{table}: {done}/{total} rows, {done - first} now in {time.perf_counter() - began:.2f} s", flush=True)


def make_schema(target, plan: dict) -> None:
    began = time.perf_counter()
    with Server(target) as server:
        server.wait_idle()
    plan["done"]["schema"] = 1
    with target.loading() as connection:
        write_plan(target, connection, plan)
        connection.commit()
    print(f"schema: {time.perf_counter() - began:.2f} s", flush=True)


def finish(target, plan: dict) -> None:
    began = time.perf_counter()
    target.finish()
    plan["done"]["finish"] = 1
    with target.loading() as connection:
        write_plan(target, connection, plan)
        connection.commit()
    print(f"finish: {time.perf_counter() - began:.2f} s, database size {target.size()} bytes", flush=True)


def run_data(options) -> int:
    deadline = math.inf if options.max_seconds is None else time.monotonic() + options.max_seconds
    target = open_target(options)
    claimed, saved = owned_plan(target)
    plan = wanted_plan(options, saved)
    rows = Rows(plan["seed"], plan["rows"])
    steps = STEPS[:STEPS.index(options.table) + 1] if options.table else STEPS
    if options.table:
        missing = [step for step in steps[:-1] if not step_complete(plan, rows, step)]
        if missing:
            raise Stop(f"These come first and are not complete: {', '.join(missing)}.")
    if not claimed:
        target.claim()
    for step in steps:
        if step_complete(plan, rows, step):
            continue
        if step == "schema":
            make_schema(target, plan)
        elif step == "finish":
            finish(target, plan)
        else:
            load_table(target, plan, rows, step, deadline)
        if time.monotonic() >= deadline:
            break
    left = [step for step in STEPS if not step_complete(plan, rows, step)]
    print(f"left: {', '.join(left)}" if left else "complete")
    return 0


# ── server ───────────────────────────────────────────────────────────────────

def server_environment(target, folder: Path) -> dict:
    kept = {name: value for name, value in os.environ.items()
            if not name.upper().startswith(("DB_", "FLOWGATE_", "PG"))}
    return {**kept,
            # An empty value here still wins over the same name in a .env file.
            **dict.fromkeys(("DB_HOST", "DB_USER", "DB_PASSWORD", "DB_DATABASE", "DB_SCHEMA", "DB_PATH", "DB_POOL_MIN",
                             "DB_POOL_MAX", "DB_MAX_PARALLEL_QUERIES", "DB_ACQUIRE_TIMEOUT", "DB_SERVER_PROCESSES",
                             "DB_RESERVED_CONNECTIONS", "DB_POOL_MAX_LIFETIME", "DB_POOL_MAX_IDLE"), ""),
            "DB_PORT": "0", "DB_LOG": "false", "DB_BACKEND": "sqlalchemy", "AUTO_MIGRATION": "true", "TESTING": "0",
            "ALLOWED_ORIGIN": "http://localhost", "SECRET_KEY": "db-perf-baseline-key-for-local-use-only",
            "CONTEXT": CONTEXT, "MAINTENANCE_MODE": "false", "ACCESS_TOKEN_EXPIRE_MINUTES": "1440",
            "RATE_LIMIT_DEFAULT": "1000000/hour", "RATE_LIMIT_LOGIN": "1000/minute",
            "FLOWGATE_STORAGE_DIR": str(folder / "storage"),
            "FLOWGATE_STARTUP_ENV_FILE": str(folder / "no-startup.env"),
            "PYTHONIOENCODING": "utf-8", **target.server_settings()}


class Server:
    """The server of this checkout as a child process, stopped at the end of the ``with`` block."""

    def __init__(self, target, files: "dict[str, str] | None" = None):
        self.target, self.files = target, files or {}

    def __enter__(self) -> "Server":
        self._folder = tempfile.TemporaryDirectory(prefix="db_perf_", ignore_cleanup_errors=True)
        folder = Path(self._folder.name)
        (folder / "storage").mkdir()
        for name, text in self.files.items():
            file = folder / "storage" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        environment = {**server_environment(self.target, folder), "FLOWGATE_PORT": str(port)}
        self._log = folder / "server.log"
        command = [sys.executable, str(Path(__file__).resolve()), "serve", "--port", str(port)]
        began = time.perf_counter()
        with open(self._log, "wb") as log:
            self._process = subprocess.Popen(command, cwd=SERVER, env=environment, stdin=subprocess.PIPE, stdout=log,
                                             stderr=subprocess.STDOUT)
        self.client = http.client.HTTPConnection("127.0.0.1", port, timeout=START_TIMEOUT)
        self.headers = {"Content-Type": "application/json"}
        try:
            self._wait_answer()
        except BaseException:
            self.__exit__()
            raise
        self.start_ms = (time.perf_counter() - began) * 1000
        return self

    def __exit__(self, *_) -> None:
        self.client.close()
        self._process.stdin.close()
        try:
            self._process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        self._folder.cleanup()

    def _output(self) -> str:
        text = self._log.read_text(encoding="utf-8", errors="replace")[-3000:]
        for secret in self.target.secrets:
            text = text.replace(secret, "***")
        return text

    def _wait_answer(self) -> None:
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                raise Stop(f"The server stopped with exit code {self._process.returncode}.\n{self._output()}")
            try:
                self.call("GET", STATE_PATH)
                return
            except OSError:
                self.client.close()
                time.sleep(0.02)
        raise Stop(f"The server did not answer within {START_TIMEOUT} s.\n{self._output()}")

    def call(self, method: str, path: str, body: "dict | None" = None,
             expected: int = 200) -> "tuple[float, int, dict]":
        """``(milliseconds, queries, answer)`` of one request."""
        data = None if body is None else json.dumps(body).encode()
        began = time.perf_counter()
        self.client.request(method, path, data, self.headers)
        response = self.client.getresponse()
        raw = response.read()
        elapsed = (time.perf_counter() - began) * 1000
        if response.status != expected:
            raise Stop(f"{method} {path} answered {response.status}: {raw[:300].decode('utf-8', 'replace')}\n"
                       f"{self._output()}")
        return elapsed, int(response.getheader(QUERIES_HEADER, "0")), json.loads(raw)

    def wait_idle(self) -> None:
        """Wait for the work the server does in the background right after its start."""
        deadline = time.monotonic() + START_TIMEOUT
        while running := self.call("GET", STATE_PATH)[2]["running"]:
            if time.monotonic() > deadline:
                raise Stop(f"Still running after the start: {', '.join(running)}.")
            time.sleep(0.1)

    def sign_in(self) -> None:
        answer = self.call("POST", f"{CONTEXT}/auth/login", {"username": "perf00", "password": PASSWORD})[2]
        self.headers["Authorization"] = f"Bearer {answer['access_token']}"

    def hold_clock(self) -> None:
        self.call("GET", HOLD_PATH)


def holding_clock(real, held: list):
    """``real``, except that it stands still at ``held[0]`` for the modules of the server.

    Their caches expire by this clock. Without the hold, a slow call reloads them and has more queries than a fast one.
    """
    def monotonic() -> float:
        if held and sys._getframe(1).f_globals.get("__name__", "").startswith("flowgate."):
            return held[0]
        return real()

    return monotonic


def serve(port: int) -> int:
    """The child process: the server with a query count on every answer, until its standard input closes."""
    sys.path[0] = str(SERVER)
    real_monotonic, held = time.monotonic, []
    time.monotonic = holding_clock(real_monotonic, held)
    from contextvars import ContextVar

    import uvicorn
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    from routers.main import app

    counter: ContextVar = ContextVar("perf_queries", default=None)

    @event.listens_for(Engine, "before_cursor_execute")
    def count(connection, cursor, statement, parameters, context, executemany):
        if (queries := counter.get()) is not None:
            queries[0] += 1

    async def counted_app(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        if scope["path"] in (STATE_PATH, HOLD_PATH):
            if scope["path"] == HOLD_PATH:
                held[:] = [real_monotonic()]
            running = sorted(thread.name for thread in threading.enumerate()
                             if thread.name.startswith(STARTUP_THREADS))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            return await send({"type": "http.response.body", "body": json.dumps({"running": running}).encode()})
        # The list is shared with the worker threads, which get a copy of this context.
        queries = [0]
        counter.set(queries)

        async def send_counted(message):
            if message["type"] == "http.response.start":
                header = (QUERIES_HEADER.encode(), str(queries[0]).encode())
                message = {**message, "headers": [*message.get("headers", ()), header]}
            await send(message)

        await app(scope, receive, send_counted)

    server = uvicorn.Server(uvicorn.Config(counted_app, host="127.0.0.1", port=port, log_level="warning",
                                           timeout_keep_alive=120, timeout_graceful_shutdown=3))

    def stop_with_parent():
        sys.stdin.buffer.read()
        held.clear()
        server.should_exit = True

    threading.Thread(target=stop_with_parent, daemon=True).start()
    server.run()
    return 0


# ── measure ──────────────────────────────────────────────────────────────────

def summary(times: list) -> dict:
    ordered = sorted(times)
    return {"median_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 3)}


def git(*arguments: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(SERVER), *arguments], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Stop(f"git gave no answer ({type(error).__name__}); name the commit with --commit.") from None
    if done.returncode:
        raise Stop(f"git gave no answer ({done.stderr.strip()[:300]}); name the commit with --commit.")
    return done.stdout.strip()


def commit_state(named: "str | None") -> dict:
    if named:
        return {"commit": named, "uncommitted_changes": None}
    return {"commit": git("rev-parse", "HEAD"),
            "uncommitted_changes": bool(git("status", "--porcelain", "--untracked-files=no"))}


def machine() -> dict:
    cpu = platform.processor()
    try:
        lines = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines()
        cpu = next(line.partition(":")[2].strip() for line in lines if line.startswith("model name"))
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, StopIteration, AttributeError, ValueError):
        memory = None
    return {"name": platform.node(), "cpu": cpu, "cores": os.cpu_count(), "memory_bytes": memory,
            "system": platform.platform(), "python": platform.python_version()}


def pick(dice: random.Random, choices: list, count: int) -> list:
    """``count`` choices without a repeat while there are enough of them."""
    chosen = dice.sample(choices, min(count, len(choices)))
    return [chosen[i % len(chosen)] for i in range(count)]


def requests_to_measure(rows: Rows, count: int) -> "tuple[dict, dict]":
    """``{name: [(method, path, body, status)]}`` and the bodies of the documents the requests touch."""
    dice = random.Random(f"{rows.seed}:requests")
    notes = [i for i in range(0, rows.documents, len(TYPES)) if rows.type_code(i) == "N"]
    read, saved = pick(dice, notes, count), pick(dice, notes, count)
    talks = [rows.doc_id(rows.conversation_document(i)) for i in range(rows.conversations)]
    listed, added = pick(dice, talks, count), pick(dice, talks, count)
    projects = pick(dice, [rows.project_id(i) for i in range(rows.projects)], count)
    text = f"# Performance\n\n{rows.words(dice, 4000, 4000)}\n"
    api = f"{CONTEXT}/api/v1/documents"
    requests = {
        "document_read": [("GET", f"{api}/{rows.doc_id(i)}", None, 200) for i in read],
        "document_list": [("GET", f"{api}?project_id={project}", None, 200) for project in projects],
        "document_save": [("PATCH", f"{api}/{rows.doc_id(i)}/content",
                           {"content": f"{text}\n{call}\n"}, 200) for call, i in enumerate(saved)],
        "turn_list": [("GET", f"{api}/{doc_id}/conversation/turns?limit=50&include_head=1", None, 200)
                      for doc_id in listed],
        "turn_add": [("POST", f"{api}/{doc_id}/conversation/turn",
                      {"body": rows.words(dice, 100, 1200), "idempotency_key": f"perf-call-{call}"}, 201)
                     for call, doc_id in enumerate(added)],
    }
    return requests, {rows.file_path(i): text for i in {*read, *saved}}


REQUESTS = ("document_read", "document_list", "document_save", "turn_list", "turn_add")


def write_result(path: Path, result: dict) -> None:
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


def unmeasured(result: dict) -> list:
    """The requests, and the start, that still miss calls."""
    left = [name for name in REQUESTS
            if any(len(result["requests"][name][part]) < result["repeats"] for part in ("times_ms", "query_counts"))]
    return left + ["startup"] * (len(result["startup"]["times_ms"]) < result["starts"])


def rounds_for(calls: int) -> int:
    return math.ceil(calls / ROUND_CALLS)


def measure_requests(target, rows: Rows, result: dict, out: Path, deadline: float) -> None:
    rounds, size = rounds_for(result["repeats"]), WARM_UP + ROUND_CALLS
    requests, files = requests_to_measure(rows, rounds * WARM_UP + result["repeats"])
    for done in range(result["rounds_started"], rounds):
        # Saved before the first request: what a broken round wrote cannot be taken back, so it must not be repeated.
        result["rounds_started"] = done + 1
        write_result(out, result)
        with Server(target, files) as server:
            server.wait_idle()
            server.sign_in()
            server.hold_clock()
            for name in REQUESTS:
                measured, calls = result["requests"][name], requests[name][done * size:(done + 1) * size]
                for call in calls[:WARM_UP]:
                    server.call(*call)
                for call in calls[WARM_UP:]:
                    elapsed, queries, _ = server.call(*call)
                    measured["times_ms"].append(round(elapsed, 3))
                    measured["query_counts"].append(queries)
                measured.update(summary(measured["times_ms"]), queries=statistics.median_high(measured["query_counts"]))
        write_result(out, result)
        print(f"round {done + 1}/{rounds}", flush=True)
        if time.monotonic() >= deadline:
            break
    for name, measured in result["requests"].items():
        print(f"{name}: {len(measured['times_ms'])}/{result['repeats']} calls, median {measured['median_ms']} ms, "
              f"top 5% {measured['p95_ms']} ms, {measured['queries']} queries", flush=True)


def measure_startup(target, result: dict, out: Path, deadline: float) -> None:
    measured = result["startup"]
    if not measured["times_ms"]:
        # Left out: this start can still change the schema of a copied database.
        with Server(target) as server:
            server.wait_idle()
    while len(measured["times_ms"]) < result["starts"]:
        with Server(target) as server:
            measured["times_ms"].append(round(server.start_ms, 3))
            server.wait_idle()
        measured.update(summary(measured["times_ms"]))
        write_result(out, result)
        if time.monotonic() >= deadline:
            break
    print(f"startup: {len(measured['times_ms'])}/{result['starts']} starts, median {measured['median_ms']} ms, "
          f"top 5% {measured['p95_ms']} ms", flush=True)


def run_measure(options) -> int:
    deadline = math.inf if options.max_seconds is None else time.monotonic() + options.max_seconds
    if options.repeats < 1 or options.starts < 1:
        raise Stop("--repeats and --starts must be at least 1.")
    target = open_target(options)
    plan = owned_plan(target)[1]
    if plan is None or plan["format"] != FORMAT:
        raise Stop("The database holds no data of this tool. Run the data command first.")
    rows = Rows(plan["seed"], plan["rows"])
    left = [step for step in STEPS if not step_complete(plan, rows, step)]
    if left:
        raise Stop(f"The data is not complete: {', '.join(left)}.")
    conditions = {"format": FORMAT, **commit_state(options.commit), "machine": machine(),
                  "database": {"kind": target.kind, "version": target.version()}, "seed": plan["seed"],
                  "rows": plan["rows"], "repeats": options.repeats, "starts": options.starts, "warm_up": WARM_UP,
                  "round_calls": ROUND_CALLS}
    out = Path(options.out)
    if not out.parent.is_dir():
        raise Stop("The folder of --out does not exist.")
    if out.exists():
        result = read_result(out)
        if any(result.get(name) != value for name, value in conditions.items()):
            raise Stop("--out holds a result measured under other conditions.")
        if result["rounds_started"] > rounds_for(len(result["requests"][REQUESTS[-1]]["times_ms"])):
            raise Stop("The last run broke off inside a round and left a part of its writes in the database. Measure "
                       "again with a fresh copy of the database and another --out.")
        if not unmeasured(result):
            raise Stop("--out already holds a complete result.")
    else:
        result = {**conditions, "table_rows": target.counts(list(rows.tables)), "data_bytes": target.size(),
                  "rounds_started": 0,
                  "requests": {name: {"times_ms": [], "query_counts": []} for name in REQUESTS},
                  "startup": {"times_ms": []}}
    requests_left = unmeasured(result) != ["startup"]
    if requests_left:
        measure_requests(target, rows, result, out, deadline)
    if unmeasured(result) == ["startup"] and (not requests_left or time.monotonic() < deadline):
        measure_startup(target, result, out, deadline)
    left = unmeasured(result)
    print(f"left: {', '.join(left)}" if left else "complete")
    return 0


# ── compare ──────────────────────────────────────────────────────────────────

def read_result(path: Path) -> dict:
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Stop(f"{path} cannot be read ({type(error).__name__}).") from None
    if not isinstance(result, dict) or result.get("format") != FORMAT:
        raise Stop(f"{path} is not a result of this version of the tool.")
    return result


def why_not_comparable(before: dict, after: dict) -> list:
    reasons = [f"{name} differs" for name in ("machine", "database", "seed", "rows", "table_rows", "repeats", "starts",
                                              "warm_up", "round_calls") if before[name] != after[name]]
    for name, result in (("the first", before), ("the second", after)):
        if left := unmeasured(result):
            reasons.append(f"{name} result misses {', '.join(left)}")
    return reasons


def judge(before: dict, after: dict) -> list:
    """``[(name, before, after, passed)]``: no call with more queries, and no median more than a tenth slower."""
    lines = []
    for name in REQUESTS:
        old, new = before["requests"][name], after["requests"][name]
        lines.append((f"{name} median ms", old["median_ms"], new["median_ms"],
                      new["median_ms"] <= old["median_ms"] * SLOWER_LIMIT))
        counts = list(zip(old["query_counts"], new["query_counts"]))
        more = [str(call) for call, (few, many) in enumerate(counts, 1) if many > few]
        lines.append((f"{name} queries" + (f", more in call {', '.join(more)}" if more else ""),
                      sum(old["query_counts"]), sum(new["query_counts"]), not more))
    old, new = before["startup"]["median_ms"], after["startup"]["median_ms"]
    return [*lines, ("startup median ms", old, new, new <= old * SLOWER_LIMIT)]


def run_compare(options) -> int:
    before, after = read_result(Path(options.before)), read_result(Path(options.after))
    if reasons := why_not_comparable(before, after):
        raise Stop(f"Not comparable: {'; '.join(reasons)}.")
    lines = judge(before, after)
    print(f"before {before['commit']}\nafter  {after['commit']}")
    for name, old, new, passed in lines:
        print(f"{'pass' if passed else 'FAIL'}  {name}: {old} -> {new} ({(new / old - 1) * 100 if old else 0:+.1f}%)")
    passed = all(line[3] for line in lines)
    print("PASS" if passed else "FAIL")
    return 0 if passed else 1


# ── command line ─────────────────────────────────────────────────────────────

def parser() -> argparse.ArgumentParser:
    main_parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = main_parser.add_subparsers(dest="command", required=True, metavar="{data,measure,compare}")
    data = commands.add_parser("data", help="fill an empty database, or go on filling one")
    measure = commands.add_parser("measure", help="time requests and starts into a JSON result")
    for command in (data, measure):
        database = command.add_mutually_exclusive_group(required=True)
        database.add_argument("--sqlite", metavar="PATH")
        database.add_argument("--postgres", metavar="URL")
        command.add_argument("--max-seconds", type=float,
                             help="stop after the batch, round or start that passes this time; run again to go on")
    data.add_argument("--seed", type=int, help=f"default {DEFAULT_SEED}")
    for name, count in DEFAULT_ROWS.items():
        data.add_argument(f"--{name.replace('_', '-')}", type=int, metavar="ROWS", help=f"default {count}")
    data.add_argument("--table", choices=STEPS, help="do only this step")
    measure.add_argument("--out", required=True, metavar="JSON")
    measure.add_argument("--repeats", type=int, default=30, help="measured calls per request, default 30")
    measure.add_argument("--starts", type=int, default=5, help="measured starts, default 5")
    measure.add_argument("--commit", metavar="NAME", help="recorded instead of asking git")
    compare = commands.add_parser("compare", help="judge the second result against the first")
    compare.add_argument("before", metavar="BEFORE")
    compare.add_argument("after", metavar="AFTER")
    commands.add_parser("serve").add_argument("--port", type=int, required=True)
    return main_parser


def database_errors() -> tuple:
    try:
        import psycopg2
    except ImportError:
        return (sqlite3.Error,)
    return sqlite3.Error, psycopg2.Error


def main(arguments: "list[str] | None" = None) -> int:
    options = parser().parse_args(arguments)
    if options.command == "serve":
        return serve(options.port)
    try:
        return {"data": run_data, "measure": run_measure, "compare": run_compare}[options.command](options)
    except Stop as stop:
        print(stop, file=sys.stderr)
    except database_errors() as error:
        # A PostgreSQL message can name the host and the user.
        detail = f": {error}" if isinstance(error, sqlite3.Error) else ""
        print(f"The database refused the work ({type(error).__name__}{detail}).", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
