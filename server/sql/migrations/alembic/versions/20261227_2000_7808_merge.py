"""merge"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261227_2000_7808'
down_revision = ('20261227_0957_a1b3', '20261227_1019_a9d5')
rollback = "restore"

sqlite = []
mysql = []
postgres = []


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
