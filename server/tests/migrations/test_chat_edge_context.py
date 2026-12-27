"""The revision that adds the chat's edge context: its first lines and name are put in once, never over a row that is
there, and it is the last revision of the one line of revisions."""
import os
import re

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
LINES = sa.table("chat_edge_lines", *map(sa.column, (
    "line_key", "sort_order", "text_ko", "text_en", "text_ja", "for_low", "for_mid", "for_high",
    "only_when_step_missing", "enabled")))
SETTINGS = sa.table("system_settings", *map(sa.column, ("setting_key", "setting_value")))
NAME = SETTINGS.c.setting_key == "chat_edge_context_name"
KEYS = {
    "for_low": ["low_finish_first", "low_unrelated", "low_no_refusal", "user_words", "pasted_text", "evidence"],
    "for_mid": ["mid_order", "mid_empty_requirement", "mid_not_in_requirement", "mid_repeated", "no_unfit_proposal",
                "other_problem", "user_words", "pasted_text", "mode_scope", "external_server", "evidence"],
    "for_high": ["high_flow", "high_order", "high_empty_requirement", "high_not_in_requirement", "high_repeated",
                 "high_documents", "no_unfit_proposal", "other_problem", "pasted_text", "external_server", "evidence"],
}


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


@pytest.fixture(scope="module")
def script():
    return ScriptDirectory.from_config(alembic_config())


@pytest.fixture(scope="module")
def step(script):
    [found] = [step for step in script.walk_revisions() if step.doc == "chat edge context"]
    return found


def test_the_revisions_end_in_one_head(script):
    assert len(script.get_heads()) == 1


def test_every_database_gets_the_same_indexes_in_a_form_it_knows(step):
    texts = {kind: "\n".join(getattr(step.module, kind)) for kind in ("sqlite", "mysql", "postgres")}
    names = {kind: sorted(re.findall(r"\bINDEX (?:IF NOT EXISTS )?(\w+)", text)) for kind, text in texts.items()}

    assert len(names["sqlite"]) == 3 and names["mysql"] == names["postgres"] == names["sqlite"]
    assert "INDEX IF NOT EXISTS" not in texts["mysql"]   # MariaDB takes it, MySQL does not


def test_the_allowance_table_has_the_same_index_and_one_row_for_an_answer_in_every_database(script):
    [added] = [step for step in script.walk_revisions() if step.doc == "chat edge allowances"]
    texts = {kind: "\n".join(getattr(added.module, kind)) for kind in ("sqlite", "mysql", "postgres")}

    for kind, text in texts.items():
        assert re.findall(r"\bINDEX (?:IF NOT EXISTS )?(\w+)", text) == ["idx_chat_edge_allowances_blocked"], kind
        assert re.search(r"UNIQUE \(doc_id, turn_seq\)|UNIQUE KEY \w+ \(doc_id, turn_seq\)", text), kind
    assert "INDEX IF NOT EXISTS" not in texts["mysql"]


def test_first_lines_and_name_are_put_in_once_and_an_edited_row_stays(step, tmp_path):
    with migration_seed.open_scratch(KIND, tmp_path) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, step.revision)
        with engine.connect() as connection:
            rows = [dict(row) for row in connection.execute(sa.select(LINES).order_by(LINES.c.sort_order)).mappings()]
            name = connection.execute(sa.select(SETTINGS.c.setting_value).where(NAME)).scalar_one()
        with engine.begin() as connection:
            connection.execute(sa.update(LINES).where(LINES.c.line_key == "evidence").values(text_en="Edited."))
            connection.execute(sa.update(SETTINGS).where(NAME).values(setting_value="Edited name"))

        statements = [text for text in getattr(step.module, KIND) if text.lstrip().startswith("INSERT")]
        with engine.begin() as connection:
            for text in statements:
                connection.exec_driver_sql(text)

        with engine.connect() as connection:
            count = connection.execute(sa.select(sa.func.count()).select_from(LINES)).scalar_one()
            edited = connection.execute(sa.select(LINES.c.text_en).where(LINES.c.line_key == "evidence")).scalar_one()
            edited_name = connection.execute(sa.select(SETTINGS.c.setting_value).where(NAME)).scalar_one()
        engine.dispose()

    assert {flag: [row["line_key"] for row in rows if row[flag] == 1] for flag in KEYS} == KEYS
    assert [row["line_key"] for row in rows if row["only_when_step_missing"]] == ["mid_order"]
    assert all(row["enabled"] == 1 for row in rows)
    assert all(row[text].strip() == row[text] != "" for row in rows for text in ("text_ko", "text_en", "text_ja"))
    assert name == "엣지 컨텍스트"
    assert len(statements) == 2 and (count, edited, edited_name) == (len(rows), "Edited.", "Edited name")
