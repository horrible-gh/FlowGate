"""The SQLAlchemy database object: results, row counts, driver errors, transactions and pool sizes.

SQLite runs every test. A database object built with another ``db_type`` on a SQLite engine checks the
rules that do not depend on the server, and a pool is inspected without connecting.
"""
import logging
import sqlite3
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool, QueuePool

from flowgate.infra.db import connection, dialect, resilience, sqlalchemy_db
from testkit.seed import infra_db

INSERT = infra_db.ENGINE_INSERT
SELECT = "SELECT id, label FROM engine_rows ORDER BY id"


class PymysqlLikeCursor(sqlite3.Cursor):
    """Adds the column list the module reads from a pymysql cursor and its empty tuple for a result without rows."""

    def fetchall(self):
        return super().fetchall() or ()

    @property
    def _result(self):
        return SimpleNamespace(fields=[SimpleNamespace(name=column[0], table_name="engine_rows")
                                       for column in self.description])


class PymysqlLikeConnection(sqlite3.Connection):
    def cursor(self, factory=PymysqlLikeCursor):
        return super().cursor(factory)


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "engine.db")


@pytest.fixture
def database(path):
    made = sqlalchemy_db.create_database("sqlite3", path=path)
    made.execute(infra_db.ENGINE_TABLE)
    made.execute(infra_db.ENGINE_CHILD_TABLE)
    yield made
    made.close()


@pytest.fixture
def on_engine(database, path):
    """``on_engine(db_type, **limits)`` is a second database object on the same file, with a pool of one."""
    opened = []

    def build(db_type=dialect.SQLITE, *, timeout=0.05, max_idle=None, **limits):
        factory = PymysqlLikeConnection if db_type == dialect.MYSQL else sqlite3.Connection
        engine = create_engine(f"sqlite+pysqlite:///{path}", poolclass=QueuePool, pool_size=1, max_overflow=0,
                               pool_timeout=timeout, connect_args={"check_same_thread": False, "factory": factory},
                               execution_options={"preserve_rowcount": True})
        sqlalchemy_db.check_reused_connections(engine, max_idle)
        made = sqlalchemy_db.SQLAlchemyDatabase(engine, db_type, **{"max_parallel_queries": 5, **limits})
        opened.append(made)
        return made

    yield build
    for made in opened:
        made.close()


def chain(error: BaseException) -> list[str]:
    names = []
    while error is not None:
        names.append(type(error).__module__.split(".")[0])
        error = error.__cause__ or error.__context__
    return names


# ── results ──────────────────────────────────────────────────────────────────

def test_rows_are_plain_dicts_in_column_order_with_driver_values(database):
    database.execute(INSERT, [1, "one"])
    database.execute(INSERT, (2, "two"))

    rows = database.fetch_all("SELECT label, id, NULL AS missing, 1.5 AS part, x'00ff' AS raw "
                              "FROM engine_rows ORDER BY id")

    assert rows == [{"label": "one", "id": 1, "missing": None, "part": 1.5, "raw": b"\x00\xff"},
                    {"label": "two", "id": 2, "missing": None, "part": 1.5, "raw": b"\x00\xff"}]
    assert type(rows[0]) is dict and list(rows[0]) == ["label", "id", "missing", "part", "raw"]
    assert database.fetch_one(SELECT) == {"id": 1, "label": "one"}
    assert database.fetch_one("SELECT id FROM engine_rows WHERE id = ?", [9]) is None
    assert database.fetch_all("SELECT id FROM engine_rows WHERE id = ?", [9]) == []


@pytest.mark.parametrize("db_type,expected", [
    (dialect.SQLITE, {"a": 1, "A": 1, "b.c": 3}), (dialect.POSTGRESQL, {"a": 4, "A": 2, "b.c": 3})])
def test_equal_column_names_follow_the_rule_of_the_database(on_engine, db_type, expected):
    row = on_engine(db_type).fetch_one('SELECT 1 AS a, 2 AS "A", 3 AS "b.c", 4 AS a')

    assert row == expected


