import os as _os
from db_migration import target as db_target

_SERVER_DIR = _os.path.dirname(_os.path.abspath(__file__))
# Before Settings() below reads the environment: a launcher that does not go through stg.py
# (the container's uvicorn command, dev scripts) still gets the values saved on the
# System > Server start settings screen. No-op when stg.py already applied them.
db_target.apply_start_settings(_SERVER_DIR)

import logging
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import field_validator, model_validator
from typing import Optional
from enum import Enum
from auth2fa import TwoFactorAuth
import os
import re
import LogAssist.log as logger
import db_bootstrap
from util import jsonutil as json
# Load logger.json relative to this file so tests running from other CWDs succeed
_LOGGER_JSON_PATH = _os.path.join(_os.path.dirname(__file__), "logger.json")
logger_config = json.json_read(_LOGGER_JSON_PATH)
# LogAssist creates the folder without exist_ok; parallel test workers race on it.
_log_dir = _os.path.dirname(logger_config.get("file_timed", {}).get("file_name", ""))
if _log_dir:
    _os.makedirs(_log_dir, exist_ok=True)
logger.logger_init(logger_config)

_migration_log = logging.getLogger("db_migration")

class DBType(str, Enum):
    MYSQL = "mysql"
    SQLITE = "sqlite"
    SQLITE3 = "sqlite3"
    POSTGRES = "postgres"
    LOCAL = "local"

