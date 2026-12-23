"""A PostgreSQL backup, the copy restored from it, and the receipt for both."""
import json
import os
import shutil
import stat
import threading
from datetime import datetime, timedelta, timezone

import pytest

from db_migration.data_check import ReceiptRefused, SummaryError, back_up, check_receipt, compare, summary_path
from db_migration.errors import BackupError


@pytest.fixture
def dump(postgres, folder):
    path = folder / "x.dump"
    assert back_up(postgres.target, path) == summary_path(path)
    return path


@pytest.fixture
def receipt(dump, restored, folder):
    path = folder / "x.verified.json"
    assert compare(summary_path(dump), restored(dump).target, path).differences == ()
    return path


# The real pg_dump, with a pause before and after it that lasts until the test has seen writes in it.
PAUSING_DUMP = """#!/bin/sh
pause() {{
    : > "{folder}/$1"
    tries=0
    while [ ! -e "{folder}/$1.over" ] && [ $tries -lt 400 ]; do sleep 0.05; tries=$((tries + 1)); done
}}
pause before
"{program}" "$@"
code=$?
pause after
exit $code
"""


@pytest.mark.skipif(os.name == "nt", reason="the pausing pg_dump is a shell script")
def test_backup_made_while_others_write_is_the_same_after_its_restore(postgres, folder, restored, tmp_path,
                                                                      monkeypatch):
    program = tmp_path / "bin" / "pg_dump"
    program.parent.mkdir()
    program.write_text(PAUSING_DUMP.format(folder=tmp_path, program=shutil.which("pg_dump")), encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    stop, turns, failures = threading.Event(), {"before": 0, "after": 0}, []

    def write():
        try:
            while not stop.is_set():
                pauses = [name for name in turns if (tmp_path / name).exists()]
                postgres.add("counter", {"note": "zq7 again"})
                postgres.run("UPDATE item SET amount = coalesce(amount, 0) + 1", "DELETE FROM log WHERE other IS NULL")
                postgres.add("log", {"line": "zq7 again", "other": None})
                for name in pauses[-1:]:
                    turns[name] += 1
                    if turns[name] == 3:
                        (tmp_path / f"{name}.over").touch()
        except Exception as error:
            failures.append(error)

    writer = threading.Thread(target=write)
    writer.start()
    try:
        summary = back_up(postgres.target, folder / "busy.dump")
    finally:
        stop.set()
        writer.join(30)
    assert failures == [] and min(turns.values()) >= 3

    copy = restored(folder / "busy.dump")

    assert compare(summary, copy.target).differences == ()
    assert copy.value("SELECT count(*) FROM counter") + 6 <= postgres.value("SELECT count(*) FROM counter")
    assert "sequence counter_id_seq: another next number" in compare(summary, postgres.target).differences
    assert "zq7" not in summary.read_text(encoding="utf-8")


def test_whole_installation_is_the_same_after_its_restore(latest, folder, restored):
    if latest.kind != "postgres":
        pytest.skip("only PostgreSQL is backed up here")
    summary = back_up(latest.target, folder / "installation.dump")

    found = compare(summary, restored(folder / "installation.dump").target)

    assert found.differences == () and found.tables > 200


def test_unused_and_stepping_sequences_are_the_same_after_the_restore(postgres, folder, restored):
    postgres.run("CREATE SEQUENCE unused", 'CREATE SEQUENCE "Odd "".name" INCREMENT 5 START 7',
                 "CREATE TABLE numbered (id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY)")
    postgres.value("""SELECT nextval('"Odd "".name"')""")
    summary = back_up(postgres.target, folder / "x.dump")
    copy = restored(folder / "x.dump")
    assert compare(summary, copy.target).differences == ()

    copy.run("SELECT nextval('unused')")

    assert compare(summary, copy.target).differences == ("sequence unused: another next number",)


def test_sequences_that_go_on_with_the_same_number_are_the_same(postgres, folder, restored):
    postgres.run("CREATE SEQUENCE falling INCREMENT -1 MINVALUE -2 CYCLE", "CREATE SEQUENCE ended MAXVALUE 2")
    for name in ("falling", "falling", "ended", "ended"):
        postgres.value(f"SELECT nextval('{name}')")
    summary = back_up(postgres.target, folder / "x.dump")
    copy = restored(folder / "x.dump")
    copy.run("ALTER SEQUENCE falling RESTART WITH -1")
    assert compare(summary, copy.target).differences == ()

    copy.run("ALTER SEQUENCE ended MAXVALUE 3")

    assert compare(summary, copy.target).differences == ("sequence ended: another next number",)
    assert postgres.value("SELECT nextval('falling')") == copy.value("SELECT nextval('falling')") == -1


@pytest.mark.parametrize("change, following", [("MAXVALUE 2 CYCLE", 1), ("MAXVALUE 2 MINVALUE -5 CYCLE", -5)])
def test_copy_whose_sequence_starts_over_gets_no_receipt(postgres, dump, restored, folder, change, following):
    copy = restored(dump)
    copy.run(f"ALTER SEQUENCE counter_id_seq {change}")

    found = compare(summary_path(dump), copy.target, folder / "no.json")

    assert found.differences == ("sequence counter_id_seq: another next number",)
    assert not (folder / "no.json").exists()
    numbers = [database.value("SELECT nextval('counter_id_seq')") for database in (postgres, copy)]
    assert numbers == [3, following]


def test_copy_with_a_row_that_only_a_full_match_refuses_gets_no_receipt(postgres, folder, restored):
    postgres.run("CREATE TABLE pair (a INTEGER, b INTEGER, PRIMARY KEY (a, b))",
                 "CREATE TABLE half (id INTEGER PRIMARY KEY, a INTEGER, b INTEGER, "
                 "CONSTRAINT half_pair FOREIGN KEY (a, b) REFERENCES pair (a, b))")
    postgres.add("pair", {"a": 1, "b": 1})
    postgres.add("half", {"id": 1, "a": 1, "b": 1}, {"id": 2, "a": 7707, "b": None}, {"id": 3, "a": None, "b": None})
    summary = back_up(postgres.target, folder / "x.dump")
    copy = restored(folder / "x.dump")
    assert compare(summary, copy.target).differences == ()

    copy.run("ALTER TABLE half DROP CONSTRAINT half_pair",
             "ALTER TABLE half ADD CONSTRAINT half_pair FOREIGN KEY (a, b) REFERENCES pair (a, b) MATCH FULL NOT VALID")

    found = compare(summary, copy.target, folder / "no.json").differences
    assert found == ("foreign key half (a, b) -> pair: row '2' has no parent",)
    assert not (folder / "no.json").exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such file modes")
def test_backup_summary_and_receipt_are_private(dump, receipt, folder):
    files = {path: stat.S_IMODE(path.stat().st_mode) for path in folder.iterdir()}

    assert files == {dump: 0o600, summary_path(dump): 0o600, receipt: 0o600}


@pytest.mark.parametrize("taken", ["x.dump", "x.dump.digest.json"])
def test_backup_replaces_no_file(postgres, folder, taken):
    (folder / taken).write_text("made by another", encoding="utf-8")

    with pytest.raises(BackupError, match="exists already"):
        back_up(postgres.target, folder / "x.dump")

    assert [path.name for path in folder.iterdir()] == [taken]
    assert (folder / taken).read_text(encoding="utf-8") == "made by another"


@pytest.mark.skipif(os.name == "nt", reason="the stand-in is a shell script")
def test_failed_dump_leaves_no_file_and_shows_no_account_in_its_arguments(postgres, folder, tmp_path, monkeypatch):
    stand_in = tmp_path / "bin" / "pg_dump"
    stand_in.parent.mkdir()
    stand_in.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{tmp_path}/arguments'\n"
                        f"printf '%s' \"$PGDATABASE\" > '{tmp_path}/database'\n"
                        "for last; do :; done\necho half > \"${last#--file=}\"\necho 'disk full' >&2\nexit 1\n")
    stand_in.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stand_in.parent}{os.pathsep}{os.environ['PATH']}")

    with pytest.raises(BackupError, match="pg_dump failed: disk full"):
        back_up(postgres.target, folder / "x.dump")

    assert list(folder.iterdir()) == []
    arguments = (tmp_path / "arguments").read_text().splitlines()
    assert {argument.partition("=")[0] for argument in arguments} == {
        "--format", "--no-password", "--lock-wait-timeout", "--snapshot", "--file"}
    assert (tmp_path / "database").read_text() == postgres.target.database


