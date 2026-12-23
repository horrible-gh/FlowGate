"""Server test entry point. Every test file is limited to 120 seconds.

    python tools/test_run.py <test file or folder>...       only what is named (default while developing)
    python tools/test_run.py --changed=<server path>[,...]  the test folders that cover those paths
    python tools/test_run.py --all                          everything, split by file across workers
    python tools/test_run.py --all --shard=k/n              the k-th of n parts of --all
    python tools/test_run.py <any of these> --db=postgres|mysql  the same files on that database
    python tools/test_run.py <any of these> --db-backend=sqlalchemy  the product's queries on that backend

The result lists the time of each file and the files over the limit. The once-per-session
database and git originals are not counted. A file that reaches the limit is stopped and reported
as failed; the files that have not run yet still run. Arguments after ``--`` go to pytest.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
SERVER = REPO / "server"
TESTS = SERVER / "tests"

FILE_LIMIT_SECONDS = 120.0
KILLED_EXIT = 70          # testkit.plugin.limits ends pytest with this status at a limit
DB_KIND_ENV = "FLOWGATE_TEST_DB"
DB_BACKEND_ENV = "FLOWGATE_TEST_DB_BACKEND"
DB_DSN_ENV = {"postgres": "FLOWGATE_PG_TEST_DSN", "mysql": "FLOWGATE_MYSQL_TEST_DSN"}
CHILD_FLAG = "--pytest-child"
# Sub-commands of the earlier runner. Accepted so that existing invocations keep working.
LEGACY_COMMANDS = ("work", "verify", "install")
# Area names of the earlier runner (``--area=git.merge``) and the test folders that replace them.
# The longest matching dotted prefix wins; a numbered shard (``gate.run_resume_1``) falls back to
# its first segment.
LEGACY_AREAS = {
    "ai.roles": ("ai/roles", "ai/evaluation", "ai/groups"),
    "ai.run": ("ai/invoke",),
    "ai.invoke": ("ai/invoke",),
    "ai.agent": ("ai/agents",),
    "ai.provider": ("ai/providers",),
    "git": ("infra/git", "delivery/gate"),
    "git.remote": ("infra/git", "ai/source"),
    "git.worktree": ("infra/git",),
    "gate": ("delivery/gate",),
    "selfcheck": ("delivery/report", "delivery/verify"),
    "document": ("workspace/document",),
    "document.edit": ("flow/card",),
    "document.states": ("flow/card",),
    "document.tr2": ("delivery/report",),
    "conversation": ("workspace/conversation",),
    "conversation.question": ("workspace/question",),
    "conversation.command": ("interaction/chat",),
    "conversation.chat": ("interaction/chat",),
    "graph": ("flow/graph",),
    "graph.workflow": ("flow/workflow",),
    "card": ("flow/card",),
    "card.workplan": ("flow/workplan",),
    "platform": ("workspace/project",),
    "platform.auth": ("account/identity",),
    "platform.scratch": ("account/identity",),
    "platform.settings": ("account/settings",),
    "platform.terminal": ("workspace/terminal",),
    "platform.api": ("workspace/project", "workspace/document"),
    "db": ("infra/db",),
    "guard": ("infra/db",),
}
_SKIP_DIRS = {"testkit", "__pycache__", ".pytest_cache"}


def load_testkit():
    """Import ``testkit`` by its location (as ``tests/conftest.py`` does); no test folder joins ``sys.path``."""
    if "testkit" not in sys.modules:
        folder = TESTS / "testkit"
        spec = importlib.util.spec_from_file_location(
            "testkit", folder / "__init__.py", submodule_search_locations=[str(folder)])
        module = importlib.util.module_from_spec(spec)
        sys.modules["testkit"] = module
        spec.loader.exec_module(module)
    return sys.modules["testkit"]


def locate(target: str) -> Path:
    """A target as given, or relative to the repository root or to server/."""
    for base in (Path.cwd(), REPO, SERVER):
        candidate = (base / target).resolve()
        if candidate.exists():
            return candidate
    raise ValueError(f"no such test file or folder: {target}")


def expand(paths) -> list[Path]:
    """Test files of the given files and folders, sorted, without duplicates."""
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            found = sorted(p for p in path.rglob("test_*.py") if not _SKIP_DIRS.intersection(p.parts[len(path.parts):]))
        else:
            found = [path]
        for item in found:
            if item not in files:
                files.append(item)
    return files


def file_key(path: Path) -> str:
    """The name testkit.plugin.limits reports a file under: relative to server/ when inside it."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(SERVER.resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def shard_files(files, shard: str) -> list[Path]:
    """Every n-th file by name for ``shard`` ``k/n``; the n shards hold each file exactly once."""
    match = re.fullmatch(r"([0-9]+)/([0-9]+)", shard)
    k, n = (int(match[1]), int(match[2])) if match else (0, 0)
    if not 1 <= k <= n:
        raise ValueError("--shard needs k/n with 1 <= k <= n")
    chosen = sorted(files, key=file_key)[k - 1::n]
    if not chosen:
        raise ValueError(f"no test files in shard {shard}")
    return chosen


