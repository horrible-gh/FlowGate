"""The revision that adds the commit message style: an installation of either line it can come from gets the table once,
with every revision before it, and is then up to date."""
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
STYLES = sa.table("user_chat_commit_style", *map(sa.column, ("user_id", "mode", "style_text", "created_at", "updated_at")))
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
def test_an_installation_before_it_gets_the_table_and_what_it_missed(tmp_path, installed, missing):
    script = ScriptDirectory.from_config(alembic_config())
    [step] = [found for found in script.walk_revisions() if found.doc == "chat commit style"]
    with migration_seed.open_scratch(KIND, tmp_path) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, installed)
        assert "user_chat_commit_style" not in scratch.schema()["tables"]
        scratch.close()

        applied = [done.revision for done in run_revisions(engine, step.revision)]

        with engine.connect() as connection:
            versions = connection.execute(sa.select(VERSION.c.version_num)).scalars().all()
            styles = connection.execute(sa.select(STYLES)).all()
        assert run_revisions(engine, step.revision) == []
        engine.dispose()

    assert sorted(applied) == sorted([*missing, step.revision]) and applied[-1] == step.revision
    assert versions == [step.revision] and styles == []
