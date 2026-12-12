"""Migration 107 converges the tokens.action_scope CHECK on every schema history instead of assuming one.

The PostgreSQL file finds the CHECK through the column it constrains, not through a constraint name, so a
database whose CHECK is missing, renamed or next to an unrelated CHECK still reaches the same result.
Each test migrates a scratch database up to the file before 107 (tokens), changes the CHECK the way a
drifted history would, runs file 107 and then stores tokens: every scope the file admits must be accepted
and every other scope refused by a CHECK, which a CHECK that merely mentions the new scope would not do.
PostgreSQL only.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_pg_repairs as pg_seed

TOKEN_COLUMNS = {"failure_origin_target_run_id", "failure_origin_before_marker"}
SCOPES_BEFORE_107 = ("new", "edit", "workflow_decide", "review", "test_run", "workflow_sequence_edit",
                     "resolve_conflict", "chat")
NEW_SCOPE = "failure_origin_review"
SCOPES_AFTER_107 = SCOPES_BEFORE_107 + (NEW_SCOPE,)
REFUSED_AFTER_107 = ("resolve_base_dirty", "not_a_scope")   # the first one only arrives with the next file
EXPECTED_OUTCOMES = {**{scope: None for scope in SCOPES_AFTER_107},
                     **{scope: pg_seed.CHECK_VIOLATION for scope in REFUSED_AFTER_107}}


@pytest.fixture
def before_107(tmp_path):
    if testdb.db_kind() != "postgres":
        pytest.skip("PostgreSQL-only repair file")
    with migration_seed.migrated_before("postgres", tmp_path, pg_seed.TOKENS_FILE) as scratch:
        pg_seed.add_token_owner(scratch)
        yield scratch


def assert_new_scope_is_refused(scratch):
    assert pg_seed.token_refusal(scratch, "before-107-probe", NEW_SCOPE) == pg_seed.CHECK_VIOLATION


def assert_converged(scratch):
    checks = pg_seed.scope_checks(scratch)

    assert list(checks) == ["tokens_action_scope_check"]
    assert TOKEN_COLUMNS <= scratch.schema()["tables"]["tokens"]
    assert pg_seed.scope_outcomes(scratch, SCOPES_AFTER_107 + REFUSED_AFTER_107) == EXPECTED_OUTCOMES


def test_database_with_the_usual_check_converges(before_107):
    assert_new_scope_is_refused(before_107)

    before_107.run_migration_file(pg_seed.TOKENS_FILE)

    assert_converged(before_107)


def test_database_without_any_scope_check_does_not_fail(before_107):
    pg_seed.drop_scope_checks(before_107)
    assert pg_seed.scope_checks(before_107) == {}

    before_107.run_migration_file(pg_seed.TOKENS_FILE)

    assert_converged(before_107)


def test_check_under_another_name_is_replaced_and_not_left_beside_the_new_one(before_107):
    pg_seed.rename_scope_check(before_107, pg_seed.LEGACY_CHECK_NAME)
    assert_new_scope_is_refused(before_107)

    before_107.run_migration_file(pg_seed.TOKENS_FILE)

    assert pg_seed.LEGACY_CHECK_NAME not in pg_seed.token_checks(before_107)
    assert_converged(before_107)


def test_check_on_another_column_is_left_alone(before_107):
    pg_seed.add_unrelated_check(before_107)

    before_107.run_migration_file(pg_seed.TOKENS_FILE)

    assert pg_seed.UNRELATED_CHECK_NAME in pg_seed.token_checks(before_107)
    assert pg_seed.token_refusal(before_107, "", "edit") == pg_seed.CHECK_VIOLATION   # the other CHECK still refuses
    assert_converged(before_107)
