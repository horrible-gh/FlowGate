"""merge"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261226_2034_a641'
down_revision = ('20261226_1500_e8k4', '20261226_1900_e7b3')
rollback = "restore"

sqlite = []
mysql = []
postgres = []


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
