"""project commit style"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261229_1130_p6s3'
down_revision = '20261228_1410_b7a4'
rollback = "code_ok"

# project_settings  how the AI writes the commit messages of the project
#   commit_message_mode   'default' or 'custom' (no value: default)
#   commit_message_style  the written style; it stays while the mode is default
sqlite = [
    "ALTER TABLE project_settings ADD COLUMN commit_message_mode TEXT",
    "ALTER TABLE project_settings ADD COLUMN commit_message_style TEXT",
]

mysql = [
    "ALTER TABLE project_settings ADD COLUMN IF NOT EXISTS commit_message_mode VARCHAR(64) NULL",
    "ALTER TABLE project_settings ADD COLUMN IF NOT EXISTS commit_message_style TEXT NULL",
]

postgres = [
    "ALTER TABLE project_settings ADD COLUMN commit_message_mode TEXT",
    "ALTER TABLE project_settings ADD COLUMN commit_message_style TEXT",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
