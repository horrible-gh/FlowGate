"""test case review judged source"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261225_1525_c7d2'
down_revision = '20261225_0735_a4c1'
rollback = "code_ok"

# The source a verdict was given on. Empty for a verdict given before this column, or on a source that was not measured.
sqlite = ["ALTER TABLE test_case_reviews ADD COLUMN judged_source TEXT"]
mysql = ["ALTER TABLE test_case_reviews ADD COLUMN IF NOT EXISTS judged_source LONGTEXT NULL"]
postgres = ["ALTER TABLE test_case_reviews ADD COLUMN judged_source TEXT"]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
