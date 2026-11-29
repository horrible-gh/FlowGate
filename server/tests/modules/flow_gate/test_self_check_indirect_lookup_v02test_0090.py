"""Indirect lookup column mapping and failed-transaction recovery (F90-31)."""
from contextlib import contextmanager
import sqlite3

import pytest
from fastapi import HTTPException

from flowgate.infra.db import connection
from flowgate.account.identity.auth import access_boundary as boundary

pytestmark = pytest.mark.area("platform.auth")


class Backend:
    """Real SQL with PostgreSQL-like rejection after a failed statement."""

    db_type = 1  # SQLite SQL syntax; aborted-state behavior is modeled below.

    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.aborted = False
        self.rollbacks = 0
        self.commits = 0
        self.fail_fetch = False

    def execute(self, sql, params=None):
        if self.aborted:
            raise RuntimeError("InFailedSqlTransaction")
        try:
            self.cursor = self.conn.execute(sql, params or [])
        except sqlite3.DatabaseError:
            self.aborted = True
            raise
        return self.cursor

    def fetchone(self):
        if self.fail_fetch:
            self.fail_fetch = False
            self.aborted = True
            raise sqlite3.DatabaseError("fetch failed")
        return self.cursor.fetchone()

    def fetch_one(self, sql, params=None):
        self.execute(sql, params)
        return self.fetchone()

    @contextmanager
    def begin_transaction(self):
        try:
            yield self
        except BaseException:
            self.conn.rollback()
            self.aborted = False
            self.rollbacks += 1
            raise
        else:
            self.conn.commit()
            self.commits += 1


@pytest.fixture
def store(monkeypatch):
    backend = Backend()
    result = object.__new__(connection.FlowGateStore)
    result._db, result._sq = backend, None
    monkeypatch.setattr(connection, "STORE", result)
    monkeypatch.setattr(connection._tx_local, "txn", None, raising=False)
    yield result
    backend.conn.close()


def create_resource(store, table, column, owner="project-one"):
    db = store._db.conn
    db.execute(f"CREATE TABLE {table} ({column} TEXT PRIMARY KEY, project_id TEXT)")
    db.execute(f"INSERT INTO {table} VALUES (?, ?)", ("run-'quoted", owner))
    db.commit()


@pytest.mark.parametrize("context", ["", "/flowgate"])
@pytest.mark.parametrize("suffix", ["group/runs/run", "draft/runs/run", "draft/runs/run/cancel"])
def test_self_check_uses_real_key_and_bound_request_value(store, context, suffix):
    create_resource(store, "tr_self_check_runs", "self_check_run_id")
    assert boundary.indirect_targets(
        context + "/api/v1/self-check/" + suffix,
        {"run_id": "run-'quoted"}, context,
    ) == [("project_id", "project-one")]
    assert store._db.commits == 1


@pytest.mark.parametrize("prefix,parameter,table,column", [
    ("chat-commands", "request_id", "chat_command_requests", "request_id"),
    ("attachment-requests", "request_id", "attachment_upload_requests", "request_id"),
    ("snapshots", "snapshot_id", "snapshot_requests", "snapshot_id"),
    ("runs", "run_id", "graph_runs", "run_id"),
    ("documents/test-run", "run_id", "test_runs", "run_id"),
])
def test_other_indirect_keys_are_unchanged(store, prefix, parameter, table, column):
    create_resource(store, table, column)
    assert boundary.indirect_targets(
        "/api/v1/" + prefix + "/value", {parameter: "run-'quoted"}, "",
    ) == [("project_id", "project-one")]


@pytest.mark.parametrize("value,owner,status", [
    ("missing", "project-one", 404), ("run-'quoted", None, 403),
])
def test_missing_resource_and_missing_owner_keep_status(store, value, owner, status):
    create_resource(store, "tr_self_check_runs", "self_check_run_id", owner)
    with pytest.raises(HTTPException) as error:
        boundary.indirect_targets("/api/v1/self-check/draft/runs/value", {"run_id": value}, "")
    assert error.value.status_code == status


def test_no_matching_request_parameter_does_not_query(store):
    assert boundary.indirect_targets("/api/v1/self-check/draft/runs", {}, "") == []
    assert store._db.commits == store._db.rollbacks == 0


@pytest.mark.parametrize("failure", ["execute", "fetch"])
def test_failed_lookup_rolls_back_and_same_connection_remains_usable(store, monkeypatch, failure):
    create_resource(store, "tr_self_check_runs", "self_check_run_id")
    original = boundary.INDIRECT
    if failure == "execute":
        monkeypatch.setattr(boundary, "INDIRECT", (
            ("/api/v1/self-check/", "run_id", "tr_self_check_runs", "missing_column"),
        ))
    else:
        store._db.fail_fetch = True
    with pytest.raises(sqlite3.DatabaseError):
        boundary.indirect_targets(
            "/api/v1/self-check/draft/runs/value", {"run_id": "run-'quoted"}, "",
        )
    assert store._db.rollbacks == 1
    assert not store._db.aborted
    assert getattr(connection._tx_local, "txn", None) is None
    assert store._fetch_one("SELECT 1 AS unrelated_request") == {"unrelated_request": 1}
    monkeypatch.setattr(boundary, "INDIRECT", original)
    assert boundary.indirect_targets(
        "/api/v1/self-check/group/runs/value", {"run_id": "run-'quoted"}, "",
    ) == [("project_id", "project-one")]
