"""test case retest of"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261225_0735_a4c1'
down_revision = '20261224_0640_f693'
rollback = "code_ok"

# The case of an earlier test card that a case runs again under another label or title. Empty for every other case.
sqlite = ["ALTER TABLE test_cases ADD COLUMN retest_of TEXT"]
mysql = ["ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS retest_of VARCHAR(64) NULL"]
postgres = ["ALTER TABLE test_cases ADD COLUMN retest_of TEXT"]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
