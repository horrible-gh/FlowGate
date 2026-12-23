"""``tools/db_perf_baseline.py``: made data, a refused foreign database, a measurement and its verdict on SQLite."""
import copy
import json
import shutil
from pathlib import Path

import pytest

from testkit import db
from tools import db_perf_baseline as tool

ROWS = {"documents": 200, "revisions": 500, "turns": 1200, "ai_runs": 200, "events": 6000}
ROW_OPTIONS = [part for name, count in ROWS.items() for part in (f"--{name.replace('_', '-')}", str(count))]
REPEATS = tool.ROUND_CALLS + 1


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """Two databases filled from one schema: one in a single run, one stopped after every batch."""
    folder = tmp_path_factory.mktemp("perf")
    whole, pieces = folder / "whole.db", folder / "pieces.db"
    assert tool.main(["data", "--sqlite", str(whole), "--table", "schema", "--seed", "7", *ROW_OPTIONS]) == 0
    shutil.copyfile(whole, pieces)
    assert tool.main(["data", "--sqlite", str(whole)]) == 0
    runs = 0
    while runs < 40 and tool.owned_plan(tool.SqliteTarget(str(pieces)))[1]["done"].get("finish") is None:
        assert tool.main(["data", "--sqlite", str(pieces), "--max-seconds", "0"]) == 0
        runs += 1
    return whole, pieces, runs