class Settings(BaseSettings):
    ALLOWED_ORIGIN: str
    SECRET_KEY: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    CONTEXT: str
    DB_TYPE: DBType
    DB_HOST: str = ""
    DB_PORT: int = 0
    DB_USER: str = ""
    DB_PASSWORD: str = ""
    DB_DATABASE: str = ""
    DB_SCHEMA: str = ""
    # Default off to match .env.sample:25-29's direction.
    DB_LOG: bool = False
    DB_PATH: str = ""

    # Bound concurrent queries with a semaphore; the pool must cover every permit.
    # Keep DB_POOL_MAX >= DB_MAX_PARALLEL_QUERIES and retain enough idle connections
    # to avoid reconnecting on every burst. SQLite ignores these pool settings.
    # acquire_timeout bounds permit waits; lifetime/idle limits recycle connections
    # before a proxy or database closes them underneath the pool.
    DB_MAX_PARALLEL_QUERIES: int = 20
    # psycopg2 closes returned connections above minconn. Match the permit count
    # so bursts within the concurrency limit reuse connections instead of reconnecting.
    DB_POOL_MIN: int = 20
    DB_POOL_MAX: int = 24
    # the whole-server connection budget this process must fit into.
    # Boot checks DB_POOL_MAX * DB_SERVER_PROCESSES against PostgreSQL's
    # max_connections - superuser_reserved_connections - DB_RESERVED_CONNECTIONS
    # (other clients: migrations, psql, test runners) and logs ERROR when over.
    DB_SERVER_PROCESSES: int = 3
    DB_RESERVED_CONNECTIONS: int = 20
    DB_ACQUIRE_TIMEOUT: float = 30.0
    DB_POOL_MAX_LIFETIME: Optional[float] = 1800.0
    DB_POOL_MAX_IDLE: Optional[float] = 300.0

    # Preset activation is managed by server/res/preset_hands.json.

    # Toggle maintenance with MAINTENANCE_MODE=true/false in .env
    # Message is delivered based on server/res/maintenance/maintenance_{lang}.txt file
    MAINTENANCE_MODE: bool = False

    RATE_LIMIT_DEFAULT: str = "100/hour"
    RATE_LIMIT_LOGIN: str = "5/minute"
    RATE_LIMIT_UPLOAD: str = "20/hour"
    RATE_LIMIT_DOWNLOAD: str = "50/hour"

    # Token peppers support rotation through the active key ID.
    FLOWGATE_TOKEN_PEPPER_ACTIVE_ID: str | None = None
    FLOWGATE_TOKEN_PEPPER_V1: str | None = None
    FLOWGATE_INBOX_CONTENT_MAX: int = 10485760  # 10 MB default

    # Git integration — base64-encoded 32-byte AES key for the
    # project git credential store. Provisioned by the docker entrypoint (or the
    # storage-root key-file fallback); _PREV enables rotation-time decryption.
    FLOWGATE_GIT_ENCRYPT_KEY: str | None = None
    FLOWGATE_GIT_ENCRYPT_KEY_PREV: str | None = None

    # Base64-encoded 32-byte TOTP AES key; _PREV permits rotation-time decryption.
    # Declare .env keys because Pydantic rejects unknown fields. A missing key
    # permits startup but prevents the first 2FA enrolment.
    FLOWGATE_TOTP_ENCRYPT_KEY: str | None = None
    FLOWGATE_TOTP_ENCRYPT_KEY_PREV: str | None = None

    # Provider credentials use a separate AES key so Git, TOTP and API keys rotate
    # independently. When blank, generate a key file under the storage root.
    # _PREV permits rotation-time decryption; declarations allow these keys in .env.
    FLOWGATE_AI_ENCRYPT_KEY: str | None = None
    FLOWGATE_AI_ENCRYPT_KEY_PREV: str | None = None
    FLOWGATE_AI_EVALUATION_HMAC_KEY: str | None = None
    FLOWGATE_AGENT_PEPPER: str | None = None
    FLOWGATE_AGENT_PEPPER_ID: str = "primary"

    # stg.py reads these from the environment after load_dotenv. Declare them
    # here so Pydantic accepts the same .env used by the systemd entry point.
    FLOWGATE_PORT: int = 8089
    FLOWGATE_BIND_HOST: str = "0.0.0.0"
    # stg.py starts the install app until setup writes INSTALL_LOCK=true (F143).
    INSTALL_LOCK: bool = False

    # Reload is for development. Keep one worker while SSE uses an in-process
    # publisher; events do not cross worker boundaries.
    FLOWGATE_RELOAD: bool = False
    FLOWGATE_WORKERS: int = 1

    # Install lock read by stg.py / install_app (F143 FR-1); declared so the same .env loads.
    # Plain str: the app does not use it, so no value may block boot.
    INSTALL_LOCK: str = ""

    # At every boot: apply the revisions the database lacks. When false, nothing is applied
    # and the boot stops unless the database is up to date.
    AUTO_MIGRATION: bool = True
    # The one version unknown to this code that the server may start with, without applying anything.
    DB_ALLOWED_NEWER_REVISION: str = ""

    # Canonical origin for EXTERNAL CLI providers, not the browser/operator URL.
    # Origin only (scheme://host[:port]); conversation/help/document/inbox paths
    # are appended from the operator base. When unset, the resolver uses plain-http
    # loopback: the explicit port of an http operator origin, otherwise (https, i.e.
    # a TLS proxy in front, or no port) FLOWGATE_PORT (normally 8089). A local
    # deployment should normally use http://127.0.0.1:8089. Invalid configured
    # values fail fast rather than risking bearer-token delivery to another origin.
    FLOWGATE_AGENT_API_BASE: str | None = None

    # the OPERATOR-facing origin (scheme://host[:port]) for AI starts that have no
    # HTTP request -- Graph node starts, card reviews / Q answers, recovery jobs. A remote Agent connects to it, so it
    # must be reachable from the Agent PC (never loopback). When unset, such a start uses the run user's latest
    # non-loopback request origin (as chat does), else loopback. Not the agent base above.
    FLOWGATE_OPERATOR_API_BASE: str | None = None

    @field_validator("FLOWGATE_INBOX_CONTENT_MAX", mode="before")
    @classmethod
    def _blank_int_uses_default(cls, v):
        # .env / OS env / compose can supply this key as an EMPTY string (e.g.
        # `.env.sample` ships `FLOWGATE_INBOX_CONTENT_MAX=` and setup copies it
        # verbatim without filling it in). pydantic only falls back to the
        # default when a key is ABSENT, so a present-but-blank value would try to
        # coerce "" -> int and crash the boot. Treat blank as "unset".
        if isinstance(v, str) and v.strip() == "":
            return 10485760
        return v

    @field_validator(
        "DB_PORT",
        "DB_MAX_PARALLEL_QUERIES",
        "DB_POOL_MIN",
        "DB_POOL_MAX",
        "DB_ACQUIRE_TIMEOUT",
        "DB_POOL_MAX_LIFETIME",
        "DB_POOL_MAX_IDLE",
        "DB_SERVER_PROCESSES",
        "DB_RESERVED_CONNECTIONS",
        mode="before",
    )
    @classmethod
    def _blank_db_value_uses_default(cls, v, info):
        # Same blank-value hazard as FLOWGATE_INBOX_CONTENT_MAX above: a key that
        # is PRESENT but empty (`DB_POOL_MAX=` in a copied .env) never falls back
        # to the declared default and would crash the boot on "" -> int/float.
        # Resolve the field's own default instead of hardcoding one per field.
        if isinstance(v, str) and v.strip() == "":
            field = cls.model_fields[info.field_name]
            return field.default
        return v

    @model_validator(mode="after")
    def _check_pool_sizing(self):
        # Rejected here whatever the engine is: the message names the two .env keys
        # the operator actually set.
        if self.DB_POOL_MAX < self.DB_MAX_PARALLEL_QUERIES:
            raise ValueError(
                f"DB_POOL_MAX ({self.DB_POOL_MAX}) must be >= "
                f"DB_MAX_PARALLEL_QUERIES ({self.DB_MAX_PARALLEL_QUERIES}): a "
                "pool smaller than the concurrency limit is exhausted before "
                "that limit is reached."
            )
        if self.DB_POOL_MIN > self.DB_POOL_MAX:
            raise ValueError(
                f"DB_POOL_MIN ({self.DB_POOL_MIN}) must be <= DB_POOL_MAX "
                f"({self.DB_POOL_MAX})."
            )
        return self

    @model_validator(mode="before")
    @classmethod
    def _ignore_retired_terminal_env(cls, values):
        # A leftover TERMINAL_ENABLED or DB_BACKEND in .env must not block boot.
        if isinstance(values, dict):
            retired = {k.lower(): v for k, v in values.items() if k.lower() in ("terminal_enabled", "db_backend")}
            values = {k: v for k, v in values.items() if k.lower() not in retired}
            if str(retired.get("db_backend") or "").strip().lower() == "sqloader":
                logger.warning("DB_BACKEND=sqloader is ignored: the setting is gone and every query runs on SQLAlchemy")
        return values

    model_config = SettingsConfigDict(env_file=_os.path.join(_SERVER_DIR, ".env"), env_file_encoding="utf-8")

