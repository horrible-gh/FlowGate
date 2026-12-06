"""The database every test copies has the schema the product's migrator builds."""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed


def without_ledger(scratch) -> dict:
    schema = scratch.schema()
    schema["tables"].pop("migrations", None)
    return schema


def test_template_copy_and_migrator_built_database_have_the_same_schema(tmp_path, sqlite_template, latest_sqlite_file):
    if testdb.db_kind() != "sqlite":
        pytest.skip("the template is a SQLite file")
    with migration_seed.open_scratch("sqlite", tmp_path, template=sqlite_template) as copied, \
            migration_seed.open_scratch("sqlite", tmp_path, template=latest_sqlite_file) as migrated:
        assert without_ledger(copied) == without_ledger(migrated)