def legacy_area_folders(name: str) -> tuple[str, ...]:
    """Test folders (relative to tests/) that replace one area name of the earlier runner."""
    parts = name.strip().lower().split(".")
    for size in range(len(parts), 0, -1):
        folders = LEGACY_AREAS.get(".".join(parts[:size]))
        if folders:
            return folders
    first = parts[0].split("_")[0]
    if first in LEGACY_AREAS:
        return LEGACY_AREAS[first]
    raise ValueError(f"unknown area {name!r}; name a test folder or use --changed=<server path>")


def legacy_area_paths(raw: str, tests_root: Path = TESTS) -> list[Path]:
    """Existing test folders for a comma-separated ``--area`` value of the earlier runner."""
    paths: list[Path] = []
    for name in (entry.strip() for entry in raw.split(",")):
        if not name:
            continue
        folders = legacy_area_folders(name)
        existing = [tests_root / folder for folder in folders if (tests_root / folder).is_dir()]
        if not existing:
            listed = ", ".join(f"tests/{folder}" for folder in folders)
            raise ValueError(f"no tests yet for area {name}: {listed} does not exist")
        paths += [path for path in existing if path not in paths]
    return paths


def select(args) -> list[Path]:
    targets = list(args.targets)
    run_all = args.run_all
    if targets and targets[0] in LEGACY_COMMANDS:
        legacy = targets.pop(0)
        print(f"note: the '{legacy}' sub-command is no longer needed and is ignored", file=sys.stderr)
        run_all = run_all or legacy == "install"
    if args.tier:
        print("note: --tier is ignored; there are no execution tiers", file=sys.stderr)
    args.run_all = run_all
    if run_all:
        if targets or args.changed or args.area:
            raise ValueError("--all runs everything; do not combine it with targets, --changed or --area")
        files = expand([TESTS])
        return files if args.shard is None else shard_files(files, args.shard)
    if args.shard is not None:
        raise ValueError("--shard is only for --all")
    paths = [locate(target) for target in targets]
    if args.area:
        print("note: --area names an area of the earlier runner; it is read as its test folders", file=sys.stderr)
        paths += legacy_area_paths(args.area)
    if args.changed:
        paths += load_testkit_selection().resolve_changed(args.changed, SERVER)
    if not paths:
        raise ValueError("name test files or folders, or use --changed=<server path> or --all")
    files = expand(paths)
    if not files:
        raise ValueError("no test files in the selection")
    return files


def load_testkit_selection():
    load_testkit()
    from testkit.plugin import selection

    return selection


