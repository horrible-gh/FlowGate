"""SQLAlchemy Core statements through ``FlowGateStore`` behave as the same statement written as SQL text."""
import logging

import pytest
import sqlalchemy as sa

from flowgate.infra.db import connection, core_sql, dialect, request_cache, resilience
from testkit import db
from testkit.fakes import infra_db

ITEMS = sa.table("fgt_items", *map(sa.column, (
    "id", "parent_id", "name", "amount", "ratio", "flag", "seen_at", "note")))
_i = ITEMS.c
NAMES = sa.select(_i.name).order_by(_i.id)
NAMES_AS_TEXT = "SELECT name FROM fgt_items ORDER BY id"
ADD = "IN" + "SERT"
KINDS = {"sqlite": (dialect.SQLITE, "?"), "mysql": (dialect.MYSQL, "%s"), "postgres": (dialect.POSTGRESQL, "%s")}


def add(item_id, name, **columns):
    return sa.insert(ITEMS).values(id=item_id, name=name, **columns)


def finished(statement, kind):
    """The text on one line, and the values."""
    text, values = core_sql.finished_sql(statement, KINDS[kind][0])
    return " ".join(text.split()), values


# ── the finished text, without a database ────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_values_stand_in_the_order_of_the_drivers_placeholders(kind):
    mark = KINDS[kind][1]
    statement = sa.select(_i.id, _i.name).where(_i.amount > 5, _i.name.in_(["a", "b", "c"]), _i.id != 9)

    assert finished(statement, kind) == (
        "SELECT fgt_items.id, fgt_items.name FROM fgt_items WHERE fgt_items.amount > "
        f"{mark} AND fgt_items.name IN ({mark}, {mark}, {mark}) AND fgt_items.id != {mark}", [5, "a", "b", "c", 9])


@pytest.mark.parametrize("kind", KINDS)
def test_write_has_neither_casts_nor_a_returning_clause(kind):
    mark = KINDS[kind][1]

    assert finished(add(1, "one", amount=2 ** 40, ratio=0.5, note=None), kind) == (
        f"{ADD} INTO fgt_items (id, name, amount, ratio, note) VALUES ({', '.join([mark] * 5)})",
        [1, "one", 2 ** 40, 0.5, None])
    assert finished(sa.update(ITEMS).where(_i.id == 1).values(note="x"), kind) == (
        f"UPDATE fgt_items SET note={mark} WHERE fgt_items.id = {mark}", ["x", 1])
    assert finished(sa.delete(ITEMS).where(_i.note.is_(None)), kind) == (
        "DELETE FROM fgt_items WHERE fgt_items.note IS NULL", [])


@pytest.mark.parametrize("kind, percent", [("sqlite", "%"), ("mysql", "%%"), ("postgres", "%%")])
def test_percent_is_doubled_in_the_text_only_where_the_driver_formats_it(kind, percent):
    text, values = finished(sa.select(sa.literal_column("'5%'").label("share")).where(_i.note.like("50%")), kind)

    assert f"'5{percent}' AS share" in text
    assert values == ["50%"]


def test_unknown_column_fails_before_the_database_and_is_not_an_outage():
    with pytest.raises(sa.exc.SQLAlchemyError) as failed:
        core_sql.finished_sql(sa.insert(ITEMS).values(nothing=1), dialect.SQLITE)

    assert resilience.unavailable(failed.value) is False


@pytest.mark.parametrize("given", [None, 5, b"SELECT 1", ITEMS])
def test_what_is_neither_text_nor_a_statement_is_refused(given):
    with pytest.raises(TypeError, match="expected SQL text or a SQLAlchemy statement"):
        core_sql.finished_sql(given, dialect.SQLITE)


# ── on the run's database ────────────────────────────────────────────────────

def test_rows_have_the_shape_and_the_types_the_text_gives(store, items):
    items.add(1, "one", amount=2 ** 40, ratio=0.5, flag=True, seen_at="2026-01-05 09:30:00", note="50% off")
    items.add(2, "two")
    everything = "SELECT id, parent_id, name, amount, ratio, flag, seen_at, note FROM fgt_items ORDER BY id"

    def typed(rows):
        return [[(key, type(value), value) for key, value in row.items()] for row in rows]

    def compare():
        found = store._fetch_all(sa.select(ITEMS).order_by(_i.id))
        assert type(found) is list and type(found[0]) is dict
        assert typed(found) == typed(items.rows(everything))
        assert store._fetch_one(sa.select(_i.name, sa.literal_column("'5%'").label("share"))
                                .where(_i.note == "50% off")) == {"name": "one", "share": "5%"}
        assert store._fetch_one(sa.select(sa.func.coalesce(sa.func.max(_i.id), 0).label("top"))) == {"top": 2}

    compare()
    with store.transaction():
        compare()


def test_result_without_rows_is_the_one_the_text_gives(store, items):
    nothing = sa.select(_i.id).where(_i.id.in_([8, 9]))

    assert store._fetch_one(nothing) is None
    assert store._fetch_all(nothing) == items.rows("SELECT id FROM fgt_items") == []


def test_statement_and_params_together_are_refused_and_nothing_is_written(store, items):
    for run in (store._execute, store._execute_affected, store._fetch_one, store._fetch_all):
        for params in ([], [1]):
            with pytest.raises(TypeError, match="params must be left out"):
                run(add(1, "one"), params)
    assert items.names() == []


