"""The table the per-user retention setting lives in: the repository's SQL, the migration file that creates the
table and the constraints DB0004 put in the schema (and the defaults it deliberately did NOT put there)."""
from pathlib import Path

import pytest

from flowgate.account.settings.repository import user_ui_settings as store
from flowgate.account.settings.ui import service as uss
from testkit.seed import account_settings as settings_seed
from testkit.seed.account_settings import ROW_REFUSED

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "sql" / "migrations"
MIGRATION_NAME = "089_user_ui_settings.sql"
DIALECTS = ("sqlite", "mysql", "postgres")
FIELD = uss.RETENTION_FIELD


@pytest.fixture
def ui_settings_db(db_path):
    """``user_ui_settings`` of this test's SQLite copy with a bare user row (SQLite runs only)."""
    with settings_seed.ui_settings_table(db_path) as table:
        yield table


# ── the store's SQL ───────────────────────────────────────────────────────────

def test_reading_is_a_single_keyed_lookup(recorded_ui_settings_sql):
    store.get("u1")
    sql, params = recorded_ui_settings_sql.fetched[0]
    assert "WHERE user_ui_settings.user_id = ?" in sql
    assert params == ["u1"]
    assert recorded_ui_settings_sql.executed == []


def test_upsert_updates_the_sent_column_and_leaves_created_at_alone(recorded_ui_settings_sql):
    store.upsert("u1", columns={FIELD: -1}, unset_columns=uss.defaults(), updated_at="T")
    sql, params = recorded_ui_settings_sql.executed[0]
    set_clause = sql.split("DO UPDATE SET")[1]
    assert f"{FIELD} = excluded.{FIELD}" in set_clause
    assert "updated_at = excluded.updated_at" in set_clause
    # created_at in the SET list would reset "when this row first appeared" on every
    # save and leave the column meaning nothing.
    assert "created_at" not in set_clause
    assert params == ["u1", -1, "T", "T"]


def test_the_sql_stays_in_the_dialect_normal_form(recorded_ui_settings_sql):
    # `?` placeholders and `excluded.` are what db/dialect.py rewrites for MySQL and
    # passes through for PostgreSQL. Hand-written per-dialect SQL bypasses that.
    store.upsert("u1", columns={FIELD: 30}, unset_columns=uss.defaults(), updated_at="T")
    sql, _params = recorded_ui_settings_sql.executed[0]
    assert sql.count("?") == 4
    assert "ON CONFLICT (user_id) DO UPDATE SET" in sql
    assert "%s" not in sql


def test_an_empty_patch_never_reaches_the_table(recorded_ui_settings_sql):
    with pytest.raises(ValueError):
        store.upsert("u1", columns={}, unset_columns=uss.defaults(), updated_at="T")
    assert recorded_ui_settings_sql.executed == []


# ── the migration file ────────────────────────────────────────────────────────

def test_it_ships_for_every_dialect():
    # check_db_ready compares the DB_TYPE directory against the migrations table, so
    # a single-dialect migration leaves the other engines "ready" without the table.
    for dialect in DIALECTS:
        assert (MIGRATIONS_DIR / dialect / MIGRATION_NAME).is_file(), dialect


def test_it_only_adds():
    for dialect in DIALECTS:
        body = (MIGRATIONS_DIR / dialect / MIGRATION_NAME).read_text(encoding="utf-8")
        statements = "\n".join(
            line for line in body.splitlines() if not line.lstrip().startswith("--")
        )
        assert "ALTER TABLE" not in statements.upper()
        assert "DROP TABLE" not in statements.upper()
        assert "user_chat_settings" not in statements


def test_the_dialects_differ_only_where_DB0004_says_they_may():
    bodies = {
        d: (MIGRATIONS_DIR / d / MIGRATION_NAME).read_text(encoding="utf-8")
        for d in DIALECTS
    }
    assert "VARCHAR(191)" in bodies["mysql"]
    assert "VARCHAR(191)" not in bodies["sqlite"]
    assert "VARCHAR(191)" not in bodies["postgres"]
    assert "BEGIN;" in bodies["sqlite"]
    assert "BEGIN;" not in bodies["mysql"]
    assert "BEGIN;" not in bodies["postgres"]


# ── the table ─────────────────────────────────────────────────────────────────

def test_one_row_per_user(ui_settings_db):
    ui_settings_db.add()
    with pytest.raises(ROW_REFUSED):
        ui_settings_db.add()
    ui_settings_db.rollback()


@pytest.mark.parametrize("value", list(uss.RETENTION_DOMAIN_MINUTES))
def test_every_domain_member_is_accepted(ui_settings_db, value):
    ui_settings_db.add(**{FIELD: value})
    ui_settings_db.rollback()


@pytest.mark.parametrize("value", [45, -2, 29, 1441, 100_000])
def test_values_outside_the_domain_are_refused(ui_settings_db, value):
    with pytest.raises(ROW_REFUSED):
        ui_settings_db.add(**{FIELD: value})
    ui_settings_db.rollback()


def test_no_column_carries_a_default_and_none_is_nullable(ui_settings_db):
    # The one source of truth for the default is the service; a second copy in the
    # schema is a copy that eventually disagrees (DB0004 §0-2).
    columns = ui_settings_db.columns()
    assert columns, "user_ui_settings is missing"
    for column in columns:
        assert column["dflt_value"] is None, column["name"]
        assert column["notnull"] == 1, column["name"]


def test_the_primary_key_is_user_id_alone(ui_settings_db):
    keyed = [c["name"] for c in ui_settings_db.columns() if c["pk"]]
    assert keyed == ["user_id"]


def test_deleting_the_user_takes_the_settings_with_them(ui_settings_db):
    ui_settings_db.add()
    ui_settings_db.commit()
    ui_settings_db.delete_user()
    ui_settings_db.commit()
    assert ui_settings_db.count() == 0


def test_a_second_save_keeps_created_at_and_moves_updated_at(ui_settings_db):
    ui_settings_db.add(created_at="first", updated_at="first")
    ui_settings_db.save_again(-1, "second")
    row = ui_settings_db.row()
    assert row["created_at"] == "first"
    assert row["updated_at"] == "second"
    assert row[FIELD] == -1
    ui_settings_db.rollback()
