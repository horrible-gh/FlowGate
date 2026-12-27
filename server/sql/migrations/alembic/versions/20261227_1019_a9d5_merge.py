"""merge"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261227_1019_a9d5'
down_revision = ('20261226_1450_f7k3', '20261226_2034_a641')
rollback = "restore"

sqlite = []
mysql = []
postgres = []


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
