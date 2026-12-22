"""config.Settings: how the server reads its settings from the environment and an ``.env`` file."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from config import DBBackend, DBType, Settings

SERVER = Path(__file__).resolve().parents[2]

REQUIRED = {"ALLOWED_ORIGIN": "http://localhost", "SECRET_KEY": "settings-test-secret-key-32-chars", "CONTEXT": "/flowgate",
            "DB_TYPE": "sqlite3"}
TUNED = ("ACCESS_TOKEN_EXPIRE_MINUTES", "DB_MAX_PARALLEL_QUERIES", "DB_POOL_MIN", "DB_POOL_MAX", "DB_SERVER_PROCESSES",
         "DB_RESERVED_CONNECTIONS", "DB_ACQUIRE_TIMEOUT", "DB_POOL_MAX_LIFETIME", "DB_POOL_MAX_IDLE", "RATE_LIMIT_DEFAULT",
         "RATE_LIMIT_LOGIN", "MAINTENANCE_MODE", "AUTO_MIGRATION", "FLOWGATE_PORT", "FLOWGATE_BIND_HOST",
         "FLOWGATE_WORKERS", "FLOWGATE_RELOAD", "FLOWGATE_INBOX_CONTENT_MAX", "FLOWGATE_AGENT_PEPPER_ID", "DB_LOG",
         "DB_BACKEND")


@pytest.fixture
def env(monkeypatch):
    """The four required values set and every tunable value absent; ``env(NAME=value)`` sets more."""
    for name in TUNED:
        monkeypatch.delenv(name, raising=False)
    for name, value in REQUIRED.items():
        monkeypatch.setenv(name, value)

    def set_values(**values):
        for name, value in values.items():
            monkeypatch.setenv(name, value)
    return set_values


def read(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_defaults_apply_when_only_the_required_values_are_set(env):
    settings = read()

    assert (settings.ACCESS_TOKEN_EXPIRE_MINUTES, settings.DB_POOL_MIN, settings.DB_POOL_MAX) == (30, 20, 24)
    assert (settings.DB_MAX_PARALLEL_QUERIES, settings.DB_SERVER_PROCESSES, settings.DB_RESERVED_CONNECTIONS) == (20, 3, 20)
    assert (settings.FLOWGATE_PORT, settings.FLOWGATE_BIND_HOST, settings.FLOWGATE_WORKERS) == (8089, "0.0.0.0", 1)
    assert (settings.RATE_LIMIT_DEFAULT, settings.RATE_LIMIT_LOGIN) == ("100/hour", "5/minute")
    assert settings.AUTO_MIGRATION is True
    assert settings.MAINTENANCE_MODE is False and settings.DB_LOG is False
    assert settings.DB_BACKEND is DBBackend.SQLOADER
    assert settings.FLOWGATE_AGENT_PEPPER_ID == "primary"
    assert settings.FLOWGATE_INBOX_CONTENT_MAX == 10485760


@pytest.mark.parametrize("missing", sorted(REQUIRED))
def test_missing_required_value_is_refused(env, monkeypatch, missing):
    monkeypatch.delenv(missing)

    with pytest.raises(ValidationError) as caught:
        read()

    assert missing in str(caught.value)


@pytest.mark.parametrize("raw,kind", [("sqlite", DBType.SQLITE), ("sqlite3", DBType.SQLITE3), ("local", DBType.LOCAL),
                                      ("mysql", DBType.MYSQL), ("postgres", DBType.POSTGRES)])
def test_database_type_is_read_as_its_enum(env, raw, kind):
    env(DB_TYPE=raw)

    assert read().DB_TYPE is kind


def test_unknown_database_type_is_refused(env):
    env(DB_TYPE="oracle")

    with pytest.raises(ValidationError):
        read()


@pytest.mark.parametrize("raw,backend", [("sqloader", DBBackend.SQLOADER), ("sqlalchemy", DBBackend.SQLALCHEMY)])
def test_database_backend_is_read_as_its_enum(env, raw, backend):
    env(DB_BACKEND=raw)

    assert read().DB_BACKEND is backend


@pytest.mark.parametrize("raw", ["SQLAlchemy", "SQLOADER", " sqlalchemy", "sqlite"])
def test_unknown_database_backend_is_refused_naming_the_key_and_the_values(env, raw):
    env(DB_BACKEND=raw)

    with pytest.raises(ValidationError) as caught:
        read()

    assert "DB_BACKEND" in str(caught.value)
    assert "'sqloader' or 'sqlalchemy'" in str(caught.value)


def test_sqlalchemy_backend_stops_the_start_before_a_database_is_opened(tmp_path):
    database = tmp_path / "flowgate.db"
    values = {**os.environ, **REQUIRED, "TESTING": "0", "DB_BACKEND": "sqlalchemy", "DB_PATH": str(database),
              "FLOWGATE_STORAGE_DIR": str(tmp_path), "FLOWGATE_STARTUP_ENV_FILE": str(tmp_path / "startup.env")}

    started = subprocess.run([sys.executable, "-c", "import config"], cwd=SERVER, env=values, capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=60)

    assert started.returncode == 1
    assert "DB_BACKEND=sqlalchemy is not connected to the server yet" in started.stderr
    assert not database.exists()


def test_values_from_the_environment_are_typed(env):
    env(DB_POOL_MAX="30", DB_ACQUIRE_TIMEOUT="2.5", AUTO_MIGRATION="false", FLOWGATE_PORT="9000", DB_POOL_MAX_IDLE="60")

    settings = read()

    assert (settings.DB_POOL_MAX, settings.DB_ACQUIRE_TIMEOUT, settings.AUTO_MIGRATION) == (30, 2.5, False)
    assert (settings.FLOWGATE_PORT, settings.DB_POOL_MAX_IDLE) == (9000, 60.0)


@pytest.mark.parametrize("name,default", [
    ("DB_MAX_PARALLEL_QUERIES", 20), ("DB_POOL_MIN", 20), ("DB_POOL_MAX", 24), ("DB_SERVER_PROCESSES", 3),
    ("DB_RESERVED_CONNECTIONS", 20), ("DB_ACQUIRE_TIMEOUT", 30.0), ("DB_POOL_MAX_LIFETIME", 1800.0),
    ("DB_POOL_MAX_IDLE", 300.0), ("FLOWGATE_INBOX_CONTENT_MAX", 10485760), ("DB_BACKEND", DBBackend.SQLOADER),
])
def test_blank_value_falls_back_to_the_default(env, name, default):
    env(**{name: "  "})

    assert getattr(read(), name) == default


@pytest.mark.parametrize("name", ["FLOWGATE_INBOX_CONTENT_MAX", "DB_POOL_MAX", "DB_ACQUIRE_TIMEOUT"])
def test_non_numeric_value_is_still_refused_naming_the_key(env, name):
    env(**{name: "lots"})

    with pytest.raises(ValidationError) as caught:
        read()

    assert name in str(caught.value)


def test_pool_smaller_than_the_parallel_query_limit_is_refused_naming_both_keys(env):
    env(DB_MAX_PARALLEL_QUERIES="20", DB_POOL_MIN="10", DB_POOL_MAX="12")

    with pytest.raises(ValidationError) as caught:
        read()

    assert "DB_POOL_MAX (12) must be >= DB_MAX_PARALLEL_QUERIES (20)" in str(caught.value)


def test_minimum_pool_above_the_maximum_is_refused(env):
    env(DB_MAX_PARALLEL_QUERIES="5", DB_POOL_MIN="30", DB_POOL_MAX="24")

    with pytest.raises(ValidationError) as caught:
        read()

    assert "DB_POOL_MIN (30) must be <= DB_POOL_MAX (24)" in str(caught.value)


def test_pool_equal_to_the_parallel_query_limit_is_accepted(env):
    env(DB_MAX_PARALLEL_QUERIES="24", DB_POOL_MIN="24", DB_POOL_MAX="24")

    assert read().DB_POOL_MAX == 24


def test_retired_terminal_value_does_not_block_start(env):
    assert read(TERMINAL_ENABLED="true").DB_TYPE is DBType.SQLITE3


def test_env_file_supplies_values_the_environment_lacks(env, monkeypatch, tmp_path):
    for name in REQUIRED:
        monkeypatch.delenv(name)
    env_file = tmp_path / ".env"
    env_file.write_text("ALLOWED_ORIGIN=https://a.example\nSECRET_KEY=file-secret-key-of-32-characters\n"
                        "CONTEXT=/fg\nDB_TYPE=postgres\nDB_POOL_MAX=40\n", encoding="utf-8")

    settings = Settings(_env_file=str(env_file))

    assert (settings.ALLOWED_ORIGIN, settings.CONTEXT, settings.DB_TYPE) == ("https://a.example", "/fg", DBType.POSTGRES)
    assert settings.DB_POOL_MAX == 40


def test_environment_wins_over_the_env_file(env, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("CONTEXT=/from-file\n", encoding="utf-8")

    assert Settings(_env_file=str(env_file)).CONTEXT == "/flowgate"


def test_env_file_key_the_settings_do_not_declare_is_refused(env, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("NOT_A_SETTING=1\n", encoding="utf-8")

    with pytest.raises(ValidationError):
        Settings(_env_file=str(env_file))
