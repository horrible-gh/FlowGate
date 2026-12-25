"""merge"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261225_0850_85ea'
down_revision = ('20261224_1650_7s2f', '20261225_0735_a4c1')
rollback = "restore"

sqlite = []
mysql = []
postgres = []


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