def test_missing_client_tools_leave_no_file(postgres, folder, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(BackupError, match="pg_dump was not found"):
        back_up(postgres.target, folder / "x.dump")

    assert list(folder.iterdir()) == []


# ── receipt ──────────────────────────────────────────────────────────────────

def test_receipt_covers_the_source_while_only_its_data_changes(postgres, receipt):
    postgres.run("UPDATE item SET note = 'zq7 later'")

    assert check_receipt(receipt, postgres.target)["comparison"]["rows"] == 11
    assert "zq7" not in receipt.read_text(encoding="utf-8")


def test_copy_that_differs_gets_no_receipt(dump, restored, folder):
    copy = restored(dump)
    copy.run("UPDATE item SET note = 'zq7 later' WHERE code = 'a'")

    found = compare(summary_path(dump), copy.target, folder / "no.json")

    assert found.differences == ("table item, row 'a': note",)
    assert not (folder / "no.json").exists()


def test_source_itself_gets_no_receipt(postgres, dump, folder):
    with pytest.raises(SummaryError, match="is the database that was backed up"):
        compare(summary_path(dump), postgres.target, folder / "no.json")

    assert not (folder / "no.json").exists()


def test_receipt_is_refused_without_its_file_or_with_another_content(postgres, receipt, folder):
    with pytest.raises(ReceiptRefused, match="not a receipt"):
        check_receipt(folder / "gone.json", postgres.target)
    receipt.write_text(receipt.read_text(encoding="utf-8")[:-20], encoding="utf-8")
    with pytest.raises(ReceiptRefused, match="not a receipt"):
        check_receipt(receipt, postgres.target)


def test_receipt_is_refused_for_another_database(receipt, dump, restored):
    with pytest.raises(ReceiptRefused, match="from another database"):
        check_receipt(receipt, restored(dump).target)


def test_receipt_is_refused_when_the_backup_changed_or_is_gone(postgres, receipt, dump, restored, folder):
    copy = restored(dump)
    with open(dump, "ab") as file:
        file.write(b"\0")
    with pytest.raises(ReceiptRefused, match="has changed since it was made"):
        check_receipt(receipt, postgres.target)
    with pytest.raises(SummaryError, match="has changed since it was made"):
        compare(summary_path(dump), copy.target, folder / "no.json")

    dump.unlink()

    with pytest.raises(ReceiptRefused, match="cannot be read"):
        check_receipt(receipt, postgres.target)
    assert not (folder / "no.json").exists()


def test_receipt_ends_two_hours_after_the_backup(postgres, receipt):
    made = datetime.fromisoformat(json.loads(receipt.read_text(encoding="utf-8"))["made"])
    assert abs(datetime.now(timezone.utc) - made) < timedelta(minutes=5)
    check_receipt(receipt, postgres.target, now=made + timedelta(hours=2))

    for moment, reason in ((timedelta(hours=2, seconds=1), "more than 2 hours"), (-timedelta(seconds=1), "future")):
        with pytest.raises(ReceiptRefused, match=reason):
            check_receipt(receipt, postgres.target, now=made + moment)


STRUCTURE = {
    "column": "ALTER TABLE item ADD COLUMN size INTEGER", "default": "ALTER TABLE item ALTER note SET DEFAULT ''",
    "constraint": "ALTER TABLE item ADD CHECK (amount < 100)", "index": "CREATE INDEX item_note ON item (note)",
    "table": "CREATE TABLE extra (id INTEGER)", "view": "CREATE VIEW extra AS SELECT code FROM item",
    "sequence": "ALTER SEQUENCE counter_id_seq INCREMENT 2",
    "sequence without its column": "ALTER SEQUENCE counter_id_seq OWNED BY NONE",
    "sequence of another column": "ALTER SEQUENCE counter_id_seq OWNED BY counter.note",
    "sequence cache": "ALTER SEQUENCE counter_id_seq CACHE 5", "unlogged table": "ALTER TABLE log SET UNLOGGED",
    "table option": "ALTER TABLE log SET (fillfactor = 50)",
    "row security": "ALTER TABLE log ENABLE ROW LEVEL SECURITY", "policy": "CREATE POLICY own ON log USING (true)",
    "type": "CREATE TYPE mood AS ENUM ('calm')",
}


@pytest.mark.parametrize("statement", STRUCTURE.values(), ids=STRUCTURE.keys())
def test_receipt_is_refused_after_a_change_of_the_structure(postgres, receipt, statement):
    postgres.run(statement)

    with pytest.raises(ReceiptRefused, match="The structure of the database has changed"):
        check_receipt(receipt, postgres.target)


def test_receipt_is_refused_after_a_change_of_the_applied_files(postgres, receipt):
    postgres.add("migrations", {"filename": "zq7_002.sql"})

    with pytest.raises(ReceiptRefused, match="The rows of migrations have changed"):
        check_receipt(receipt, postgres.target)
