"""tokens chat mode"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261226_1900_e7b3'
down_revision = '20261225_1525_c7d2'
rollback = "code_ok"

# The mode a chat token works in now: edit_once for the one answer of an edit-once, read_only / execute once the user
# narrowed the mode or the call ended. Empty for a token that still works as it was issued.
sqlite = ["ALTER TABLE tokens ADD COLUMN chat_mode TEXT"]
mysql = ["ALTER TABLE tokens ADD COLUMN IF NOT EXISTS chat_mode VARCHAR(16) NULL"]
postgres = ["ALTER TABLE tokens ADD COLUMN chat_mode TEXT"]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