@pytest.fixture(scope="module")
def measured(made, tmp_path_factory):
    """``(database, JSON)`` of one measurement of two rounds, taken on a copy so that ``made`` keeps its rows."""
    folder = tmp_path_factory.mktemp("measured")
    database, out = folder / "measured.db", folder / "before.json"
    shutil.copyfile(made[0], database)
    assert tool.main(measure_command(database, out)) == 0
    assert tool.main(measure_command(database, out)) == 2
    return database, json.loads(out.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def result(measured):
    return measured[1]


def measure_command(database: Path, out: Path) -> list:
    return ["measure", "--sqlite", str(database), "--out", str(out), "--repeats", str(REPEATS), "--starts", "1",
            "--commit", "here"]


def contents(path: Path) -> dict:
    backend = db.open_sqlite_backend(path)
    return {table: backend.fetch_all(f"SELECT * FROM {table}") for table in tool.Rows(7, ROWS).tables}


def test_same_seed_gives_the_same_rows_also_after_interruptions(made):
    whole, pieces, runs = made

    assert runs > len(tool.STEPS) - 1
    assert contents(whole) == contents(pieces)


def test_every_table_holds_the_asked_number_of_rows(made):
    counts = {table: len(rows) for table, rows in contents(made[0]).items()}

    assert {table: counts[table] for table in ("documents", "document_revisions", "conversation_turns",
                                               "ai_invoke_runs", "events")} == {
        "documents": 200, "document_revisions": 500, "conversation_turns": 1200, "ai_invoke_runs": 200, "events": 6000}


def test_every_reference_leads_to_a_row(made):
    assert db.open_sqlite_backend(made[0]).fetch_all("PRAGMA foreign_key_check") == []


def test_another_seed_gives_other_rows():
    first, second = tool.Rows(7, ROWS), tool.Rows(8, ROWS)

    for table in ("documents", "document_revisions", "conversation_turns", "ai_invoke_runs", "events"):
        assert first.tables[table][2](3) == tool.Rows(7, ROWS).tables[table][2](3)
        assert first.tables[table][2](3) != second.tables[table][2](3)


@pytest.mark.parametrize("option", [["--seed", "8"], ["--turns", "1201"]])
def test_other_values_for_made_data_are_refused(made, option, capsys):
    assert tool.main(["data", "--sqlite", str(made[0]), *option]) == 2
    assert f"another value of: {option[0].strip('-')}" in capsys.readouterr().err


def test_step_before_the_ones_it_needs_is_refused_and_leaves_no_file(tmp_path, capsys):
    path = tmp_path / "new.db"

    assert tool.main(["data", "--sqlite", str(path), "--table", "documents"]) == 2
    assert "schema, users, projects" in capsys.readouterr().err
    assert not path.exists()


def foreign_database(path: Path) -> None:
    db.open_sqlite_backend(path).execute("CREATE TABLE notes (body TEXT)")


def foreign_file(path: Path) -> None:
    path.write_text("not a database " * 100, encoding="utf-8")


@pytest.mark.parametrize("make", [foreign_database, foreign_file])
def test_database_of_another_use_is_not_written(tmp_path, make):
    path, out = tmp_path / "other.db", tmp_path / "result.json"
    make(path)
    before = path.read_bytes()

    assert tool.main(["data", "--sqlite", str(path)]) == 2
    assert tool.main(["measure", "--sqlite", str(path), "--out", str(out)]) == 2
    assert path.read_bytes() == before
    assert [file.name for file in tmp_path.iterdir()] == ["other.db"]


@pytest.mark.parametrize("command", [["data"], ["measure", "--out", "result.json"]])
def test_database_has_no_default(command):
    with pytest.raises(SystemExit) as stopped:
        tool.main(command)

    assert stopped.value.code == 2


@pytest.mark.parametrize("url", ["postgresql://me:hidden@db.example", "postgresql://me:hidden@db.example:port/perf",
                                 "mysql://me:hidden@db.example/perf", "postgresql://me:hidden@db.example/perf?a=b"])
def test_refused_postgres_address_is_not_repeated(url, capsys):
    assert tool.main(["data", "--postgres", url]) == 2

    captured = capsys.readouterr()
    assert "--postgres must look like" in captured.err
    assert "hidden" not in captured.out + captured.err and "db.example" not in captured.out + captured.err


def test_measurement_records_its_conditions_and_every_request(result):
    assert result["commit"] == "here" and result["machine"]["cores"] >= 1
    assert result["database"]["kind"] == "sqlite" and result["database"]["version"]
    assert result["seed"] == 7 and result["rows"] == ROWS and result["data_bytes"] > 0
    assert result["table_rows"]["events"] == ROWS["events"]
    assert set(result["requests"]) == set(tool.REQUESTS)
    for request in result["requests"].values():
        assert len(request["times_ms"]) == len(request["query_counts"]) == REPEATS and min(request["query_counts"]) > 0
        assert 0 < request["median_ms"] <= request["p95_ms"]
    assert len(result["startup"]["times_ms"]) == 1 and result["startup"]["median_ms"] > 0


def effects(database: Path) -> dict:
    """What a measurement leaves behind, without the times and the random identifiers."""
    backend = db.open_sqlite_backend(database)
    tables = [*tool.Rows(7, ROWS).tables, "auth_sessions"]
    return {"rows": {table: len(backend.fetch_all(f"SELECT * FROM {table}")) for table in tables},
            "documents": backend.fetch_all("SELECT doc_id, revision_no FROM documents ORDER BY doc_id"),
            "revisions": backend.fetch_all("SELECT doc_id, revision_no, edit_reason FROM document_revisions "
                                           "ORDER BY doc_id, revision_no"),
            "turns": backend.fetch_all("SELECT doc_id, seq, body, idempotency_key FROM conversation_turns "
                                       "ORDER BY doc_id, seq")}


def test_measurement_stopped_after_every_round_sends_the_same_requests_as_a_whole_one(made, measured, tmp_path):
    database, out = tmp_path / "pieces.db", tmp_path / "pieces.json"
    shutil.copyfile(made[0], database)
    command = [*measure_command(database, out), "--max-seconds", "0"]
    whole_database, whole = measured

    left = []
    for _ in range(3):
        assert tool.main(command) == 0
        pieces = json.loads(out.read_text(encoding="utf-8"))
        left.append(tool.unmeasured(pieces))
        if left[-1]:
            assert verdict(tmp_path, whole, pieces) == 2

    assert left == [[*tool.REQUESTS, "startup"], ["startup"], []]
    assert effects(database) == effects(whole_database)
    assert effects(database)["rows"]["conversation_turns"] == ROWS["turns"] + 2 * tool.WARM_UP + REPEATS
    assert ({name: request["query_counts"] for name, request in pieces["requests"].items()}
            == {name: request["query_counts"] for name, request in whole["requests"].items()})


class BreakingTarget(tool.SqliteTarget):
    def server_settings(self) -> dict:
        raise RuntimeError("broken off")


def test_round_that_broke_off_is_not_repeated(made, result, tmp_path, capsys):
    database, out, broken = tmp_path / "broken.db", tmp_path / "broken.json", copy.deepcopy(result)
    shutil.copyfile(made[0], database)
    broken.update(rounds_started=0, startup={"times_ms": []},
                  requests={name: {"times_ms": [], "query_counts": []} for name in tool.REQUESTS})
    with pytest.raises(RuntimeError, match="broken off"):
        tool.measure_requests(BreakingTarget(str(database)), tool.Rows(7, ROWS), broken, out, 0)
    before = database.read_bytes()

    assert tool.main(measure_command(database, out)) == 2
    assert "fresh copy of the database" in capsys.readouterr().err
    assert database.read_bytes() == before


def test_held_clock_stands_still_only_for_the_modules_of_the_server():
    ticks, held = iter(range(100, 200)), []
    clock = tool.holding_clock(lambda: next(ticks), held)

    def read_by(module: str) -> int:
        return eval("clock()", {"__name__": module, "clock": clock})

    assert [read_by("flowgate.shared.ttl_cache"), read_by("asyncio.base_events")] == [100, 101]
    held.append(7)
    assert [read_by("flowgate.shared.ttl_cache"), read_by("asyncio.base_events")] == [7, 102]
    held.clear()
    assert read_by("flowgate.shared.ttl_cache") == 103


def verdict(tmp_path, before: dict, after: dict) -> int:
    paths = [tmp_path / "before.json", tmp_path / "after.json"]
    for path, content in zip(paths, (before, after)):
        path.write_text(json.dumps(content), encoding="utf-8")
    return tool.main(["compare", *map(str, paths)])


def test_result_passes_against_itself_and_when_a_tenth_slower(result, tmp_path):
    slower = copy.deepcopy(result)
    for part in (*slower["requests"].values(), slower["startup"]):
        part["median_ms"] *= 1.09

    assert verdict(tmp_path, result, result) == 0
    assert verdict(tmp_path, result, slower) == 0


def slower_request(after):
    after["requests"]["turn_list"]["median_ms"] *= 1.11


def one_more_query_in_one_call(after):
    counts = after["requests"]["document_read"]["query_counts"]
    counts[0] -= 1
    counts[1] += 1


def slower_start(after):
    after["startup"]["median_ms"] *= 1.11


@pytest.mark.parametrize("change, name", [(slower_request, "turn_list median ms"),
                                          (one_more_query_in_one_call, "document_read queries, more in call 2:"),
                                          (slower_start, "startup median ms")])
def test_result_over_a_limit_fails_and_names_it(result, tmp_path, capsys, change, name):
    after = copy.deepcopy(result)
    change(after)

    assert verdict(tmp_path, result, after) == 1
    assert [line for line in capsys.readouterr().out.splitlines() if line.startswith("FAIL  ")][0].startswith(
        f"FAIL  {name}")


@pytest.mark.parametrize("part, name, value", [("machine", "name", "another"), ("database", "version", "0"),
                                               ("rows", "turns", 9), ("table_rows", "conversation_turns", 9)])
def test_results_of_other_conditions_are_not_compared(result, tmp_path, part, name, value):
    after = copy.deepcopy(result)
    after[part][name] = value

    assert verdict(tmp_path, result, after) == 2


def test_tool_does_not_name_the_migration_package():
    assert "sqloader" not in Path(tool.__file__).read_text(encoding="utf-8")
