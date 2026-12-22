"""Stand-ins below ``FlowGateStore``: a backend that records what is sent and one that answers any row count."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace


def _shape(sql: str) -> str:
    """The statement without its values: ``PRAGMA foreign_keys``, ``ROLLBACK TO``, else the first word."""
    words = sql.replace("=", " ").split()
    first = words[0].upper()
    if first == "PRAGMA":
        return f"PRAGMA {words[1]}"
    if first == "ROLLBACK" and len(words) > 1 and words[1].upper() == "TO":
        return "ROLLBACK TO"
    return first


class _RecordedTransaction:
    """A server database transaction handle; its driver has no trace, so the statements of the store are recorded."""

    def __init__(self, txn, sent: list):
        self._txn, self._sent = txn, sent

    def __getattr__(self, name):
        return getattr(self._txn, name)

    def execute(self, sql, params=None):
        self._sent.append(_shape(sql))
        return self._txn.execute(sql, params)


class _RecordingBackend:
    def __init__(self, backend, sent: list):
        self._backend, self._sent = backend, sent

    def __getattr__(self, name):
        return getattr(self._backend, name)

    @contextmanager
    def begin_transaction(self):
        with self._backend.begin_transaction() as txn:
            conn = getattr(txn, "conn", None)
            if isinstance(conn, sqlite3.Connection):
                conn.set_trace_callback(lambda sql: self._sent.append(_shape(sql)))
                yield txn
            else:
                yield _RecordedTransaction(txn, self._sent)


def record_transactions(store) -> list[str]:
    """The list every later transaction of ``store`` appends its statements to, in the order they are sent.

    On SQLite the connection itself is traced, so the driver's own BEGIN / COMMIT / ROLLBACK are in the list;
    on PostgreSQL and MySQL it holds the statements the store sent.
    """
    sent: list[str] = []
    store._db = _RecordingBackend(store._db, sent)
    return sent


class _RowCountBackend:
    """Answers every statement of a transaction with one result and one cursor row count."""

    def __init__(self, result, cursor_rowcount):
        from flowgate.infra.db import dialect

        self.db_type = dialect.POSTGRESQL
        self._txn = SimpleNamespace(execute=lambda sql, params=None: result,
                                    cursor=SimpleNamespace(rowcount=cursor_rowcount))

    @contextmanager
    def begin_transaction(self):
        yield self._txn


def affected_with(result=None, cursor_rowcount=None) -> int:
    """What the store reports for one write whose driver answers ``result`` and leaves ``cursor_rowcount``."""
    from flowgate.infra.db import connection

    store = connection.FlowGateStore()
    store._db = _RowCountBackend(result, cursor_rowcount)
    return store._execute_affected("UPDATE t SET a = 1")
