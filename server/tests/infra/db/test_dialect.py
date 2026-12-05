import pytest

from flowgate.infra.db import dialect
from testkit.seed import infra_db

CASES = infra_db.TRANSLATION_CASES

# One table: the target dialect and the statement it must receive sit in the same row.
TRANSLATIONS = [
    pytest.param(sqlite_sql, target, expected, id=f"{name}-{label}")
    for name, sqlite_sql, mysql_sql, postgres_sql in CASES
    for label, target, expected in (("mysql", dialect.MYSQL, mysql_sql), ("postgres", dialect.POSTGRESQL, postgres_sql))
]


@pytest.mark.parametrize("sqlite_sql, target, expected", TRANSLATIONS)
def test_statement_gets_the_form_of_its_target_dialect(sqlite_sql, target, expected):
    assert dialect.translate(sqlite_sql, target) == expected


@pytest.mark.parametrize("target", [dialect.SQLITE, None, 99])
def test_sqlite_and_unknown_dialect_keep_the_statement(target):
    for _name, sqlite_sql, _mysql, _postgres in CASES:
        assert dialect.translate(sqlite_sql, target) == sqlite_sql


@pytest.mark.parametrize("target", [dialect.MYSQL, dialect.POSTGRESQL])
def test_empty_statement_is_returned_as_is(target):
    assert dialect.translate("", target) == ""
    assert dialect.translate(None, target) is None


def test_dialect_codes_are_distinct():
    assert len({dialect.SQLITE, dialect.MYSQL, dialect.POSTGRESQL}) == 3
