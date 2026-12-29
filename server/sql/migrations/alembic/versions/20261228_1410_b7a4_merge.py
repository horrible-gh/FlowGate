"""merge"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261228_1410_b7a4'
down_revision = ('20261228_0110_al06', '20261228_1000_m6r2')
rollback = "restore"

sqlite = []
mysql = []
postgres = []


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
