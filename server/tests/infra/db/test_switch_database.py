"""Taking over from sqloader at start: close, see it closed, connect, replace. Any failure stops the start."""
import pytest

from flowgate.infra.db import resilience, sqlalchemy_db
from testkit import db
from testkit.fakes.infra_db import NewDatabase, OldDatabase
from testkit.seed import infra_db

RETURN = "Remove the DB_BACKEND line to start with sqloader again"


@pytest.fixture
def events():
    return []


def switch(old, prepare):
    return sqlalchemy_db.switch_database(old, resilience.close_confirmed, prepare)


def refused(old, prepare) -> str:
    with pytest.raises(SystemExit) as stopped:
        switch(old, prepare)
    message = str(stopped.value)
    assert RETURN in message and "server.example" not in message
    return message


@pytest.mark.parametrize("kind, connections", [("postgres", ["closed", "closed"]), ("mysql", ["closed"]),
                                               ("sqlite", [])])
def test_new_engine_connects_only_after_the_old_connections_are_closed(events, kind, connections):
    new = NewDatabase(events=events)

    assert switch(OldDatabase(kind, connections, events=events), lambda: new) is new
    assert events == ["old closed", "new connected"]


@pytest.mark.parametrize("connections, options", [
    (["closed"], {"error": OSError("server.example refused")}),
    (["closed", "open"], {}),
    (["closed", "unreadable"], {}),
    (["closed"], {"pool": "open"}),
    (["closed"], {"pool": "unreadable"}),
    (["closed", "refusing"], {}),
    (["closed"], {"pool": "refusing"}),
])
def test_close_that_is_not_confirmed_stops_the_start_before_the_new_engine_connects(events, connections, options):
    message = refused(OldDatabase("postgres", connections, events=events, **options), lambda: NewDatabase(events=events))

    assert "previous connections are not closed" in message
    assert events == ["old closed"]


def test_unexpected_error_of_the_close_is_told_by_its_type_only(events):
    def close(_old):
        raise OSError("server.example refused")

    with pytest.raises(SystemExit) as stopped:
        sqlalchemy_db.switch_database(OldDatabase("sqlite"), close, lambda: NewDatabase(events=events))

    assert "not closed (OSError)" in str(stopped.value) and "server.example" not in str(stopped.value)
    assert events == []


def test_unlisted_old_connections_stop_the_start_before_anything_is_closed(events):
    message = refused(OldDatabase("postgres", ["closed"], pool="unlisted", events=events),
                      lambda: NewDatabase(events=events))

    assert "could not be read" in message
    assert events == []


def test_new_engine_that_cannot_connect_is_closed_and_stops_the_start(events):
    new = NewDatabase(error=OSError("server.example refused"), events=events)

    message = refused(OldDatabase("postgres", ["closed"], events=events), lambda: new)

    assert "the database did not answer (OSError)" in message
    assert events == ["old closed", "new connected", "new closed"]


def test_engine_that_cannot_be_prepared_leaves_the_old_connections_alone(events):
    def prepare():
        raise ValueError("server.example")

    assert "could not be prepared (ValueError)" in refused(OldDatabase("sqlite", events=events), prepare)
    assert events == []


def test_rows_sqloader_wrote_are_read_by_the_engine_that_takes_over(tmp_path):
    path = tmp_path / "x.db"
    old = db.open_sqlite_backend(path, "sqloader")
    old.execute(infra_db.ENGINE_TABLE)
    old.execute(infra_db.ENGINE_INSERT, [1, "one"])

    new = switch(old, lambda: sqlalchemy_db.create_database("sqlite3", path=str(path)))

    try:
        assert isinstance(new, sqlalchemy_db.SQLAlchemyDatabase)
        assert new.fetch_all("SELECT id, label FROM engine_rows") == [{"id": 1, "label": "one"}]
    finally:
        new.close()


def test_database_file_that_cannot_be_opened_stops_the_start(tmp_path):
    message = refused(OldDatabase("sqlite"),
                      lambda: sqlalchemy_db.create_database("sqlite3", path=str(tmp_path / "absent" / "x.db")))

    assert "the database did not answer (OperationalError)" in message