settings = Settings()


# Pydantic reads .env without populating os.environ, which the crypto services use.
# Mirror missing keys for launchers that bypass stg.py/load_dotenv; explicit OS
# environment values retain precedence.
for _env_key in (
    "FLOWGATE_TOTP_ENCRYPT_KEY",
    "FLOWGATE_TOTP_ENCRYPT_KEY_PREV",
    "FLOWGATE_GIT_ENCRYPT_KEY",
    "FLOWGATE_GIT_ENCRYPT_KEY_PREV",
    "FLOWGATE_AI_ENCRYPT_KEY",
    "FLOWGATE_AI_ENCRYPT_KEY_PREV",
    "FLOWGATE_AI_EVALUATION_HMAC_KEY",
    "FLOWGATE_AGENT_PEPPER",
    "FLOWGATE_AGENT_PEPPER_ID",
):
    _env_val = getattr(settings, _env_key, None)
    if _env_val and not os.environ.get(_env_key):
        os.environ[_env_key] = _env_val


# 🔹 DB settings class (singleton pattern)
class DatabaseSetting:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(DatabaseSetting, cls).__new__(cls)
            cls._instance._init_db()
        return cls._instance

    def _init_db(self):
        """Initialize DB."""
        self.db_instance = None
        self.tfa = None
        # db_migration logs under its own name, and LogAssist gives its handlers to its own logger only.
        for handler in logger.logger.handlers:
            _migration_log.addHandler(handler)
        _migration_log.setLevel(logging.INFO)
        self.target = self._confirm_target()

        # this used to dump the whole Settings
        # object (str(settings)), which put SECRET_KEY, DB_PASSWORD and the
        # FLOWGATE_*_ENCRYPT_KEY values into logs/default.log in plain text on
        # every boot, independent of DB_LOG. Allow-list only the fields this
        # line exists to show (which DB, which pool/migration knobs).
        logger.debug(
            "settings",
            {
                "DB_TYPE": settings.DB_TYPE.value,
                "DB_HOST": settings.DB_HOST,
                "DB_PORT": settings.DB_PORT,
                "DB_DATABASE": settings.DB_DATABASE,
                "DB_SCHEMA": settings.DB_SCHEMA,
                "DB_LOG": settings.DB_LOG,
                "DB_POOL_MIN": settings.DB_POOL_MIN,
                "DB_POOL_MAX": settings.DB_POOL_MAX,
                "DB_MAX_PARALLEL_QUERIES": settings.DB_MAX_PARALLEL_QUERIES,
                "AUTO_MIGRATION": settings.AUTO_MIGRATION,
                "DB_ALLOWED_NEWER_REVISION": settings.DB_ALLOWED_NEWER_REVISION,
            },
        )

        try:
            from db_migration.errors import MigrationError
            from db_migration.lock import migration_lock

            with migration_lock(self.target):
                self._prepare_structure()
                self.instance_init()
        except ImportError as error:
            # Left as an ImportError, a caller that guards its import of this module would go on without a database.
            _stop([f"The database cannot be prepared: {error}", _INSTALL_PACKAGES], db_target.EXIT_WRONG_TARGET)
        except (MigrationError, db_target.BootstrapDBError, OSError) as error:
            exit_code = getattr(error, "exit_code", db_target.EXIT_WRONG_TARGET)
            _stop([str(error), _next_try(exit_code)], exit_code)

    def _confirm_target(self):
        """The database this start uses, checked before anything is written to it.

        Every later step reads the DB_* settings, so they take the resolved values here.
        """
        try:
            values = db_target.read_settings(_SERVER_DIR)
            target = seen = db_target.resolve(values, _SERVER_DIR)
            db_target.check_start_folder(values, target)
            if target.kind == db_target.POSTGRES:
                conn, seen = db_bootstrap.open_target(target)
                conn.close()
        except db_target.WrongTargetError as error:   # its message says what to change
            _stop([str(error)], db_target.EXIT_WRONG_TARGET)
        except db_target.BootstrapDBError as error:
            if isinstance(error.__cause__, ImportError):
                _stop([str(error), _INSTALL_PACKAGES], db_target.EXIT_WRONG_TARGET)
            _stop([str(error), _CHECK_SETTINGS, _next_try(1)], 1)
        if db_target.resolve_kind(settings.DB_TYPE.value) != target.kind:
            settings.DB_TYPE = DBType(target.kind)
        for name in ("path", "host", "port", "user", "password", "database", "schema"):
            setattr(settings, f"DB_{name.upper()}", getattr(target, name))
        logger.info(f"DB target: {seen.describe()}")
        return seen

    def _prepare_structure(self):
        """Bring the database to the version of the code, or stop the start. The caller holds the migration lock."""
        from db_migration.legacy import examine, hand_over
        from db_migration.runner import apply_revisions
        from db_migration.state import State, Step

        while True:
            found = examine(self.target, allowed_newer=settings.DB_ALLOWED_NEWER_REVISION)
            judgement = found.judgement
            _migration_log.info("database state: %s (version %s, newest %s)", judgement.state.value,
                                judgement.version or "none", judgement.head)
            for warning in found.warnings:
                _migration_log.warning(warning)
            step = judgement.next_step(settings.AUTO_MIGRATION)
            if step is Step.HAND_OVER:
                hand_over(judgement)
            elif step is Step.APPLY:
                apply_revisions(judgement)
            elif step is Step.START:
                if judgement.state is State.NEWER:
                    _migration_log.warning("DB_ALLOWED_NEWER_REVISION names version %s: starting without applying "
                                           "anything", judgement.version)
                return
            else:
                _stop(_why_stopped(judgement), judgement.exit_code)

    def instance_init(self):
        """Open the engine, repair the data and set up 2FA on it. The caller holds the migration lock."""
        from flowgate.infra.db import sqlalchemy_db
        from flowgate.infra.db.auth2fa_adapter import Auth2faAdapter

        try:
            self.db_instance = sqlalchemy_db.open_database(
                settings.DB_TYPE.value,
                path=settings.DB_PATH,
                host=settings.DB_HOST,
                port=settings.DB_PORT,
                user=settings.DB_USER,
                password=settings.DB_PASSWORD,
                database=settings.DB_DATABASE,
                log_statements=settings.DB_LOG,
                max_parallel_queries=settings.DB_MAX_PARALLEL_QUERIES,
                acquire_timeout=settings.DB_ACQUIRE_TIMEOUT,
                pool_min=settings.DB_POOL_MIN,
                pool_max=settings.DB_POOL_MAX,
                max_lifetime=settings.DB_POOL_MAX_LIFETIME,
                max_idle=settings.DB_POOL_MAX_IDLE,
            )
        except SystemExit as stopped:
            _stop([str(stopped), _CHECK_SETTINGS, _next_try(1)], 1)

        # dialect-agnostic data backfills that replace SQLite-only JSON DML
        # migrations (see db/backfills/). Idempotent — safe to run on every boot —
        # and must never block startup, so failures are logged, not raised.
        try:
            from flowgate.infra.db.backfills.rejection_id_backfill import (
                run_rejection_id_backfill,
            )
            n = run_rejection_id_backfill(self.db_instance)
            if n:
                logger.debug(f"✅ rejection_id backfill: {n} document(s) updated")
        except Exception as e:
            import traceback
            logger.error(f"⚠️ rejection_id backfill skipped: {e}")
            logger.error(traceback.format_exc())

        # legacy ai_invoke_runs.register_errors elements become
        # register_context_failures rows. Python, not DML in migration 094, for the same
        # reason as above — unrolling a JSON array needs jsonb_array_elements / JSON_TABLE /
        # json_each, three spellings that do not survive each other's engine. The source
        # column is left untouched, and the transform is idempotent on (correlation_id, boundary).
        try:
            from flowgate.infra.db.backfills.register_context_failure_backfill import (
                run_register_context_failure_backfill,
            )
            n = run_register_context_failure_backfill(self.db_instance)
            if n:
                logger.debug(f"✅ register context failure backfill: {n} row(s) offered")
        except Exception as e:
            import traceback
            logger.error(f"⚠️ register context failure backfill skipped: {e}")
            logger.error(traceback.format_exc())

        # F192-3 D1: the cards with no run time value get the one they run with now (migration 236's source column).
        try:
            from flowgate.flow.card.settings import fields, run_defaults
            from flowgate.infra.db.backfills.card_run_time_backfill import run_card_run_time_backfill
            n = run_card_run_time_backfill(self.db_instance, fields, run_defaults)
            if n["cards"]:
                logger.debug(f"✅ card run time backfill: {n}")
        except Exception as e:
            import traceback
            logger.error(f"⚠️ card run time backfill skipped: {e}")
            logger.error(traceback.format_exc())

        # Initialize 2FA (using SQLStorage + Auth2faAdapter)
        try:
            self.tfa = TwoFactorAuth(issuer="ChipSama", sq=Auth2faAdapter(self.db_instance))
            logger.debug("✅ 2FA initialized with SQLStorage via Auth2faAdapter")
        except Exception as e:
            import traceback
            logger.error(traceback.format_exc())
            _stop([f"2FA initialization failed: {e}", _FIX_AND_RESTART], 1)

    def get_db_instance(self):
        return self.db_instance


