"""${message}"""
from alembic import op

from db_migration.statements import run_statements

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
rollback = "restore"

sqlite = []
mysql = []
postgres = []


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
