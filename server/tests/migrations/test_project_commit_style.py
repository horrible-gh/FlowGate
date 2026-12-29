"""The revision that adds the commit message style of a project: an installation of either line it can come from gets the
columns once, with every revision before it, keeps its settings and is then up to date."""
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
COLUMNS = {"commit_message_mode", "commit_message_style"}
SETTINGS = sa.table("project_settings", *map(sa.column, ("project_id", "updated_at", *sorted(COLUMNS))))
VERSION = sa.table("alembic_version", sa.column("version_num"))
CHAT_EDGE, BOTH_LINES = "20261228_0110_al06", "20261228_1410_b7a4"


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


@pytest.mark.parametrize("installed, missing", [
    (CHAT_EDGE, ["20261227_1958_k4w2", "20261228_1000_m6r2", BOTH_LINES]), (BOTH_LINES, [])],
    ids=["chat-edge-only", "both-lines"])
def test_an_installation_before_it_gets_the_columns_and_what_it_missed(tmp_path, installed, missing):
    script = ScriptDirectory.from_config(alembic_config())
    [step] = [found for found in script.walk_revisions() if found.doc == "project commit style"]
    with migration_seed.open_scratch(KIND, tmp_path) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, installed)
        assert not COLUMNS & scratch.schema()["tables"]["project_settings"]
        scratch.add_project("p_before")
        scratch.add_project_settings("p_before")
        [before] = scratch.query("SELECT * FROM project_settings")
        scratch.close()

        applied = [done.revision for done in run_revisions(engine, step.revision)]

        with engine.connect() as connection:
            versions = connection.execute(sa.select(VERSION.c.version_num)).scalars().all()
            [after] = [dict(row) for row in connection.execute(sa.select(SETTINGS)).mappings()]
        assert run_revisions(engine, step.revision) == []
        engine.dispose()

    assert sorted(applied) == sorted([*missing, step.revision]) and applied[-1] == step.revision
    assert versions == [step.revision]
    assert after == {"project_id": "p_before", "updated_at": before["updated_at"], **dict.fromkeys(COLUMNS)}
