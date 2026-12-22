"""``tools/db_data_check.py`` as a person runs it."""
import subprocess
import sys
from pathlib import Path

import pytest

from db_migration.data_check import check_receipt, save_summary, summary_path
from tools import db_data_check as tool

SERVER = Path(__file__).resolve().parents[3]


@pytest.fixture
def settings(database, monkeypatch):
    """The environment names the database under test, as the settings of a server would."""
    target = database.target
    values = {"DB_TYPE": target.kind, "DB_PATH": target.path, "DB_HOST": target.host, "DB_PORT": str(target.port),
              "DB_USER": target.user, "DB_PASSWORD": target.password, "DB_DATABASE": target.database, "DB_SCHEMA": ""}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return target


def test_script_compares_a_sqlite_file(database, summary):
    if database.kind != "sqlite":
        pytest.skip("--db names a SQLite file")

    def run(path):
        return subprocess.run([sys.executable, "tools/db_data_check.py", "compare", "--digest", str(summary),
                               "--db", str(path)], cwd=SERVER, capture_output=True, text=True, encoding="utf-8")

    same = run(database.target.path)
    database.run("UPDATE item SET note = 'zq7 later' WHERE code = 'a'")
    different = run(database.target.path)
    gone = run(f"{database.target.path}.gone")

    assert (same.returncode, different.returncode, gone.returncode) == (0, 78, 1), same.stderr + gone.stderr
    assert same.stdout.splitlines() == [f"DB target: {database.target.describe()}", "The same: 5 tables, 11 rows"]
    assert different.stdout.splitlines()[1:] == ["DIFFERENT: 1 findings", "  table item, row 'a': note"]
    assert "zq7" not in different.stdout + different.stderr


def test_sqlite_is_not_backed_up_here(database, settings, folder, capsys):
    if database.kind != "sqlite":
        pytest.skip("the settings of a SQLite installation")

    assert tool.main(["backup", "--file", str(folder / "x.dump")]) == 78
    assert tool.main(["backup", "--file", str(folder / "x.dump"), "--database", "other"]) == 78

    assert "Only a PostgreSQL database" in capsys.readouterr().err
    assert list(folder.iterdir()) == []


def test_backup_restore_comparison_and_receipt(postgres, settings, folder, restored, capsys):
    dump, receipt = folder / "x.dump", folder / "x.verified.json"
    compare = ["compare", "--digest", str(summary_path(dump)), "--receipt", str(receipt), "--database"]

    assert tool.main(["backup", "--file", str(dump)]) == 0
    copy = restored(dump)
    assert tool.main([*compare, settings.database]) == 78
    copy.run("UPDATE item SET note = 'zq7 later' WHERE code = 'a'")
    assert tool.main([*compare, copy.target.database]) == 78
    assert not receipt.exists()
    copy.run("UPDATE item SET note = 'zq7 first' WHERE code = 'a'", "CREATE TABLE alembic_version (version_num TEXT)")
    assert tool.main([*compare, copy.target.database]) == 0

    check_receipt(receipt, settings)
    shown = capsys.readouterr()
    assert shown.out.startswith(f"DB target: postgres:{settings.host}:{settings.port}/{settings.database} schema=")
    assert "Only in the database, as it may be: table alembic_version" in shown.out
    assert "zq7" not in shown.out + shown.err


def test_column_that_a_primary_key_only_includes_is_named_and_not_shown(postgres, settings, folder, capsys):
    foreign_key = "CONSTRAINT covered_parent FOREIGN KEY (parent_id) REFERENCES parent (id)"
    postgres.run("CREATE TABLE covered (id INTEGER, body TEXT, parent_id INTEGER, PRIMARY KEY (id) INCLUDE (body), "
                 f"{foreign_key})")
    postgres.add("covered", {"id": 1, "body": "zq7 secret", "parent_id": 1})
    summary = save_summary(settings, folder / "covered.json")

    postgres.run("ALTER TABLE covered DROP CONSTRAINT covered_parent",
                 "UPDATE covered SET body = 'zq7 other secret', parent_id = 7707",
                 f"ALTER TABLE covered ADD {foreign_key} NOT VALID")

    assert tool.main(["compare", "--digest", str(summary)]) == 78
    shown = capsys.readouterr()
    assert shown.out.splitlines()[1:] == [
        "DIFFERENT: 2 findings", "  table covered, row '1': body, parent_id",
        "  foreign key covered (parent_id) -> parent: row '1' has no parent"]
    assert "zq7" not in shown.out + shown.err + summary.read_text(encoding="utf-8")


def test_other_schema_than_the_configured_one_stops_the_backup(postgres, settings, folder, monkeypatch, capsys):
    monkeypatch.setenv("DB_SCHEMA", "elsewhere")

    assert tool.main(["backup", "--file", str(folder / "x.dump")]) == 78

    assert "DB_SCHEMA=elsewhere" in capsys.readouterr().err
    assert list(folder.iterdir()) == []
