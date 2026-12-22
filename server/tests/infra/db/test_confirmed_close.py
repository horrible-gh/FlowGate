"""Closing the sqloader database object: it counts as closed only when every connection it held is seen closed."""
import pytest

from flowgate.infra.db import resilience
from testkit import db, wait
from testkit.fakes.infra_db import OldDatabase


@pytest.mark.parametrize("kind, connections", [
    ("postgres", ["closed", "closed", "closed"]), ("postgres", []), ("mysql", ["closed"]), ("sqlite", [])])
def test_close_that_leaves_nothing_open_is_confirmed(kind, connections):
    old = OldDatabase(kind, connections)

    resilience.close_confirmed(old)

    assert old.events == ["old closed"]


@pytest.mark.parametrize("kind, connections, options, message", [
    ("postgres", ["closed"], {"error": OSError("server.example refused")}, "close failed .OSError.; 1 of 1"),
    ("postgres", ["closed", "open", "closed"], {}, "1 of 3 connection"),
    ("postgres", ["open", "closed"], {}, "1 of 2 connection"),
    ("postgres", ["closed", "unreadable"], {}, "1 of 2 connection"),
    ("postgres", ["closed"], {"pool": "open"}, "pool not confirmed closed"),
    ("postgres", ["closed"], {"pool": "unreadable"}, "pool not confirmed closed"),
    ("postgres", ["closed"], {"pool": "refusing"}, "^pool not confirmed closed$"),
    ("postgres", ["closed", "refusing"], {}, "1 of 2 connection"),
    ("postgres", ["closed"], {"pool": "unlisted"}, "could not be read"),
    ("mysql", ["closed"], {"error": OSError("server.example refused")}, "close failed .OSError.; 1 of 1"),
    ("mysql", ["open"], {}, "1 of 1 connection"),
    ("mysql", ["unreadable"], {}, "1 of 1 connection"),
    ("mysql", ["refusing"], {}, "1 of 1 connection"),
    ("sqlite", [], {"error": OSError("server.example refused")}, "close failed .OSError."),
])
def test_anything_else_is_an_error_that_counts_what_is_not_confirmed(kind, connections, options, message):
    with pytest.raises(resilience.ConnectionsNotClosed, match=message) as refused:
        resilience.close_confirmed(OldDatabase(kind, connections, **options))

    assert "server.example" not in str(refused.value)


def test_sqloader_on_a_sqlite_file_holds_no_connection_and_closes(tmp_path):
    backend = db.open_sqlite_backend(tmp_path / "x.db", "sqloader")
    assert backend.fetch_one("SELECT 1 AS one") == {"one": 1}

    resilience.close_confirmed(backend)

    assert backend.conn is None


def test_closed_sqloader_connections_are_gone_from_the_postgresql_server(request):
    if db.db_kind() != "postgres":
        pytest.skip("needs --db=postgres")
    server = request.getfixturevalue("server_database")
    backend, database = server.checkout("sqloader")

    def connected() -> set[int]:
        with server._admin() as cursor:
            cursor.execute("SELECT pid FROM pg_stat_activity WHERE datname = %s", (database,))
            return {row[0] for row in cursor.fetchall()}

    try:
        borrowed = [backend.pool.getconn(), backend.pool.getconn()]
        pids = {connection.get_backend_pid() for connection in borrowed}
        backend.pool.putconn(borrowed[0])
        assert len(pids) == 2 and pids <= connected()

        resilience.close_confirmed(backend)

        wait.until(lambda: not pids & connected(), timeout=10)
    finally:
        server.release(backend, database)