def test_reading_a_statement_without_rows_is_empty_on_sqlite_and_a_driver_error_on_postgresql(database, on_engine):
    assert database.fetch_one("PRAGMA foreign_keys = ON") is None
    assert database.fetch_all("PRAGMA foreign_keys = ON") == []
    with pytest.raises(sqlite3.ProgrammingError, match="no results to fetch"):
        on_engine(dialect.POSTGRESQL).fetch_all("PRAGMA foreign_keys = ON")


@pytest.mark.parametrize("db_type", [dialect.SQLITE, dialect.POSTGRESQL, dialect.MYSQL])
def test_result_set_without_rows_is_an_empty_list_on_every_database(on_engine, db_type):
    store = connection.FlowGateStore()
    store._db = on_engine(db_type)
    nothing = "SELECT id FROM engine_rows"

    assert store._db.fetch_all(nothing) == [] and store._fetch_all(nothing) == []
    with store.transaction():
        assert store._fetch_all(nothing) == []
    with store._db.begin_transaction() as transaction:
        transaction.execute(nothing)
        assert transaction.fetchone() is None
        assert transaction.fetchall() == [] and transaction.fetchall() == []


def test_mysql_returns_a_list_whatever_was_read_before(on_engine):
    mysql = on_engine(dialect.MYSQL)
    mysql.execute(INSERT, [1, "one"])

    with mysql.begin_transaction() as transaction:
        transaction.execute(SELECT)
        assert transaction.fetchall() == [{"id": 1, "label": "one"}] and transaction.fetchall() == []
        transaction.execute(SELECT)
        assert transaction.fetchone() == {"id": 1, "label": "one"} and transaction.fetchall() == []
        transaction.execute("SELECT id FROM engine_rows WHERE id = 9")
        assert transaction.fetchall() == []
    assert mysql.fetch_all("PRAGMA foreign_keys = ON") == []


def test_parameters_that_are_not_positional_are_refused(database):
    for params in ({"id": 1}, "1", 1):
        with pytest.raises(TypeError, match="list or a tuple"):
            database.fetch_one("SELECT ? AS id", params)


def test_transaction_reads_one_result_after_another(database):
    with database.begin_transaction() as transaction:
        for number, label in enumerate(("one", "two", "three")):
            transaction.execute(INSERT, [number, label])
        transaction.execute(SELECT)
        assert transaction.fetchone() == {"id": 0, "label": "one"}
        assert transaction.fetchall() == [{"id": 1, "label": "two"}, {"id": 2, "label": "three"}]
        assert transaction.fetchone() is None
        transaction.execute(SELECT)
        transaction.execute("SELECT count(*) AS n FROM engine_rows")
        assert transaction.fetchall() == [{"n": 3}]


def test_row_counts_of_writes_are_the_matched_rows(database):
    with database.begin_transaction() as transaction:
        assert transaction.execute(INSERT, [1, "one"]).rowcount == 1
        assert transaction.execute(INSERT, [2, "two"]).rowcount == 1
        assert transaction.execute("UPDATE engine_rows SET label = 'same'").rowcount == 2
        assert transaction.execute("UPDATE engine_rows SET label = 'same'").rowcount == 2
        assert transaction.cursor.rowcount == 2
        assert transaction.execute("UPDATE engine_rows SET label = 'x' WHERE id = ?", [9]).rowcount == 0
        assert transaction.execute("DELETE FROM engine_rows WHERE id = ?", [1]).rowcount == 1
        assert transaction.execute(SELECT).rowcount == -1


def test_store_runs_on_the_database_object(database):
    store = connection.FlowGateStore()
    store._db = database

    assert store.dialect == dialect.SQLITE
    store._execute(INSERT, [1, "one"])
    assert store._execute_affected("UPDATE engine_rows SET label = ? WHERE id = ?", ["changed", 1]) == 1
    with store.transaction():
        assert store._fetch_one("PRAGMA foreign_keys") == {"foreign_keys": 1}
        assert store.insert_isolated(INSERT, [2, "two"], "sp_two") is True
        assert store.insert_isolated(INSERT, [2, "again"], "sp_two") is False
    assert store._fetch_all(SELECT) == [{"id": 1, "label": "changed"}, {"id": 2, "label": "two"}]


