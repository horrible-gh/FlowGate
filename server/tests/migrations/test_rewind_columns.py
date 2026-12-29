"""The revision that adds the rewind columns: every row and index from before stays, the new columns start empty, and
the two widened ``kind`` checks take their new value and still refuse an unknown one."""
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
from testkit.seed import migrations_operation_job as job_seed

KIND = testdb.db_kind()
STAMP = "2026-01-01T00:00:00Z"


def table(name: str, *columns: str):
    return sa.table(name, *map(sa.column, columns))


REFLECTIONS = table("commit_reflections", "project_id", "group_id", "node_key", "commit_sha", "commit_kind", "status",
                    "created_at", "removed_operation_id", "removed_at", "replaced_by_sha", "line_no", "source_node_key")
OBSERVATIONS = table("chat_run_observations", "run_id", "doc_id", "group_id", "observed_during_card_run", "start_head")
BASE_LOG = table("group_work_base_sync_log", "log_id", "group_id", "project_id", "kind", "source_ref", "source_sha",
                 "result_head", "merge_id", "actor", "evidence", "created_at")
EARLIER_LOG = {"log_id": "earlier", "group_id": "g", "project_id": "p", "kind": "update", "source_ref": "origin/main",
               "source_sha": "s" * 40, "result_head": "h" * 40, "merge_id": 7, "actor": "u", "evidence": "{}",
               "created_at": STAMP}


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


def add(engine, into, **values) -> None:
    with engine.begin() as connection:
        connection.execute(sa.insert(into), values)


def rows(engine, of, **where) -> list[dict]:
    query = sa.select(of).where(*(of.c[name] == value for name, value in where.items()))
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(query).mappings()]


def reflection(commit_sha: str, **more) -> dict:
    return {"project_id": "p", "group_id": "g", "node_key": "n", "commit_sha": commit_sha, "commit_kind": "merge",
            "status": "recorded", "created_at": STAMP, **more}


@pytest.fixture(scope="module")
def upgraded(tmp_path_factory):
    """``(scratch, engine)`` after the revision, with the rows an installation had before it."""
    script = ScriptDirectory.from_config(alembic_config())
    [step] = [found for found in script.walk_revisions() if found.doc == "rewind columns"]
    with migration_seed.open_scratch(KIND, tmp_path_factory.mktemp("rewind-columns")) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, step.down_revision)
        scratch.add_project(job_seed.PROJECT_ID)
        for job_id, (kind, status) in job_seed.OLD_JOBS.items():
            job_seed.add_operation_job(scratch, job_id, kind, status)
        with pytest.raises(scratch.rejection):
            job_seed.add_operation_job(scratch, "too-early", "source_card_create")
        scratch.close()
        add(engine, table("commit_reflections", *reflection("earlier")), **reflection("earlier"))
        add(engine, table("chat_run_observations", "run_id", "doc_id", "group_id", "observed_during_card_run"),
            run_id="earlier", doc_id="d", group_id="g", observed_during_card_run=1)
        add(engine, BASE_LOG, **EARLIER_LOG)

        run_revisions(engine, step.revision)
        yield scratch, engine


def test_revisions_have_one_head():
    assert len(ScriptDirectory.from_config(alembic_config()).get_heads()) == 1


def test_rows_and_indexes_from_before_stay_and_the_new_columns_are_empty(upgraded):
    scratch, engine = upgraded

    [kept] = rows(engine, REFLECTIONS, commit_sha="earlier")
    assert kept == {**dict.fromkeys(REFLECTIONS.c.keys()), **reflection("earlier")}
    assert rows(engine, OBSERVATIONS, run_id="earlier") == [
        {"run_id": "earlier", "doc_id": "d", "group_id": "g", "observed_during_card_run": 1, "start_head": None}]
    assert rows(engine, BASE_LOG, log_id="earlier") == [EARLIER_LOG]
    assert [job for job in job_seed.stored_jobs(scratch) if job[0] in job_seed.OLD_JOBS] == job_seed.expected_old_jobs()
    schema = scratch.schema()
    assert {("operation_job", name) for name in job_seed.INDEXES} | {
        ("group_work_base_sync_log", "idx_gwbsl_group")} <= set(schema["indexes"])
    assert not {"operation_job_new", "group_work_base_sync_log_new"} & set(schema["tables"])


def test_the_new_columns_and_kinds_are_stored(upgraded):
    scratch, engine = upgraded
    joined = reflection("joined", line_no=2, source_node_key="gn_b", removed_operation_id="gtm_1", removed_at=STAMP,
                        replaced_by_sha=None)

    add(engine, REFLECTIONS, **joined)
    add(engine, OBSERVATIONS, run_id="later", doc_id="d", group_id="g", observed_during_card_run=0, start_head="a" * 40)
    add(engine, BASE_LOG, **{**EARLIER_LOG, "log_id": "later", "kind": "rewind"})
    job_seed.add_operation_job(scratch, "card", "source_card_create")

    assert rows(engine, REFLECTIONS, commit_sha="joined") == [joined]
    assert rows(engine, OBSERVATIONS, run_id="later")[0]["start_head"] == "a" * 40
    assert rows(engine, BASE_LOG, log_id="later")[0]["kind"] == "rewind"


def test_an_unknown_kind_is_still_refused(upgraded):
    scratch, engine = upgraded

    with pytest.raises(sa.exc.DBAPIError):
        add(engine, BASE_LOG, **{**EARLIER_LOG, "log_id": "unknown", "kind": "unknown"})
    with pytest.raises(scratch.rejection):
        job_seed.add_operation_job(scratch, "unknown", "unknown")