# The full list is one command away.
_SHOWN_DIFFERENCES = 50
_INSTALL_PACKAGES = "Run: pip install -r server/requirements.txt"
_CHECK_SETTINGS = "Check the DB_* settings."
_FIX_AND_RESTART = "Fix the cause, then start the server again."


def _stop(lines, exit_code: int):
    _migration_log.error("\n".join(["The server does not start.", *lines]))
    raise SystemExit(exit_code)


def _next_try(exit_code: int) -> str:
    return _FIX_AND_RESTART if exit_code == db_target.EXIT_WRONG_TARGET \
        else "Start the server again when the database can be used."


def _why_stopped(judgement) -> list:
    """Why this database stops the start, and what a person can do about it."""
    from db_migration.legacy import explain
    from db_migration.state import State, Step

    lines = explain(judgement)
    hidden = len(judgement.differences) - _SHOWN_DIFFERENCES
    if hidden > 0:   # the first line is their count
        lines[1 + _SHOWN_DIFFERENCES:1 + len(judgement.differences)] = [
            f"  ... and {hidden} more. All of them: python db_migrate.py check"]
    if judgement.next_step(True) is not Step.STOP:
        lines.append("AUTO_MIGRATION=false applies nothing. Run: python db_migrate.py upgrade")
    elif judgement.state is State.NEWER:
        lines.append(f"Start the code that has version {judgement.version}, or set DB_ALLOWED_NEWER_REVISION="
                     f"{judgement.version} when the release notes allow it.")
    elif judgement.state in (State.SEVERAL_VERSIONS, State.UNKNOWN):
        lines.append("Check the DB_* settings, or restore a backup. The database was not changed.")
    elif judgement.state is State.UNREADABLE:
        lines.append(_next_try(judgement.exit_code))
    return [f"{judgement.target.describe()}: {judgement.state.value}", *lines]