def test_write_joins_the_open_transaction_and_callbacks_wait_for_the_commit(store, items):
    seen = []
    with store.transaction():
        store._execute(add(1, "kept"))
        connection.after_commit(lambda: seen.append(items.elsewhere(items.names)))
        assert store._fetch_all(NAMES) == [{"name": "kept"}] and seen == []
    assert seen == [["kept"]]

    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            store._execute(add(2, "gone"))
            assert store._execute_affected(sa.delete(ITEMS).where(_i.id == 1)) == 1
            raise RuntimeError("abort")
    assert items.names() == ["kept"]


def test_transaction_sends_the_same_statements_as_for_text(store, items):
    sent = infra_db.record_transactions(store)
    with store.transaction():
        items.names()
        items.add(1, "one")
        items.add_isolated(2, "two")
    as_text = list(sent)
    sent.clear()
    with store.transaction():
        store._fetch_all(NAMES)
        store._execute(add(3, "three"))
        store.insert_isolated(add(4, "four"), None, "sp_item")

    assert sent == as_text and "SAVEPOINT" in sent


def test_isolated_insert_tells_a_conflict_and_keeps_the_transaction(store, items):
    with store.transaction():
        assert store.insert_isolated(add(1, "one"), None, "sp_one") is True
        assert store.insert_isolated(add(2, "one"), None, "sp_two") is False
        store._execute(add(3, "three"))
    assert items.names() == ["one", "three"]


def test_counted_write_reports_the_rows_the_text_reports(store, items):
    items.add_counted((1, "a"), (2, "b"), (3, "c"))
    same = sa.update(ITEMS).where(_i.id >= 2).values(note="same")

    assert store._execute_affected(same) == 2
    assert store._execute_affected(same) == (0 if db.db_kind() == "mysql" else 2)
    assert store._execute_affected(sa.delete(ITEMS).where(_i.id == 99)) == 0


def matched(store, item_ids, note):
    found = (_i.id.in_(item_ids),)
    return store._execute_matched(sa.update(ITEMS).where(*found).values(note=note), sa.select(_i.id).where(*found))


def test_matched_write_counts_the_rows_it_finds_also_when_nothing_changes(store, items):
    items.add_counted((1, "a"), (2, "b"), (3, "c"))
    with infra_db.mysql_rules(store):
        assert store._execute_affected(sa.update(ITEMS).where(_i.id == 1).values(note="same")) == 1
        assert store._execute_affected(sa.update(ITEMS).where(_i.id == 1).values(note="same")) == 0
        under_mysql_rules = [matched(store, ids, "same") for ids in ([1], [1], [2, 3], [2, 3], [99])]
    assert under_mysql_rules == [1, 1, 2, 2, 0]
    assert [matched(store, ids, "same") for ids in ([1], [2, 3], [99])] == [1, 2, 0]


def test_matched_write_reads_the_row_again_only_under_mysql_rules_and_with_a_lock(store, items):
    items.add(1, "one")
    matched(store, [1], "same")
    with infra_db.mysql_rules(store) as sent:
        matched(store, [1], "same")
    assert [text.split()[0] for text in sent] == ["UPDATE", "SELECT"] and sent[1].endswith("FOR UPDATE")
    if db.db_kind() != "mysql":
        own = infra_db.record_transactions(store)
        matched(store, [99], "same")
        assert "UPDATE" in own and "SELECT" not in own


def test_driver_error_is_the_one_the_text_raises(store, items):
    items.add(1, "one")
    with pytest.raises(Exception) as as_text:
        items.add(2, "one")
    with pytest.raises(Exception) as as_statement:
        store._execute(add(2, "one"))

    assert type(as_statement.value) is type(as_text.value)
    assert connection.is_unique_violation(as_statement.value) is True
    assert resilience.unavailable(as_statement.value) is False


def test_failed_statement_is_logged_without_its_values(store, items, caplog):
    if db.db_kind() == "sqlite" and db.product_backend() != "sqlalchemy":
        pytest.skip("the default test backend writes no log")
    items.add(1, "one")
    with caplog.at_level(logging.WARNING, logger="flowgate.infra.db.sqlalchemy_db"):
        with pytest.raises(Exception):
            store._execute(add(1, "private-value"))

    assert "database statement failed" in caplog.text and f"{ADD} INTO fgt_items" in caplog.text
    assert "private-value" not in caplog.text


def test_cache_serves_a_repeated_read_until_a_write(store, items, monkeypatch):
    monkeypatch.setenv("FLOWGATE_REQUEST_CACHE", "1")
    items.add(1, "one")
    with request_cache.request_scope("t") as scope:
        assert store._fetch_all(NAMES) == store._fetch_all(sa.select(_i.name).order_by(_i.id)) == [{"name": "one"}]
        assert (scope.queries, scope.hits) == (1, 1)
        assert items.rows(NAMES_AS_TEXT) == [{"name": "one"}]
        assert (scope.queries, scope.hits) == (2, 1)
        store._execute(add(2, "two"))
        assert store._fetch_all(NAMES) == [{"name": "one"}, {"name": "two"}]
        assert (scope.queries, scope.hits, scope.writes) == (3, 1, 1)
        assert store._execute_affected(sa.delete(ITEMS).where(_i.id == 1)) == 1
        assert store._fetch_all(NAMES) == [{"name": "two"}]
        assert (scope.queries, scope.hits, scope.writes) == (4, 1, 2)