# ── errors ───────────────────────────────────────────────────────────────────

def test_driver_error_comes_back_without_a_sqlalchemy_error_in_its_chain(database):
    database.execute(INSERT, [1, "one"])

    with pytest.raises(sqlite3.IntegrityError) as outside:
        database.execute(INSERT, [1, "again"])
    with pytest.raises(sqlite3.IntegrityError) as inside:
        with database.begin_transaction() as transaction:
            transaction.execute(INSERT, [1, "again"])

    for caught in (outside, inside):
        assert chain(caught.value) == ["sqlite3"]
        assert connection.is_unique_violation(caught.value) is True
        assert resilience.unavailable(caught.value) is False


def test_database_that_cannot_be_opened_is_the_driver_error_answered_with_503(tmp_path):
    missing = sqlalchemy_db.create_database("sqlite", path=str(tmp_path / "absent" / "engine.db"))

    with pytest.raises(sqlite3.OperationalError) as caught:
        missing.fetch_one("SELECT 1 AS one")

    assert chain(caught.value) == ["sqlite3"]
    assert resilience.unavailable(caught.value) is True


def test_use_after_the_transaction_ended_is_a_driver_interface_error(database):
    with database.begin_transaction() as transaction:
        transaction.execute(SELECT)

    with pytest.raises(sqlite3.InterfaceError) as caught:
        transaction.execute(SELECT)

    assert chain(caught.value) == ["sqlite3"]


def test_failed_statement_is_logged_with_its_sql_and_without_its_values(database, caplog):
    database.execute(INSERT, [1, "one"])

    with caplog.at_level(logging.WARNING, logger=sqlalchemy_db.__name__), pytest.raises(sqlite3.IntegrityError):
        database.execute(INSERT, [1, "private value"])

    assert "type=IntegrityError" in caplog.text and INSERT in caplog.text
    assert "private value" not in caplog.text


# ── commit and rollback ──────────────────────────────────────────────────────

def test_write_outside_a_transaction_is_committed_at_once(database, path):
    database.execute(INSERT, [1, "one"])
    database.execute(INSERT + " RETURNING id", [2, "two"])

    assert not hasattr(database, "commit")
    assert sqlalchemy_db.create_database("local", path=path).fetch_all("SELECT id FROM engine_rows ORDER BY id") == [
        {"id": 1}, {"id": 2}]


def test_transaction_commits_at_its_end_and_not_before(database):
    with database.begin_transaction() as transaction:
        transaction.execute(INSERT, [1, "one"])
        assert database.fetch_all(SELECT) == []

    assert database.fetch_all(SELECT) == [{"id": 1, "label": "one"}]


def test_error_in_the_body_rolls_back_and_passes_unchanged(database):
    error = RuntimeError("abort")

    with pytest.raises(RuntimeError) as caught:
        with database.begin_transaction() as transaction:
            transaction.execute(INSERT, [1, "one"])
            raise error

    assert caught.value is error and chain(error) == ["builtins"]
    assert database.fetch_all(SELECT) == []


def test_failed_commit_raises_the_driver_error_and_leaves_a_clean_connection(on_engine):
    pooled = on_engine()

    with pytest.raises(sqlite3.IntegrityError) as caught:
        with pooled.begin_transaction() as transaction:
            transaction.execute("PRAGMA foreign_keys = ON")
            transaction.execute(infra_db.ENGINE_CHILD_INSERT, [1, 99])
            used = transaction.conn

    assert chain(caught.value) == ["sqlite3"]
    assert used.in_transaction is False
    with pooled.begin_transaction() as transaction:
        assert transaction.conn is used
        transaction.execute("SELECT count(*) AS n FROM engine_children")
        assert transaction.fetchone() == {"n": 0}


