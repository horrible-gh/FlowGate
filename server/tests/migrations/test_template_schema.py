"""The database every test copies has the schema that the files of the previous method make."""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed


def test_template_copy_and_database_of_the_old_files_have_the_same_schema(tmp_path, sqlite_template):
    if testdb.db_kind() != "sqlite":
        pytest.skip("the template is a SQLite file")
    with migration_seed.open_scratch("sqlite", tmp_path, template=sqlite_template) as copied, \
            migration_seed.open_scratch("sqlite", tmp_path) as old:
        old.apply_old_files()
        schema = copied.schema()

        assert schema["tables"].pop("alembic_version") == {"version_num"}
        assert schema == old.schema()
