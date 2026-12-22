"""Which database an installation uses: the connection settings, and the check of the connected schema.

The server start, the readiness check and the install tools all take their target from here, so the same
settings always mean the same database. Never import ``config`` here (importing it runs the migrations) nor
``flowgate`` (its database package loads every repository).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

import startup_env

SQLITE = "sqlite"
MYSQL = "mysql"
POSTGRES = "postgres"
_KINDS = {"": SQLITE, "sqlite": SQLITE, "sqlite3": SQLITE, "local": SQLITE, "mysql": MYSQL, "mariadb": MYSQL,
          "postgres": POSTGRES, "postgresql": POSTGRES}
_DEFAULT_PORTS = {MYSQL: 3306, POSTGRES: 5432}
_DEFAULT_FILE = "flowgate.db"
_SETTINGS = ("DB_TYPE", "DB_PATH", "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_DATABASE", "DB_SCHEMA")
# The tables that show in which schema an installation keeps its data.
_MARKER_TABLES = ("alembic_version", "migrations", "documents")
# EX_CONFIG of sysexits.h; os.EX_CONFIG does not exist on Windows.
EXIT_WRONG_TARGET = 78
# What .env said before the start settings replaced something in the environment, by folder.
_read_before_start_settings: dict[str, dict[str, "str | None"]] = {}


class BootstrapDBError(RuntimeError):
    """Raised for a misconfigured or unreachable database."""


class WrongTargetError(BootstrapDBError):
    """The settings and the database they lead to disagree; waiting does not change that."""


@dataclass(frozen=True)
class Target:
    kind: str
    path: str = ""
    host: str = ""
    port: int = 0
    user: str = ""
    password: str = field(default="", repr=False)
    database: str = ""
    schema: str = ""

    def describe(self) -> str:
        """One line without the user and the password."""
        if self.kind == SQLITE:
            return f"sqlite:{os.path.realpath(self.path)}"
        text = f"{self.kind}:{self.host or '(driver default)'}:{self.port}/{self.database}"
        return f"{text} schema={self.schema}" if self.schema else text


def database_values(source: Mapping[str, Any]) -> dict[str, str]:
    """The ``DB_*`` values of ``source`` in any letter case, as pydantic accepts them.

    The upper-case spelling wins over the others wherever it stands: a process that loaded ``.env`` into its
    environment no longer knows which of two spellings came from the file.
    """
    return {name.upper(): source[name] for name in sorted(source, reverse=True)
            if name.upper() in _SETTINGS and source[name] is not None}


def _read_env_file(base_dir: str) -> dict[str, "str | None"]:
    # ${NAME} means the environment first, as for load_dotenv() in stg.py; dotenv_values() prefers the file.
    from dotenv.main import DotEnv

    return DotEnv(os.path.join(base_dir, ".env"), encoding="utf-8", override=False).dict()


def apply_start_settings(base_dir: str) -> None:
    """``startup_env.apply()`` for a process that did not load ``<base_dir>/.env`` before it, as ``stg.py`` does.

    ``${NAME}`` in that file means the environment without the saved start settings, so it is read first.
    """
    from_file, before = _read_env_file(base_dir), dict(os.environ)
    startup_env.apply()
    if dict(os.environ) != before:
        _read_before_start_settings[os.path.realpath(base_dir)] = from_file


def read_settings(base_dir: str) -> dict[str, str]:
    """The ``DB_*`` values in force: the saved start settings, then the environment, then ``<base_dir>/.env``.

    A value that is present but blank still hides the ones after it.
    """
    apply_start_settings(base_dir)
    from_file = _read_before_start_settings.get(os.path.realpath(base_dir))
    return database_values({**(_read_env_file(base_dir) if from_file is None else from_file), **os.environ})


def resolve_kind(raw: str) -> str:
    """Collapse the spellings of ``DB_TYPE`` to sqlite / mysql / postgres."""
    value = raw.strip().lower()
    if value not in _KINDS:
        raise BootstrapDBError(f"Unsupported DB_TYPE={value!r} (expected sqlite3, mysql, or postgres).")
    return _KINDS[value]


def resolve(values: Mapping[str, Any], base_dir: str, *, db_type: "str | None" = None,
            path: "str | None" = None) -> Target:
    """The target ``values`` name; ``db_type`` and ``path`` (command arguments) win over them. Nothing is opened."""
    given = database_values(values)

    def text(name: str) -> str:
        return given.get(name, "").strip()

    kind = resolve_kind(text("DB_TYPE") if db_type is None else db_type)
    if kind == SQLITE:
        return Target(kind, path=os.path.join(base_dir, path or text("DB_PATH") or _DEFAULT_FILE))
    port = text("DB_PORT")
    try:
        number = int(port or 0)
    except ValueError:
        raise BootstrapDBError(f"DB_PORT={port!r} is not an integer.") from None
    # PyMySQL's own default is written out; libpq's depends on PGHOST and on how it was built.
    return Target(kind, host=text("DB_HOST") or ("localhost" if kind == MYSQL else ""),
                  port=number or _DEFAULT_PORTS[kind], user=text("DB_USER"), password=given.get("DB_PASSWORD", ""),
                  database=text("DB_DATABASE"), schema=text("DB_SCHEMA"))


def check_start_folder(values: Mapping[str, Any], target: Target) -> None:
    """Refuse a start from a folder that holds a file of the same name as the relative ``DB_PATH``.

    The path used to be taken from that folder, so the file may be the database in use until now.
    """
    if target.kind != SQLITE:
        return
    configured = database_values(values).get("DB_PATH", "").strip() or _DEFAULT_FILE
    here = os.path.realpath(configured)
    if not os.path.isabs(configured) and os.path.exists(here) and here != os.path.realpath(target.path):
        raise WrongTargetError(f"DB_PATH={configured} means {os.path.realpath(target.path)}, but {here} exists too. "
                               "Set DB_PATH to the absolute path of the database to use.")


def search_path_option(schema: str) -> str:
    """``schema`` as the value of ``-c search_path=`` in the connection options.

    PostgreSQL turns an unquoted name into lower case and splits the options at blanks.
    """
    quoted = '"' + schema.replace('"', '""') + '"'
    return re.sub(r"([\\\s])", r"\\\1", quoted)


def check_schema(conn: Any, target: Target) -> Target:
    """``target`` as a new DB-API connection sees it, with the real schema and server. Only reads.

    Raises ``WrongTargetError`` when the connection is not in ``DB_SCHEMA``, or when the tables it finds
    are not in the schema it would create new ones in. Only PostgreSQL has schemas to check.
    """
    if target.kind != POSTGRES:
        return target
    cursor = conn.cursor()
    cursor.execute("SELECT current_schema()")
    schema = cursor.fetchone()[0]
    cursor.execute(
        "SELECT c.relname, n.nspname FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relname IN (%s, %s, %s) AND c.relkind IN ('r', 'p', 'v', 'm', 'f') "
        "AND pg_catalog.pg_table_is_visible(c.oid) AND n.nspname IS DISTINCT FROM current_schema() ORDER BY c.relname",
        _MARKER_TABLES)
    elsewhere = cursor.fetchall()
    cursor.close()
    conn.rollback()

    advice = "Change the default search_path of the database account"
    if schema is None:
        raise WrongTargetError(f"The database account has no usable schema in its search_path. {advice}.")
    if target.schema and target.schema != schema:
        raise WrongTargetError(f"DB_SCHEMA={target.schema}, but the connection is in schema {schema}. "
                               f"DB_SCHEMA does not switch the schema. {advice}, or correct DB_SCHEMA.")
    if elsewhere:
        found = ", ".join(f"{namespace}.{table}" for table, namespace in elsewhere)
        raise WrongTargetError(f"The connection is in schema {schema}, but it finds {found}. {advice}.")
    info = getattr(conn, "info", None)
    return replace(target, schema=schema, host=target.host or getattr(info, "host", None) or "")