# 🔹 Create singleton instance
import os


def _enable_sqlite_wal() -> None:
    """Put the runtime SQLite DB into WAL journal mode, once, at boot.

    `PRAGMA journal_mode = WAL` existed only in
    db/migrations/migrate.py — a standalone legacy script that builds
    flow_gate_new.db and is not on the boot path. The runtime DB was therefore
    still in rollback-journal mode, where a write transaction takes an EXCLUSIVE
    lock that blocks every concurrent READ. Under WAL, readers and a writer
    proceed together, which removes that amplifier.

    journal_mode is persisted in the database file itself, so applying it once
    per boot is sufficient and idempotent — unlike busy_timeout, which is
    per-connection (handled in db/connection.py).

    Best-effort by design: a failure here must never stop the server booting,
    since the previous journal mode remains perfectly functional.
    """
    if settings.DB_TYPE.value not in (DBType.SQLITE, DBType.SQLITE3, DBType.LOCAL):
        return
    path = (settings.DB_PATH or "").strip()
    if not path or not os.path.exists(path):
        return
    try:
        import sqlite3

        conn = sqlite3.connect(path, timeout=15)
        try:
            mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()
            logger.debug(f"✅ SQLite journal_mode={mode[0] if mode else '?'} ({path})")
        finally:
            conn.close()
    except Exception as e:
        logger.warning(f"⚠️ Could not enable SQLite WAL mode ({path}): {e}")


# During test runs, avoid initializing the full DB/migrator which may require
# resources not present in the test environment. Set environment variable
# `TESTING=1` to skip DB initialization.
if os.getenv("TESTING", "0") != "1":
    db = DatabaseSetting()
    # Maintain backward import compatibility
    tfa = db.tfa
    # After the start has created/updated the DB file.
    _enable_sqlite_wal()
else:
    class _DummyDB:
        def __init__(self):
            self.db_instance = None
            self.tfa = None

        def get_db_instance(self):
            return None

    db = _DummyDB()
    tfa = None

# 🔹 Functions used as dependency injections in FastAPI
def get_db_instance():
    return db.get_db_instance()

def get_sqloader_instance():
    return None
