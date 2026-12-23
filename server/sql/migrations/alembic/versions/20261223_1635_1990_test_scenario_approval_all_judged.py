"""test scenario approval all judged"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261223_1635_1990'
down_revision = 'baseline'
rollback = "restore"

sqlite = [
    """
CREATE TABLE test_scenario_approvals_new (
    snapshot_id    TEXT    PRIMARY KEY,
    scenario_id    TEXT    NOT NULL REFERENCES test_scenarios(scenario_id),
    change_seq     INTEGER NOT NULL CHECK (change_seq >= 0),
    approval_kind  TEXT    NOT NULL CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review',
                                                             'all_judged', 'human', 'migrated')),
    cases          TEXT    NOT NULL,
    approved_by    TEXT,
    approved_at    TEXT    NOT NULL
)
""",
    """
INSERT INTO test_scenario_approvals_new
    (snapshot_id, scenario_id, change_seq, approval_kind, cases, approved_by, approved_at)
SELECT snapshot_id, scenario_id, change_seq, approval_kind, cases, approved_by, approved_at
FROM test_scenario_approvals
""",
    "DROP TABLE test_scenario_approvals",
    "ALTER TABLE test_scenario_approvals_new RENAME TO test_scenario_approvals",
    "CREATE INDEX idx_test_scenario_approvals_scenario ON test_scenario_approvals(scenario_id, approved_at)",
]
# One ALTER TABLE, so that a run that is cut off leaves the old CHECK or the new one and can be repeated.
mysql = [
    """
ALTER TABLE test_scenario_approvals
    DROP CONSTRAINT test_scenario_approvals_approval_kind_check,
    ADD CONSTRAINT test_scenario_approvals_approval_kind_check
        CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review', 'all_judged', 'human',
                                 'migrated'))
""",
]
postgres = [
    """
ALTER TABLE test_scenario_approvals
    DROP CONSTRAINT test_scenario_approvals_approval_kind_check,
    ADD CONSTRAINT test_scenario_approvals_approval_kind_check
        CHECK (approval_kind IN ('review_pass', 'review_exhausted_continue', 'no_review', 'all_judged', 'human',
                                 'migrated'))
""",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
