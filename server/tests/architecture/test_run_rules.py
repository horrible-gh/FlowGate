"""Run rules: changed path to test folder, worker slots, parallel distribution, the run tool."""
import importlib.util
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from testkit import rules
from testkit.plugin import selection, slots

SERVER = Path(__file__).resolve().parents[2]
TESTS = SERVER / "tests"
TEST_RUN = SERVER.parent / "tools" / "test_run.py"


@pytest.fixture(scope="module")
def tool():
    """``tools/test_run.py`` as a module, loaded from its path."""
    spec = importlib.util.spec_from_file_location("flowgate_test_run_tool", TEST_RUN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

FOLDERS = {
    "flowgate/flow/graph/run/stop.py": "flow/graph",
    "server/flowgate/flow/graph/run/stop.py": "flow/graph",
    "flowgate\\ai\\invoke\\engine\\runtime.py": "ai/invoke",
    "flowgate/flow/graph": "flow/graph",
    "flowgate/shared/slug.py": "shared",
    "flowgate/card_commands/handlers/run.py": "card_commands",
    "flowgate/app/startup.py": "boot",
    "routers/main.py": "boot",
    "config.py": "boot",
    "sql/migrations/sqlite/0001_init.sql": "migrations",
    "tests/testkit/db.py": "architecture",
    "tests/flow/graph/test_draft.py": "flow/graph/test_draft.py",
}


@pytest.mark.parametrize("changed", sorted(FOLDERS))
def test_changed_path_maps_to_its_test_folder(changed):
    assert selection.folder_for(changed, SERVER) == TESTS / FOLDERS[changed]


@pytest.mark.parametrize("changed", ["", "/abs/flowgate/x.py", "../client/src/a.ts", "C:/flowgate/x.py"])
def test_path_outside_the_server_is_rejected(changed):
    with pytest.raises(ValueError):
        selection.server_relative(changed)


def test_changed_paths_resolve_to_existing_folders_once():
    resolved = selection.resolve_changed("tests/testkit/db.py, tests/testkit/app.py,tests/architecture", SERVER)

    assert resolved == [TESTS / "architecture"]


def test_changed_path_without_a_test_folder_is_an_error(tmp_path):
    (tmp_path / "tests").mkdir()

    with pytest.raises(ValueError, match="tests/flow/graph does not exist"):
        selection.resolve_changed("flowgate/flow/graph/run/stop.py", tmp_path)
    with pytest.raises(ValueError, match="at least one path"):
        selection.resolve_changed(" , ", tmp_path)


def make_pool(tmp_path, size: int) -> Path:
    for index in range(size):
        (tmp_path / f"slot-{index}").write_bytes(b"")
    return tmp_path


def release(taken) -> None:
    for _index, handle in taken:
        handle.close()


def test_slots_are_taken_once_and_freed_on_release(tmp_path):
    pool = make_pool(tmp_path, 3)

    first = slots.take_slots(pool, 3, 2)
    second = slots.take_slots(pool, 3, 2)
    none_left = slots.take_slots(pool, 3, 1)
    try:
        assert [index for index, _handle in first] == [0, 1]
        assert [index for index, _handle in second] == [2]
        assert none_left == []
    finally:
        release(first + second)

    again = slots.take_slots(pool, 3, 3)
    try:
        assert len(again) == 3
    finally:
        release(again)


def test_handed_over_slot_is_tried_first(tmp_path):
    taken = slots.take_slots(make_pool(tmp_path, 3), 3, 1, first=2)
    try:
        assert [index for index, _handle in taken] == [2]
    finally:
        release(taken)


def test_slot_pool_is_read_from_the_self_check_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(slots.SLOT_DIR_ENV, str(tmp_path))
    monkeypatch.setenv(slots.SLOTS_ENV, "4")
    assert slots.slot_pool() == (tmp_path, 4)

    monkeypatch.setenv(slots.SLOTS_ENV, "0")
    assert slots.slot_pool() is None
    monkeypatch.setenv(slots.SLOTS_ENV, "many")
    assert slots.slot_pool() is None
    monkeypatch.setenv(slots.SLOTS_ENV, "4")
    monkeypatch.setenv(slots.SLOT_DIR_ENV, str(tmp_path / "missing"))
    assert slots.slot_pool() is None
    monkeypatch.delenv(slots.SLOT_DIR_ENV)
    assert slots.slot_pool() is None


@pytest.mark.parametrize("workers, dist", [(None, "load"), (0, "load"), (4, "loadfile"), (4, "loadscope"), (4, "no")])
def test_distribution_that_keeps_a_file_on_one_worker_is_accepted(workers, dist):
    assert slots.dist_mode_problem(workers, dist) is None


@pytest.mark.parametrize("dist", ["load", "worksteal", "each"])
def test_distribution_that_splits_a_file_is_rejected(dist):
    assert "a test file must stay on one worker" in slots.dist_mode_problem(4, dist)


def run_tool(*args, **settings):
    env = {name: value for name, value in os.environ.items() if not name.endswith("_TEST_DSN")}
    return subprocess.run([sys.executable, str(TEST_RUN), *args], cwd=str(SERVER.parent), env={**env, **settings},
                          capture_output=True, text=True, timeout=60)


def plan(*args, **settings) -> dict:
    done = run_tool(*args, "--plan", **settings)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_tool_runs_the_named_folder_with_the_file_limit():
    planned = plan("server/tests/architecture")

    assert "tests/architecture/test_run_rules.py" in planned["files"]
    assert all(name.startswith("tests/architecture/") for name in planned["files"])
    assert planned["limit_seconds"] == 120
    assert planned["workers"] is None and planned["db"] == "sqlite"
    assert "--fg-file-limit=120" in planned["command"]


def test_tool_runs_one_named_file():
    assert plan("server/tests/architecture/test_run_rules.py")["files"] == ["tests/architecture/test_run_rules.py"]


@pytest.mark.parametrize("db, dsn_name", [
    ("postgres", "FLOWGATE_PG_TEST_DSN"), ("mysql", "FLOWGATE_MYSQL_TEST_DSN"),
    ("postgres", "PG_TEST_DSN"), ("mysql", "MYSQL_TEST_DSN")])
def test_tool_runs_one_named_file_on_the_named_database(db, dsn_name):
    name = "server/tests/architecture/test_run_rules.py"
    planned = plan(name, f"--db={db}", **{dsn_name: f"{db}://fg@localhost/flowgate"})

    assert planned["db"] == db and planned["workers"] is None
    assert planned["files"] == plan(name)["files"]


def test_tool_resolves_changed_paths_to_the_test_folder():
    assert plan("--changed=tests/testkit/db.py")["files"] == plan("server/tests/architecture")["files"]


def test_tool_accepts_the_earlier_sub_commands_and_options():
    done = run_tool("work", "--tier=fast", "server/tests/architecture", "--plan")

    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["files"] == plan("server/tests/architecture")["files"]
    assert "ignored" in done.stderr


def test_tool_all_selects_exactly_the_test_files_of_the_tree():
    planned = plan("--all")

    expected = sorted(path.relative_to(SERVER).as_posix() for path in rules.collect_test_files(TESTS))
    assert sorted(planned["files"]) == expected
    assert plan("verify", "--all")["files"] == planned["files"]


SHARDS = ("1/4", "2/4", "3/4", "4/4")


def test_shards_together_hold_every_test_file_once():
    parts = [plan("--all", f"--shard={shard}")["files"] for shard in SHARDS]

    joined = [name for part in parts for name in part]
    assert all(parts)
    assert len(joined) == len(set(joined))
    assert sorted(joined) == sorted(plan("--all")["files"])


@pytest.mark.parametrize("shard", SHARDS)
def test_shard_is_the_same_for_any_order_of_the_files(tool, shard):
    files = tool.expand([TESTS / "architecture", TESTS / "ai" / "source"])
    shuffled = random.Random(shard).sample(files, len(files))

    names = [tool.file_key(path) for path in tool.shard_files(shuffled, shard)]

    assert shuffled != files
    assert names == sorted(map(tool.file_key, files))[int(shard[0]) - 1::4]
    assert tool.shard_files(files, shard) == tool.shard_files(shuffled, shard)


def test_plan_names_the_shard_and_null_without_one():
    sharded = plan("--all", "--shard=2/4")
    on_a_database = plan("install", "--shard=2/4", "--db=postgres", "--db-backend=sqlalchemy",
                         PG_TEST_DSN="postgres://fg@localhost/flowgate")

    assert sharded["shard"] == on_a_database["shard"] == "2/4"
    assert on_a_database["files"] == sharded["files"] and on_a_database["db"] == "postgres"
    assert plan("--all")["shard"] is None
    assert plan("server/tests/architecture/test_run_rules.py")["shard"] is None


def test_tool_starts_pytest_with_the_server_root_as_the_only_added_import_path(tool):
    env = tool.child_env("postgres")
    command = tool.pytest_command([TESTS / "architecture"], 120, Path("times"), None, [])

    assert env["PYTHONPATH"].split(os.pathsep)[0] == str(SERVER)
    assert str(TESTS) not in env["PYTHONPATH"].split(os.pathsep)
    assert env["FLOWGATE_TEST_DB"] == "postgres"
    assert command[1:3] == [str(TEST_RUN), "--pytest-child"] and "-p" not in command


def test_address_named_without_the_prefix_reaches_the_tests_under_the_full_name(tool, monkeypatch):
    monkeypatch.delenv("FLOWGATE_PG_TEST_DSN", raising=False)
    monkeypatch.setenv("PG_TEST_DSN", "postgres://fg@localhost/short")
    assert tool.child_env("postgres")["FLOWGATE_PG_TEST_DSN"] == "postgres://fg@localhost/short"
    assert "FLOWGATE_PG_TEST_DSN" not in tool.child_env("sqlite")

    monkeypatch.setenv("FLOWGATE_PG_TEST_DSN", "postgres://fg@localhost/full")
    assert tool.child_env("postgres")["FLOWGATE_PG_TEST_DSN"] == "postgres://fg@localhost/full"


def test_backend_option_sets_the_switch_and_its_absence_keeps_the_callers(tool, monkeypatch):
    monkeypatch.setenv("FLOWGATE_TEST_DB_BACKEND", "of-the-caller")

    assert tool.child_env("sqlite", "sqlalchemy")["FLOWGATE_TEST_DB_BACKEND"] == "sqlalchemy"
    assert tool.child_env("sqlite", "")["FLOWGATE_TEST_DB_BACKEND"] == ""
    assert tool.child_env("sqlite")["FLOWGATE_TEST_DB_BACKEND"] == "of-the-caller"


AREAS = {
    "git.merge": ("infra/git", "delivery/gate"),
    "git.integration_conflicts.3": ("infra/git", "delivery/gate"),
    "git.worktree": ("infra/git",),
    "gate.run_resume_2": ("delivery/gate",),
    "conversation.question.api": ("workspace/question",),
    "graph.run": ("flow/graph",),
    "card.settings.retry_review.1": ("flow/card",),
    "platform.auth": ("account/identity",),
    "db": ("infra/db",),
}


@pytest.mark.parametrize("area", sorted(AREAS))
def test_area_name_of_the_earlier_runner_maps_to_its_test_folders(tool, area):
    assert tool.legacy_area_folders(area) == AREAS[area]


def test_every_folder_an_earlier_area_maps_to_is_a_server_package(tool):
    packages = set(rules.server_packages(SERVER))

    assert {folder for folders in tool.LEGACY_AREAS.values() for folder in folders} <= packages


def test_earlier_area_option_selects_the_folders_that_exist(tool, tmp_path):
    (tmp_path / "infra" / "git").mkdir(parents=True)

    assert tool.legacy_area_paths("git.merge, git.worktree", tmp_path) == [tmp_path / "infra" / "git"]
    with pytest.raises(ValueError, match="no tests yet for area gate: tests/delivery/gate does not exist"):
        tool.legacy_area_paths("gate", tmp_path)
    with pytest.raises(ValueError, match="unknown area"):
        tool.legacy_area_paths("nowhere.at_all", tmp_path)


@pytest.mark.parametrize("args, message", [
    ((), "name test files or folders"),
    (("verify", "--area=nowhere.at_all"), "unknown area 'nowhere.at_all'"),
    (("--all", "server/tests/architecture"), "do not combine"),
    (("server/tests/architecture/test_run_rules.py", "--db=postgres"), "needs FLOWGATE_PG_TEST_DSN"),
    (("--all", "--db=postgres"), "needs FLOWGATE_PG_TEST_DSN"),
    (("--all", "--db=mysql"), "needs FLOWGATE_MYSQL_TEST_DSN"),
    (("--changed=flowgate/nowhere/pkg/x.py",), "tests/nowhere/pkg does not exist"),
    (("server/tests/architecture/test_missing.py",), "no such test file or folder"),
    (("--shard=1/4",), "--shard is only for --all"),
    (("server/tests/architecture", "--shard=1/4"), "--shard is only for --all"),
    (("verify", "--changed=tests/testkit/db.py", "--shard=1/4"), "--shard is only for --all"),
    (("--all", "--shard=0/4"), "--shard needs k/n with 1 <= k <= n"),
    (("--all", "--shard=5/4"), "--shard needs k/n with 1 <= k <= n"),
    (("--all", "--shard=a/4"), "--shard needs k/n with 1 <= k <= n"),
    (("--all", "--shard=1"), "--shard needs k/n with 1 <= k <= n"),
    (("--all", "--shard=1/0"), "--shard needs k/n with 1 <= k <= n"),
    (("--all", "--shard=99999/99999"), "no test files in shard 99999/99999"),
])
def test_tool_refuses_a_selection_it_cannot_run(args, message):
    done = run_tool(*args)

    assert done.returncode == 2
    assert message in done.stderr