# ── savepoints ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("written_before", [False, True])
def test_released_savepoint_is_undone_by_the_outer_rollback(database, written_before):
    with pytest.raises(RuntimeError):
        with database.begin_transaction() as transaction:
            if written_before:
                transaction.execute(INSERT, [1, "before"])
            transaction.execute("savepoint sp_one")
            transaction.execute(INSERT, [2, "inside"])
            transaction.execute("RELEASE SAVEPOINT sp_one")
            raise RuntimeError("abort")

    assert database.fetch_all(SELECT) == []


# ── waiting and pooled connections ───────────────────────────────────────────

def test_lock_wait_outside_a_transaction_is_five_seconds(database):
    assert database.fetch_one("PRAGMA busy_timeout") == {"timeout": 5000}


def test_postgresql_transaction_takes_a_slot_and_the_next_query_times_out_as_503(on_engine):
    limited = on_engine(dialect.POSTGRESQL, max_parallel_queries=1, acquire_timeout=0.05)

    with limited.begin_transaction():
        with pytest.raises(sqlalchemy_db.PoolTimeoutError, match="max_parallel_queries=1") as caught:
            limited.fetch_one("SELECT 1 AS one")

    assert resilience.unavailable(caught.value) is True
    assert limited.fetch_one("SELECT 1 AS one") == {"one": 1}


def test_transaction_of_the_other_databases_takes_no_slot(database, path):
    limited = sqlalchemy_db.SQLAlchemyDatabase(create_engine(f"sqlite+pysqlite:///{path}", poolclass=NullPool),
                                               dialect.MYSQL, max_parallel_queries=1, acquire_timeout=0.05)

    with limited.begin_transaction(), limited.begin_transaction():
        limited.execute("DELETE FROM engine_rows")


def test_exhausted_pool_times_out_with_the_same_error(on_engine):
    pooled = on_engine()

    with pooled.begin_transaction():
        with pytest.raises(sqlalchemy_db.PoolTimeoutError) as caught:
            pooled.fetch_one("SELECT 1 AS one")

    assert chain(caught.value) == ["flowgate"]


@pytest.mark.parametrize("max_idle,break_it,reused", [(None, False, True), (60, False, True), (-1, False, False),
                                                      (None, True, False)])
def test_idle_or_broken_connection_is_replaced_before_use(on_engine, max_idle, break_it, reused):
    pooled = on_engine(max_idle=max_idle)
    with pooled.begin_transaction() as transaction:
        first = transaction.conn
    if break_it:
        first.close()

    with pooled.begin_transaction() as transaction:
        assert (transaction.conn is first) is reused
        transaction.execute("SELECT 1 AS one")
        assert transaction.fetchone() == {"one": 1}


# ── pool kind and size, without a connection ─────────────────────────────────

@pytest.mark.parametrize("pool_min,kind,minconn,maxconn", [
    (0, NullPool, 0, None), (1, QueuePool, 1, 24), (24, QueuePool, 24, 24), (-3, NullPool, 0, None)])
def test_postgresql_pool_has_the_size_of_the_settings(pool_min, kind, minconn, maxconn):
    made = sqlalchemy_db.create_database("postgres", max_parallel_queries=20, acquire_timeout=30.0, pool_min=pool_min,
                                         pool_max=24, max_lifetime=1800.0, max_idle=300.0)

    assert isinstance(made.pool, kind)
    assert (made.pool.minconn, made.pool.maxconn) == (minconn, maxconn)
    assert (made.db_type, made.max_parallel_queries) == (dialect.POSTGRESQL, 20)
    if kind is QueuePool:
        assert (made.pool.checkedin(), made.pool.checkedout()) == (0, 0)


@pytest.mark.parametrize("name,db_type", [("sqlite", dialect.SQLITE), ("sqlite3", dialect.SQLITE),
                                          ("local", dialect.SQLITE), ("mysql", dialect.MYSQL)])
def test_other_databases_show_no_pool(tmp_path, name, db_type):
    made = sqlalchemy_db.create_database(name, path=str(tmp_path / "engine.db"))

    assert made.db_type == db_type
    assert made.pool is None


def test_unknown_database_type_is_refused():
    with pytest.raises(ValueError, match="oracle"):
        sqlalchemy_db.create_database("oracle")
