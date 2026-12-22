"""Values that look alike, engine by engine, and the files a summary is kept in."""
import os
import stat
from pathlib import Path

import pytest

from db_migration.data_check import SummaryError, compare, save_summary
from db_migration.errors import BackupError, DatabaseUnavailable, UnreadableDatabase
from db_migration.target import Target

ONLY_VALUE = ("table loose, row 1: value",)
SQLITE_VALUES = {
    "number and text": ("1", "'1'"),
    "whole number and fraction": ("1", "1.0"),
    "text and bytes": ("'zq7'", "x'7a7137'"),
    "texts that are not UTF-8": ("CAST(x'7a7137ff' AS TEXT)", "CAST(x'7a7137fe' AS TEXT)"),
    "text after a zero character": ("CAST(x'7a713700' AS TEXT)", "'zq7'"),
}


@pytest.mark.parametrize("before, after", SQLITE_VALUES.values(), ids=SQLITE_VALUES.keys())
def test_sqlite_values_that_look_alike_differ(empty, folder, before, after):
    if empty.kind != "sqlite":
        pytest.skip("a column without a type")
    empty.run("CREATE TABLE loose (id INTEGER PRIMARY KEY, value)")
    empty.add("loose", {"id": 1, "value": None})
    empty.run(f"UPDATE loose SET value = {before}")
    summary = save_summary(empty.target, folder / "loose.json")
    assert compare(summary, empty.target).differences == ()

    empty.run(f"UPDATE loose SET value = {after}")

    assert compare(summary, empty.target).differences == ONLY_VALUE


POSTGRES_VALUES = {
    "timestamptz": ("2026-01-02 03:04:05.000001+00", "2026-01-02 03:04:05.000002+00"),
    "interval": ("1 day", "24 hours"), "numeric": ("1.0", "1.00"),
    "double precision": ("0.1", "0.10000000000000002"), "bytea": ("\\x00", "\\x0000"),
    "jsonb": ('{"a": null}', "{}"), "text[]": ("{NULL}", '{"NULL"}'), "boolean": ("true", "false"),
}


@pytest.mark.parametrize("kind", POSTGRES_VALUES)
def test_postgres_values_that_look_alike_differ_under_any_setting(empty, folder, kind):
    if empty.kind != "postgres":
        pytest.skip("types of PostgreSQL")
    before, after = POSTGRES_VALUES[kind]
    empty.run(f"CREATE TABLE typed (id INTEGER PRIMARY KEY, value {kind})")
    empty.add("typed", {"id": 1})
    empty.run(f"UPDATE typed SET value = '{before}'")
    summary = save_summary(empty.target, folder / "typed.json")
    name = empty.target.database
    empty.run(*(f'ALTER DATABASE "{name}" SET {setting}' for setting in (
        "DateStyle = 'German'", "TimeZone = 'Asia/Seoul'", "IntervalStyle = 'iso_8601'", "extra_float_digits = -5",
        "bytea_output = 'escape'")))
    assert compare(summary, empty.target).differences == ()

    empty.run(f"UPDATE typed SET value = '{after}'")

    assert compare(summary, empty.target).differences == ("table typed, row '1': value",)


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such file modes")
def test_summary_is_private(summary):
    assert stat.S_IMODE(summary.stat().st_mode) == 0o600


def test_existing_file_is_not_replaced(database, folder):
    taken = folder / "taken.json"
    taken.write_text("made by another", encoding="utf-8")

    with pytest.raises(BackupError, match="exists already"):
        save_summary(database.target, taken)

    assert taken.read_text(encoding="utf-8") == "made by another"
    assert list(folder.iterdir()) == [taken]


def test_unreadable_database_leaves_no_file_and_shows_no_value(empty, folder):
    if empty.kind != "sqlite":
        pytest.skip("a damaged file")
    empty.run("CREATE TABLE large (id INTEGER PRIMARY KEY, body TEXT)")
    empty.add("large", *({"id": number, "body": "zq7 " * 100} for number in range(500)))
    path = Path(empty.target.path)
    content = bytearray(path.read_bytes())
    content[len(content) // 2:] = b"\xff" * (len(content) - len(content) // 2)
    path.write_bytes(content)

    with pytest.raises(UnreadableDatabase) as failure:
        save_summary(empty.target, folder / "damaged.json")

    assert "zq7" not in str(failure.value)
    assert list(folder.iterdir()) == []


def test_missing_sqlite_file_is_not_made(tmp_path, folder):
    target = Target("sqlite", path=str(tmp_path / "gone.db"))

    with pytest.raises(DatabaseUnavailable):
        save_summary(target, folder / "gone.json")

    assert not os.path.exists(target.path) and list(folder.iterdir()) == []


def test_incomplete_summary_is_refused(database, summary):
    text = summary.read_text(encoding="utf-8")

    for content in ("", text[:len(text) // 2], text[:-10], "{}"):
        summary.write_text(content, encoding="utf-8")
        with pytest.raises(SummaryError, match="not a complete summary"):
            compare(summary, database.target)


def test_summary_of_another_engine_is_refused(database, summary):
    other = Target("postgres" if database.kind == "sqlite" else "sqlite", path="x.db", database="x")

    with pytest.raises(SummaryError, match="another kind"):
        compare(summary, other)


def test_comparison_leaves_nothing_behind(database, summary, differences, folder):
    database.run("UPDATE item SET note = 'zq7 later'")

    assert len(differences()) == 3
    assert list(folder.iterdir()) == [summary]
