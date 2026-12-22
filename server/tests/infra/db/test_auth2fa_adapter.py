"""``auth2fa`` storing its records through the SQLAlchemy database object.

The storage tests run on the database ``FLOWGATE_TEST_DB`` names, in an empty scratch database of their own.
"""
import os
import subprocess
import sys
from pathlib import Path

import pyotp
import pytest
from auth2fa import TwoFactorAuth

from flowgate.infra.db import dialect
from flowgate.infra.db.auth2fa_adapter import Auth2faAdapter
from testkit import db
from testkit.seed import migrations

SERVER = Path(__file__).resolve().parents[3]
RECORD = {"secret": "FIRSTSECRET", "enabled": False, "recovery_codes": ["A3F8K2M1", "B7D2N4P9"],
          "created_at": "2026-02-11T18:00:00"}
COLUMNS = "totp_auth (user_id, secret, enabled, recovery_codes, created_at)"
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


@pytest.fixture
def tfa(database):
    return TwoFactorAuth(issuer="FlowGate", sq=Auth2faAdapter(database))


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

    assert {**found, "created_at": str(found["created_at"]).replace(" ", "T")} == RECORD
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


# ── statements per database ──────────────────────────────────────────────────

@pytest.mark.parametrize("db_type,mark", [(dialect.SQLITE, "?"), (dialect.POSTGRESQL, "%s"), (dialect.MYSQL, "%s")])
def test_query_and_delete_take_the_placeholder_of_the_database(recorded, db_type, mark):
    storage, sent = recorded(db_type)

    assert storage.get("user") is None and storage.exists("user") is False
    storage.delete("user")

    query = (f"SELECT * FROM totp_auth WHERE user_id = {mark}", ["user"])
    assert sent == [query, query, (f"DELETE FROM totp_auth WHERE user_id = {mark}", ["user"])]


@pytest.mark.parametrize("db_type,values,on_equal_key", [
    (dialect.SQLITE, "?, ?, ?, ?, ?", "ON CONFLICT (user_id) DO UPDATE SET secret = EXCLUDED.secret, "
     "enabled = EXCLUDED.enabled, recovery_codes = EXCLUDED.recovery_codes"),
    (dialect.POSTGRESQL, "%s, %s, %s, %s, %s", "ON CONFLICT (user_id) DO UPDATE SET secret = EXCLUDED.secret, "
     "enabled = EXCLUDED.enabled, recovery_codes = EXCLUDED.recovery_codes"),
    (dialect.MYSQL, "%s, %s, %s, %s, %s", "ON DUPLICATE KEY UPDATE secret = VALUES(secret), "
     "enabled = VALUES(enabled), recovery_codes = VALUES(recovery_codes)")])
def test_save_updates_an_equal_key_in_the_way_of_the_database(recorded, db_type, values, on_equal_key):
    storage, sent = recorded(db_type)

    storage.save("user", RECORD)

    [(sql, params)] = sent
    assert sql.endswith(f" {COLUMNS} VALUES ({values}) {on_equal_key}")
    assert params == ["user", "FIRSTSECRET", False, '["A3F8K2M1", "B7D2N4P9"]', "2026-02-11T18:00:00"]


@pytest.mark.parametrize("db_type", [dialect.SQLITE, dialect.POSTGRESQL, dialect.MYSQL])
def test_table_and_index_are_two_statements_without_values(db_type):
    recording = RecordingDatabase(db_type)

    assert Auth2faAdapter(recording).execute("totp_auth/create_table") == []

    (table, no_values), index = recording.sent
    assert table.startswith("CREATE TABLE IF NOT EXISTS totp_auth (") and no_values == []
    assert index == ("CREATE INDEX IF NOT EXISTS idx_totp_auth_enabled ON totp_auth(enabled)", [])


@pytest.mark.parametrize("db_type", [None, 0, 4, "sqlite"])
def test_unknown_database_kind_is_refused_before_any_statement(db_type):
    recording = RecordingDatabase(db_type)

    with pytest.raises(ValueError, match="unknown database kind"):
        Auth2faAdapter(recording)
    assert recording.sent == []


# ── without sqloader ─────────────────────────────────────────────────────────

def test_other_tests_of_this_file_pass_where_sqloader_cannot_be_imported():
    selected = "not sqloader_cannot_be_imported"

    child = subprocess.run([sys.executable, "-c", RUN_WITHOUT_SQLOADER, "-q", "-p", "no:cacheprovider", "-k", selected,
                            str(Path(__file__).resolve())], cwd=SERVER, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=100)

    print(child.stdout, child.stderr)
    assert child.returncode == 0
    assert " passed" in child.stdout and " skipped" not in child.stdout
