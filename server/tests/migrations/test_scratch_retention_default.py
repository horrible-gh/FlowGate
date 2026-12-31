"""The revision that makes one day the scratch retention: only a stored 7 day changes, and only that once."""
import os

import pytest
import sqlalchemy as sa
from alembic.script import ScriptDirectory

from db_migration.engine import create_migration_engine
from db_migration.revisions import alembic_config
from db_migration.runner import run_revisions
from db_migration.target import Target
from testkit import db as testdb
from testkit.plugin import limits
from testkit.seed import migrations as migration_seed

KIND = testdb.db_kind()
SETTINGS = sa.table("system_settings", sa.column("setting_key"), sa.column("setting_value"))


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


def put(engine, value: str, unit: str) -> None:
    with engine.begin() as connection:
        for key, stored in (("scratch_ttl_value", value), ("scratch_ttl_unit", unit)):
            connection.execute(sa.update(SETTINGS).where(SETTINGS.c.setting_key == key).values(setting_value=stored))


def pair(engine) -> tuple:
    with engine.connect() as connection:
        rows = dict(connection.execute(sa.select(SETTINGS.c.setting_key, SETTINGS.c.setting_value)).all())
    return rows["scratch_ttl_value"], rows["scratch_ttl_unit"]


@pytest.mark.parametrize("stored, expected", [
    (("7", "day"), ("1", "day")), (("7", "hour"), ("7", "hour")), (("3", "day"), ("3", "day"))],
    ids=["seven-days", "seven-hours", "three-days"])
def test_only_a_stored_seven_day_becomes_one_day_once(tmp_path, stored, expected):
    script = ScriptDirectory.from_config(alembic_config())
    [step] = [found for found in script.walk_revisions() if found.doc == "scratch retention one day"]
    with migration_seed.open_scratch(KIND, tmp_path) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, step.down_revision)
        put(engine, *stored)
        scratch.close()

        run_revisions(engine, step.revision)
        changed = pair(engine)
        put(engine, "7", "day")          # saved by a person afterwards
        assert run_revisions(engine, step.revision) == []
        kept = pair(engine)
        engine.dispose()

    assert (changed, kept) == (expected, ("7", "day"))
