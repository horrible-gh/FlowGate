"""``auth2fa`` storing its records through the SQLAlchemy database object.

The storage tests run on the database ``FLOWGATE_TEST_DB`` names, in an empty scratch database of their own.
What differs between the releases of the package is read from the SQL files of the installed one.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import auth2fa
import pyotp
import pytest
import sqlalchemy as sa
from auth2fa import TwoFactorAuth
from sqlalchemy.dialects import sqlite

from flowgate.infra.db import dialect
from flowgate.infra.db.auth2fa_adapter import Auth2faAdapter
from testkit import db
from testkit.seed import migrations

SERVER = Path(__file__).resolve().parents[3]
RECORD = {"secret": "FIRSTSECRET", "enabled": False, "recovery_codes": ["A3F8K2M1", "B7D2N4P9"],
          "created_at": "2026-02-11T18:00:00"}
SQL_FILES = Path(auth2fa.__file__).parent / "sql" / "totp_auth"
NOT_INSTALLED = "auth2fa 0.2.0 is not installed"
needs_versions = pytest.mark.skipif(not (SQL_FILES / "has_version.sql").is_file(), reason=NOT_INSTALLED)
FIRST_RELEASE_TABLE = (
    "CREATE TABLE totp_auth (user_id VARCHAR(255) PRIMARY KEY, secret VARCHAR(255) NOT NULL, "
    "enabled BOOLEAN DEFAULT FALSE, recovery_codes TEXT, created_at TIMESTAMP NOT NULL, "
    "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
    "CREATE INDEX idx_totp_auth_enabled ON totp_auth(enabled)")
SECOND_RELEASE_COLUMNS = {"last_used_step": "BIGINT", "version": "VARCHAR(32)"}
RUN_WITHOUT_SQLOADER = """
import sys
sys.modules["sqloader"] = None
import pytest
code = pytest.main(sys.argv[1:])
raise SystemExit(code if sys.modules["sqloader"] is None else "sqloader was imported")
"""


@pytest.fixture
def database(tmp_path):
    kind = db.db_kind()
    with migrations.open_scratch(kind, tmp_path) as scratch:
        if kind == "sqlite":
            made = db.open_sqlite_backend(scratch.path, "sqlalchemy")
        else:
            server = db.ServerDatabase(kind, os.environ[db.DB_DSN_ENV[kind]])
            made = server.open_product_backend(scratch.database, "sqlalchemy")
        try:
            yield made
        finally:
            made.close()


def open_storage(database):
    return TwoFactorAuth(issuer="FlowGate", sq=Auth2faAdapter(database)).storage


def start_second_release(database):
    """What creating the storage of 0.2.0 does to an existing ``totp_auth``, also where 0.1.4 is installed."""
    if (SQL_FILES / "has_version.sql").is_file():
        open_storage(database)
        return
    database.execute(shipped("create_table")[0])
    for column, column_type in SECOND_RELEASE_COLUMNS.items():
        check = f"SELECT {column} FROM totp_auth WHERE 1 = 0"
        try:
            database.fetch_all(check)
            continue
        except Exception:
            pass
        try:
            database.execute(f"ALTER TABLE totp_auth ADD COLUMN {column} {column_type}")
        except Exception:
            database.fetch_all(check)


@pytest.fixture
def tfa(database):
    return TwoFactorAuth(issuer="FlowGate", sq=Auth2faAdapter(database))


def stored_rows(database) -> list[dict]:
    return [dict(row) for row in database.fetch_all("SELECT * FROM totp_auth ORDER BY user_id")]


@pytest.fixture
def old_row(database):
    """The only row of a table made by 0.1.4."""
    for statement in FIRST_RELEASE_TABLE:
        database.execute(statement)
    values = {"user_id": "user", "secret": "FIRSTSECRET", "enabled": True, "recovery_codes": '["A3F8K2M1"]',
              "created_at": "2026-02-11 18:00:00"}
    added = sa.insert(sa.table("totp_auth", *map(sa.column, values))).compile(dialect=sqlite.dialect())
    database.execute(dialect.translate(str(added), database.db_type), list(values.values()))
    [row] = stored_rows(database)
    return row


def shipped(name: str) -> list[str]:
    """The statements of a SQL file of the installed package, each on one line."""
    text = re.sub(r"(?m)^\s*--.*$", "", (SQL_FILES / f"{name}.sql").read_text(encoding="utf-8"))
    return [" ".join(statement.split()) for statement in text.split(";") if statement.strip()]


class RecordingDatabase:
    """Keeps the statements it is given; every query is answered with the empty result of pymysql."""

    def __init__(self, db_type):
        self.db_type = db_type
        self.sent = []

    def execute(self, sql, params=None):
        self.sent.append((" ".join(sql.split()), params))

    def fetch_all(self, sql, params=None):
        self.execute(sql, params)
        return ()


@pytest.fixture
def recorded():
    """``recorded(db_type)`` is the storage on a recording database and the list of what it sends from now on."""
    def build(db_type):
        recording = RecordingDatabase(db_type)
        storage = TwoFactorAuth(issuer="FlowGate", sq=Auth2faAdapter(recording)).storage
        recording.sent.clear()
        return storage, recording.sent

    return build


# ── storage on the database of the run ───────────────────────────────────────

def test_start_makes_the_empty_table_and_a_second_start_keeps_its_rows(database, tfa):
    assert database.fetch_one("SELECT COUNT(*) AS found FROM totp_auth") == {"found": 0}
    tfa.storage.save("user", RECORD)

    again = TwoFactorAuth(issuer="FlowGate", sq=Auth2faAdapter(database))

    assert again.storage.get("user")["secret"] == "FIRSTSECRET"


def test_saved_record_is_read_back(tfa):
    tfa.storage.save("user", RECORD)

    found = tfa.storage.get("user")

    found["created_at"] = str(found["created_at"]).replace(" ", "T")
    assert {name: found[name] for name in RECORD} == RECORD
    assert tfa.storage.exists("user") is True


def test_user_without_a_record_is_not_found(tfa):
    tfa.storage.save("user", RECORD)

    assert tfa.storage.get("other") is None and tfa.storage.exists("other") is False


def test_saving_a_user_again_replaces_the_record_of_that_user_only(database, tfa):
    tfa.storage.save("user", RECORD)
    tfa.storage.save("other", RECORD)

    tfa.storage.save("user", {**RECORD, "secret": "SECONDSECRET", "enabled": True, "recovery_codes": []})

    changed, kept = tfa.storage.get("user"), tfa.storage.get("other")
    assert (changed["secret"], changed["enabled"], changed["recovery_codes"]) == ("SECONDSECRET", True, [])
    assert (kept["secret"], kept["enabled"]) == ("FIRSTSECRET", False)
    assert database.fetch_one("SELECT COUNT(*) AS found FROM totp_auth") == {"found": 2}


def test_deleting_a_user_removes_the_record_of_that_user_only(tfa):
    tfa.storage.save("user", RECORD)
    tfa.storage.save("other", RECORD)

    tfa.storage.delete("user")

    assert tfa.storage.get("user") is None and tfa.storage.exists("other") is True


def test_values_that_look_like_placeholders_are_stored_as_they_are(tfa):
    odd = ":secret ? %s %(secret)s 'quoted'; --"

    tfa.storage.save(odd, {**RECORD, "secret": odd})

    assert tfa.storage.get(odd)["secret"] == odd


def test_set_up_activate_verify_and_disable(tfa):
    made = tfa.setup("user")

    assert tfa.is_enabled("user") is False
    assert tfa.activate("user", pyotp.TOTP(made["secret"]).now()) is True
    assert tfa.is_enabled("user") is True
    assert tfa.verify("user", made["recovery_codes"][0]) is True
    assert tfa.storage.get("user")["recovery_codes"] == made["recovery_codes"][1:]
    tfa.disable("user")
    assert tfa.storage.exists("user") is False


# ── a table made by 0.1.4 ────────────────────────────────────────────────────

def test_old_table_opened_twice_gets_only_the_columns_of_the_package_and_keeps_its_row(database, old_row):
    added = {path.stem.removeprefix("add_"): None for path in SQL_FILES.glob("add_*.sql")}

    opened = []
    for _ in range(2):
        assert open_storage(database).get("user")["recovery_codes"] == ["A3F8K2M1"]
        opened.append(stored_rows(database))

    assert opened == [[{**old_row, **added}]] * 2


def test_query_of_a_missing_column_does_not_disturb_the_next_statements(database, tfa):
    with pytest.raises(Exception, match="missing_one"):
        database.fetch_all("SELECT missing_one FROM totp_auth WHERE 1 = 0")

    database.execute("ALTER TABLE totp_auth ADD COLUMN missing_one BIGINT")
    tfa.storage.save("user", RECORD)

    assert [row["missing_one"] for row in stored_rows(database)] == [None]


@needs_versions
def test_row_of_an_old_table_is_saved_with_a_version(database, old_row):
    storage = open_storage(database)
    seen = storage.get("user")

    assert set(stored_rows(database)[0]) - set(old_row) == {"last_used_step", "version"}
    assert seen["version"] is None
    assert storage.compare_and_save("user", seen, {**seen, "last_used_step": 59012345}) is True
    saved = storage.get("user")
    assert (saved["secret"], saved["last_used_step"]) == ("FIRSTSECRET", 59012345) and saved["version"]


# ── a totp_auth that is not the table of the package ─────────────────────────

def test_start_of_0_2_0_passes_on_a_table_with_the_key_only_and_saving_fails(database):
    database.execute("CREATE TABLE totp_auth (user_id VARCHAR(191))")

    for _ in range(2):
        start_second_release(database)

    assert list(database.fetch_all(f"SELECT user_id, {', '.join(SECOND_RELEASE_COLUMNS)} FROM totp_auth")) == []
    with pytest.raises(Exception, match="secret"):
        Auth2faAdapter(database).execute("totp_auth/insert", **{
            **RECORD, "user_id": "other", "recovery_codes": "[]", "last_used_step": None, "version": "1"})


@pytest.mark.parametrize("start", [open_storage, start_second_release])
def test_start_passes_without_the_secret_column_in_every_release(database, start):
    database.execute("CREATE TABLE totp_auth (user_id VARCHAR(191), enabled INTEGER)")

    start(database)

    with pytest.raises(Exception, match="secret"):
        database.fetch_all("SELECT secret FROM totp_auth")


@pytest.mark.parametrize("start", [open_storage, start_second_release])
def test_start_fails_in_every_release_where_the_table_is_a_view(database, start):
    database.execute("CREATE VIEW totp_auth AS SELECT 'user' AS user_id")

    with pytest.raises(Exception, match="views may not be indexed|totp_auth|last_used_step"):
        start(database)

    assert stored_rows(database) == [{"user_id": "user"}]


def test_server_does_not_start_where_the_table_is_a_view(tmp_path):
    path = tmp_path / "view.db"
    settings = {"ALLOWED_ORIGIN": "http://localhost", "SECRET_KEY": "start-test-secret-key-of-32-chars",
                "CONTEXT": "/flowgate", "TESTING": "0", "AUTO_MIGRATION": "true", "DB_ALLOWED_NEWER_REVISION": "",
                "FLOWGATE_STORAGE_DIR": str(tmp_path), "FLOWGATE_STARTUP_ENV_FILE": str(tmp_path / "startup.env"),
                "DB_TYPE": "sqlite3", "DB_PATH": str(path), "PYTHONIOENCODING": "utf-8"}

    def start():
        return subprocess.run([sys.executable, "-c", "import config"], cwd=SERVER, env={**os.environ, **settings},
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=50)

    started = start()
    assert started.returncode == 0, started.stdout[-2000:] + started.stderr[-2000:]
    scratch = migrations.Scratch("sqlite", path=path)
    scratch.execute("DROP TABLE totp_auth")
    scratch.execute("CREATE VIEW totp_auth AS SELECT 'user' AS user_id")
    scratch.close()

    stopped = start()

    assert stopped.returncode == 1, stopped.stdout[-2000:] + stopped.stderr[-2000:]
    assert "2FA initialization failed: " in stopped.stdout


# ── saving only what was read ────────────────────────────────────────────────

@needs_versions
def test_row_changed_in_the_meantime_is_not_overwritten(tfa):
    tfa.storage.save("user", RECORD)
    seen = tfa.storage.get("user")
    tfa.storage.save("user", {**RECORD, "secret": "SECONDSECRET"})
    between = tfa.storage.get("user")

    assert tfa.storage.compare_and_save("user", seen, {**RECORD, "secret": "THIRDSECRET"}) is False
    assert tfa.storage.get("user") == between and between["secret"] == "SECONDSECRET"

    assert tfa.storage.compare_and_save("user", between, {**RECORD, "secret": "THIRDSECRET"}) is True
    assert tfa.storage.get("user")["secret"] == "THIRDSECRET"


@needs_versions
def test_row_expected_to_be_new_is_saved_once(tfa):
    assert tfa.storage.compare_and_save("user", None, RECORD) is True
    first = tfa.storage.get("user")

    assert tfa.storage.compare_and_save("user", None, {**RECORD, "secret": "SECONDSECRET"}) is False
    assert tfa.storage.get("user") == first and first["secret"] == "FIRSTSECRET"


# ── statements per database ──────────────────────────────────────────────────

@pytest.mark.parametrize("db_type,mark", [(dialect.SQLITE, "?"), (dialect.POSTGRESQL, "%s"), (dialect.MYSQL, "%s")])
def test_query_and_delete_take_the_placeholder_of_the_database(recorded, db_type, mark):
    storage, sent = recorded(db_type)

    assert storage.get("user") is None and storage.exists("user") is False
    storage.delete("user")

    query = (f"SELECT * FROM totp_auth WHERE user_id = {mark}", ["user"])
    assert sent == [query, query, (f"DELETE FROM totp_auth WHERE user_id = {mark}", ["user"])]


@pytest.mark.parametrize("db_type,mark,on_equal_key,new_value", [
    (dialect.SQLITE, "?", "ON CONFLICT (user_id) DO UPDATE SET", "EXCLUDED.{}"),
    (dialect.POSTGRESQL, "%s", "ON CONFLICT (user_id) DO UPDATE SET", "EXCLUDED.{}"),
    (dialect.MYSQL, "%s", "ON DUPLICATE KEY UPDATE", "VALUES({})")])
def test_save_updates_an_equal_key_in_the_way_of_the_database(recorded, db_type, mark, on_equal_key, new_value):
    [insert] = shipped("insert")
    columns = re.search(r"totp_auth \((.+?)\) VALUES", insert)[1].split(", ")
    replaced = ", ".join(f"{name} = {new_value.format(name)}" for name in re.findall(r"(\w+) = EXCLUDED\.", insert))
    storage, sent = recorded(db_type)

    storage.save("user", RECORD)

    [(sql, params)] = sent
    marks = ", ".join([mark] * len(columns))
    assert sql.endswith(f" totp_auth ({', '.join(columns)}) VALUES ({marks}) {on_equal_key} {replaced}")
    values = dict(zip(columns, params, strict=True))
    assert {name: values[name] for name in ("user_id", *RECORD)} == {
        **RECORD, "user_id": "user", "recovery_codes": '["A3F8K2M1", "B7D2N4P9"]'}


@pytest.mark.parametrize("db_type", [dialect.SQLITE, dialect.POSTGRESQL, dialect.MYSQL])
def test_table_file_is_sent_one_statement_at_a_time_without_values(db_type):
    recording = RecordingDatabase(db_type)

    assert Auth2faAdapter(recording).execute("totp_auth/create_table") == []

    assert recording.sent == [(statement, []) for statement in shipped("create_table")]
    assert recording.sent[0][0].startswith("CREATE TABLE IF NOT EXISTS totp_auth (")


@pytest.mark.parametrize("db_type", [None, 0, 4, "sqlite"])
def test_unknown_database_kind_is_refused_before_any_statement(db_type):
    recording = RecordingDatabase(db_type)

    with pytest.raises(ValueError, match="unknown database kind"):
        Auth2faAdapter(recording)
    assert recording.sent == []


# ── without sqloader ─────────────────────────────────────────────────────────

def test_other_tests_of_this_file_pass_where_sqloader_cannot_be_imported():
    selected = "not sqloader_cannot_be_imported"

    child = subprocess.run([sys.executable, "-c", RUN_WITHOUT_SQLOADER, "-q", "-rs", "-p", "no:cacheprovider",
                            "-k", selected, str(Path(__file__).resolve())], cwd=SERVER, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=100)

    print(child.stdout, child.stderr)
    assert child.returncode == 0
    skipped = [line for line in child.stdout.splitlines() if line.startswith("SKIPPED")]
    assert " passed" in child.stdout and [line for line in skipped if NOT_INSTALLED not in line] == []