def pytest_command(files, limit: float, times_file: Path, workers, extra) -> list[str]:
    """The child process: this script again, which loads ``testkit`` and hands the rest to pytest."""
    command = [sys.executable, str(Path(__file__).resolve()), CHILD_FLAG,
               "-c", str(SERVER / "pytest.ini"), "--rootdir", str(SERVER),
               *[str(path) for path in files], "-q", "-rEf", "--tb=short",
               f"--fg-file-limit={limit:g}", f"--fg-file-times-out={times_file}"]
    if workers:
        command += ["-n", str(workers), "--dist", "loadfile"]
    return command + list(extra)


def server_address(db: str) -> "str | None":
    """The address of a database server; the name without ``FLOWGATE_`` counts too.

    FlowGate withholds every ``FLOWGATE_*`` variable from the commands it starts.
    """
    name = DB_DSN_ENV[db]
    return os.environ.get(name) or os.environ.get(name.removeprefix("FLOWGATE_"))


def child_env(db: str, backend: "str | None" = None) -> dict:
    """The server root is the only import path added; ``testkit`` is loaded by location.

    Without ``backend`` the caller's ``FLOWGATE_TEST_DB_BACKEND`` stays; ``testkit.db`` checks the value.
    """
    env = dict(os.environ)
    paths = [str(SERVER)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env[DB_KIND_ENV] = db
    address = server_address(db) if db in DB_DSN_ENV else None
    if address:
        env[DB_DSN_ENV[db]] = address
    if backend is not None:
        env[DB_BACKEND_ENV] = backend
    return env


def run_pytest_child(pytest_args) -> int:
    """Run pytest in this process with the ``testkit`` plugin registered (also for files outside tests/)."""
    tools = Path(__file__).resolve().parent
    sys.path[:] = [entry for entry in sys.path if not entry or Path(entry).resolve() != tools]
    load_testkit()
    import pytest
    import testkit.plugin

    return int(pytest.main(list(pytest_args), plugins=[testkit.plugin]))


def stop_tree(process) -> None:
    if os.name == "nt":
        # /T covers pytest workers and their git / other subprocesses.
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()
    process.wait(timeout=10)


def run_command(command, env) -> int:
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    process = subprocess.Popen(command, cwd=str(SERVER), env=env, **options)
    try:
        return process.wait()
    except BaseException:
        stop_tree(process)
        raise


def read_records(path: Path) -> list[dict]:
    records = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return records
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("file"):
            records.append(record)
    return records


def run_files(files, limit: float, db: str, workers, extra, backend: "str | None" = None) -> tuple[int, dict]:
    """Run the files; after a file is stopped at its limit, go on with the files that have not run.

    Returns the exit code (0 only when every pytest run passed and no file went over) and the
    per-file results ``{file: {"seconds", "over_limit", "stopped"}}``. ``seconds`` is the file time
    up to the stop for a stopped file, and None only when its process ended without a record.
    """
    env = child_env(db, backend)
    results: dict[str, dict] = {}
    remaining = list(files)
    exit_code = 0
    with tempfile.TemporaryDirectory(prefix="flowgate-test-run-") as scratch:
        attempt = 0
        while remaining:
            attempt += 1
            times_file = Path(scratch) / f"times-{attempt}.jsonl"
            code = run_command(pytest_command(remaining, limit, times_file, workers, extra), env)
            records = read_records(times_file)
            finished = set()
            for record in records:
                if record.get("event") == "end":
                    finished.add(record["file"])
                    results[record["file"]] = {"seconds": record.get("seconds"),
                                               "over_limit": bool(record.get("over_limit")), "stopped": False}
            stopped = [record for record in records if record.get("event") == "killed"]
            for record in records:
                # Started but neither finished nor reported: its process ended under it.
                if record.get("event") == "start" and record["file"] not in finished:
                    results.setdefault(record["file"], {"seconds": None, "over_limit": False, "stopped": True})
            for record in stopped:
                results[record["file"]] = {"seconds": record.get("seconds"), "stopped": True,
                                           "nodeid": record.get("nodeid"),
                                           "over_limit": record.get("limit") == "file",
                                           "reason": record.get("reason")}
            if code != 0:
                exit_code = code if exit_code == 0 else exit_code
            done = finished | {record["file"] for record in stopped}
            left = [path for path in remaining if file_key(path) not in done]
            if code != KILLED_EXIT or workers or not stopped or len(left) == len(remaining):
                break
            remaining = left
    if any(result["over_limit"] or result["stopped"] for result in results.values()) and exit_code == 0:
        exit_code = 1
    return exit_code, results


def report(results: dict, limit: float, exit_code: int) -> None:
    print(f"FILE-TIMES (limit {limit:g}s per file; session preparation not counted)", flush=True)
    for name, result in sorted(results.items(), key=lambda row: (-(row[1]["seconds"] or 0.0), row[0])):
        seconds = "unknown" if result["seconds"] is None else f"{result['seconds']:.2f}s"
        note = "  STOPPED" if result["stopped"] else ""
        note += f"  ({result['reason']})" if result.get("reason") else ""
        print(f"FILE-TIME {seconds:>9} {name}{note}", flush=True)
    over = sorted(name for name, result in results.items() if result["over_limit"])
    stopped = sorted(name for name, result in results.items() if result["stopped"])
    for name in over:
        print(f"OVER-LIMIT {name}", flush=True)
    print("SUMMARY " + json.dumps({"exit_code": exit_code, "limit_seconds": limit, "files": results,
                                   "over_limit": over, "stopped": stopped}, ensure_ascii=True), flush=True)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == [CHILD_FLAG]:
        return run_pytest_child(argv[1:])
    extra = []
    if "--" in argv:
        split = argv.index("--")
        argv, extra = argv[:split], argv[split + 1:]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("targets", nargs="*", help="test files or folders")
    parser.add_argument("--changed", help="comma-separated changed paths relative to server/")
    parser.add_argument("--all", action="store_true", dest="run_all", help="run every test file")
    parser.add_argument("--shard", metavar="k/n", help="run the k-th of n parts of --all")
    parser.add_argument("--db", choices=("sqlite", "postgres", "mysql"), default="sqlite")
    parser.add_argument("--db-backend", default=None, help=f"sets {DB_BACKEND_ENV} for the run")
    parser.add_argument("--workers", default=None, help="xdist workers for --all (default: auto)")
    parser.add_argument("--plan", action="store_true", help="print the selection without running it")
    parser.add_argument("--file-limit", type=float, default=FILE_LIMIT_SECONDS, help=argparse.SUPPRESS)
    parser.add_argument("--tier", help=argparse.SUPPRESS)
    parser.add_argument("--area", help=argparse.SUPPRESS)
    args = parser.parse_intermixed_args(argv)
    try:
        files = select(args)
        if args.db != "sqlite" and not server_address(args.db):
            raise ValueError(f"--db={args.db} needs {DB_DSN_ENV[args.db]}")
    except ValueError as exc:
        parser.error(str(exc))
    workers = None
    if args.run_all or args.workers:
        if importlib.util.find_spec("xdist") is not None:
            workers = args.workers or "auto"
        elif args.workers:
            parser.error("--workers needs pytest-xdist")
    if workers and any(TESTS.resolve() not in path.resolve().parents for path in files):
        parser.error("--workers needs test files under server/tests")
    if args.plan:
        print(json.dumps({"files": [file_key(path) for path in files], "db": args.db, "workers": workers,
                          "shard": args.shard,
                          "limit_seconds": args.file_limit,
                          "command": pytest_command(files, args.file_limit, Path("<times>"), workers, extra)},
                         ensure_ascii=True))
        return 0
    started = time.monotonic()
    exit_code, results = run_files(files, args.file_limit, args.db, workers, extra, args.db_backend)
    report(results, args.file_limit, exit_code)
    print(f"{len(files)} file(s) in {time.monotonic() - started:.1f}s; exit {exit_code}", flush=True)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
