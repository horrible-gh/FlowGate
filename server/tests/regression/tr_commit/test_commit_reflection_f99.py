"""F99-2: a commit's reflection holds every changed file's before / after content (sqlite, real git)."""
import base64
import io
import json
import os
import sqlite3
import subprocess
import zipfile
from contextlib import contextmanager
from pathlib import Path

try:
    import pytest
except ImportError:                       # run directly (python3 <this file>) where pytest is not installed
    pytest = None



def _bare_interpreter_stubs() -> None:
    """Direct run only (no pytest, no server dependencies such as fastapi): the two modules every test replaces
    anyway (``get_store`` and the storage roots are monkeypatched) are stubbed so the reflection code imports."""
    import sys
    import types
    try:
        import fastapi  # noqa: F401
        return
    except ImportError:
        pass
    from datetime import datetime, timezone
    db = types.ModuleType("flowgate.infra.db")
    connection = types.ModuleType("flowgate.infra.db.connection")
    connection.get_store = lambda: None
    connection.now_iso = lambda: datetime.now(timezone.utc).isoformat()
    db.connection = connection
    storage = types.ModuleType("flowgate.infra.storage")
    paths = types.ModuleType("flowgate.infra.storage.paths")
    paths.get_storage_root = lambda project_id=None: Path.cwd() / "storage"
    paths.default_storage_root = lambda: Path.cwd() / "storage"
    storage.paths = paths
    sys.modules.update({"flowgate.infra.db": db, "flowgate.infra.db.connection": connection,
                        "flowgate.infra.storage": storage, "flowgate.infra.storage.paths": paths})


if __name__ == "__main__" and pytest is None:
    _bare_interpreter_stubs()

from flowgate.delivery.report.reflection import record, service, store

MIGRATION = Path(__file__).resolve().parents[3] / "sql" / "migrations" / "sqlite" / "219_commit_reflections.sql"
GRAPH = """
CREATE TABLE graph_runs (run_id TEXT PRIMARY KEY, group_id TEXT NOT NULL);
CREATE TABLE graph_node_attempts (attempt_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, node_key TEXT NOT NULL,
    input_commit TEXT, result_commit TEXT, integrated_commit TEXT, created_at TEXT NOT NULL, ended_at TEXT);
"""


class _Store:
    def __init__(self, path, migrate=True):
        self.conn = sqlite3.connect(str(path), isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(GRAPH)
        if migrate:
            self.conn.executescript(MIGRATION.read_text(encoding="utf-8"))
        self.fail_inserts = False

    def table_exists(self, name):
        return bool(self.conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", [name]).fetchone())

    @contextmanager
    def transaction(self):
        yield self

    def _execute(self, sql, params=None):
        if self.fail_inserts and sql.lstrip().upper().startswith("INSERT INTO COMMIT_REFLECTION"):
            raise sqlite3.OperationalError("disk I/O error")
        self.conn.execute(sql, params or [])

    def _fetch_one(self, sql, params=None):
        row = self.conn.execute(sql, params or []).fetchone()
        return dict(row) if row else None

    def _fetch_all(self, sql, params=None):
        return [dict(r) for r in self.conn.execute(sql, params or []).fetchall()]


def _git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


def env(tmp_path, monkeypatch):
    def setup(migrate=True):
        fake = _Store(tmp_path / "db.sqlite", migrate=migrate)
        monkeypatch.setattr(store, "get_store", lambda: fake)
        monkeypatch.setattr(store.storage_paths, "get_storage_root", lambda project_id=None: tmp_path / "storage")
        monkeypatch.setattr(store.storage_paths, "default_storage_root", lambda: tmp_path / "default")
        root = tmp_path / "repo"
        root.mkdir()
        _git(root, "init", "-q", "-b", "main")
        monkeypatch.setattr(record, "_group_root", lambda group_id: ("p1", root))
        return fake, root
    return setup


if pytest is not None:
    env = pytest.fixture(env)


def test_reflection_records_each_kind_and_contents(env, tmp_path, monkeypatch):
    fake, root = env()
    monkeypatch.setattr(store, "CHUNK_BYTES", 7)                 # contents go through in many small chunks
    (root / "keep.txt").write_text("one\n")
    (root / "gone.txt").write_text("bye\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-qb", "card")
    (root / "keep.txt").write_text("two\n" * 50)
    (root / "gone.txt").unlink()
    (root / "new.bin").write_bytes(b"\0\1same")
    (root / "copy.bin").write_bytes(b"\0\1same")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "work")
    work = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge card", "card")
    merge = _git(root, "rev-parse", "HEAD")
    common = dict(group_id="g1", node_key="n1", root=root, project_id="p1")

    first = record.record_commit(commit_sha=work, commit_kind="work", **common)
    assert first["recorded"] and first["file_count"] == 4
    assert record.record_commit(commit_sha=work, commit_kind="work", **common) == first      # once per commit
    assert record.record_merge_commit(group_id="g1", node_key="n1", merge_sha=merge, result_sha=work)["recorded"]
    skipped = record.record_merge_commit(group_id="g1", node_key="n1", merge_sha=base, result_sha=work)
    assert skipped["status"] is None                       # not the card's merge: no row
    broken = record.record_commit(commit_sha="f" * 40, commit_kind="revert", **common)
    assert broken["status"] == "unrecorded" and broken["error_code"]

    view = service.listing("g1", "n1")
    assert [c["commit_kind"] for c in view["commits"]] == ["revert", "merge", "work"]
    # the merge repeats the work's 4 files: each path counted once, the merge not counted as work, the revert apart
    assert view["summary"] == {"commit_count": 3, "work_count": 1, "revert_count": 1, "file_count": 4,
                               "counts": {"M": 1, "A": 2, "D": 1},
                               "unrecorded_count": 1, "missing_count": 0, "store_available": True,
                               "revertible": False}
    assert view["commits"][1]["repeated_file_count"] == 4 and view["commits"][2]["repeated_file_count"] == 0
    files = {f["path"]: f for f in view["commits"][2]["files"]}
    keep = service.file_row("g1", "n1", files["keep.txt"]["file_id"])
    assert service.file_content(keep, "before") == b"one\n" and service.file_content(keep, "after") == b"two\n" * 50
    chunks, size = service.file_stream(keep, "after")
    assert b"".join(chunks) == b"two\n" * 50 and size == 200
    gone = service.file_row("g1", "n1", files["gone.txt"]["file_id"])
    assert service.file_content(gone, "after") is None and files["new.bin"]["is_binary"]
    assert files["new.bin"]["after"]["sha256"] == files["copy.bin"]["after"]["sha256"]
    assert len(list((tmp_path / "storage").rglob("*/objects/[0-9a-f][0-9a-f]/*"))) == 4    # one, two, bye, same
    assert service.file_row("g2", "n1", files["keep.txt"]["file_id"]) is None
    spool = service.card_zip("g1", "n1")
    assert spool.read(2) == b"PK"


def test_plain_card_counts_one_work_commit_and_each_file_once(env):
    _fake, root = env()
    for name in ("a", "b", "c", "shared"):
        (root / f"{name}.txt").write_text("1\n2\n3\n4\n5\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    _git(root, "checkout", "-qb", "card")
    for name in ("a", "b", "c"):
        (root / f"{name}.txt").write_text("changed\n")
    (root / "shared.txt").write_text("1\n2\n3\n4\ncard\n")
    (root / "new.txt").write_text("new\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "work")
    work = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "main")
    (root / "shared.txt").write_text("main\n2\n3\n4\n5\n")           # another card moved the branch
    _git(root, "commit", "-qam", "other card")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge card", "card")
    merge = _git(root, "rev-parse", "HEAD")
    assert record.record_commit(group_id="g1", node_key="n1", commit_sha=work, commit_kind="work", root=root,
                                project_id="p1")["file_count"] == 5
    assert record.record_merge_commit(group_id="g1", node_key="n1", merge_sha=merge, result_sha=work)["recorded"]

    view = service.listing("g1", "n1")
    summary = view["summary"]
    assert (summary["work_count"], summary["file_count"], summary["counts"]) == (1, 5, {"M": 4, "A": 1, "D": 0})
    assert summary["commit_count"] == 2 and summary["revertible"] is True
    merged = next(c for c in view["commits"] if c["commit_kind"] == "merge")
    shown = [f["path"] for f in merged["files"] if not f["repeats_work"]]
    assert shown == ["shared.txt"] and merged["repeated_file_count"] == 4       # only what the merge changed


def _merge_with_conflict(root, branch, resolved: dict) -> str:
    """Merge ``branch`` into the checked-out branch; the conflict is resolved with ``resolved`` and committed
    (the merge commit the Graph's conflict resolution makes)."""
    proc = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "merge", "--no-ff", "-m",
                           "merge " + branch, branch], cwd=root, capture_output=True, text=True)
    assert proc.returncode != 0                                         # it did conflict
    for name, text in resolved.items():
        (root / name).write_text(text)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "resolve " + branch)
    assert len(_git(root, "rev-parse", "HEAD^@").split()) == 2         # a merge commit
    return _git(root, "rev-parse", "HEAD")


def test_conflict_resolution_merge_is_not_counted_as_work(env):
    _fake, root = env()
    (root / "x.txt").write_text("base\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    _git(root, "checkout", "-qb", "card")
    (root / "x.txt").write_text("card\n")
    (root / "y.txt").write_text("new\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "work")
    work = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "main")
    (root / "x.txt").write_text("other\n")                              # another card moved the branch
    _git(root, "commit", "-qam", "other card")
    merge = _merge_with_conflict(root, "card", {"x.txt": "card\nother\n"})
    common = dict(group_id="g1", node_key="n1", root=root, project_id="p1", attempt_id="a1")
    assert record.record_commit(commit_sha=work, commit_kind="work", **common)["recorded"]
    resolved = record.record_commit(commit_sha=merge, commit_kind="conflict_resolution", **common)
    assert resolved["recorded"]
    # the session's close notice records the same commit as the card's merge: the first record stays
    again = record.record_merge_commit(group_id="g1", node_key="n1", merge_sha=merge, result_sha=work,
                                       attempt_id="a1")
    assert again["reflection_id"] == resolved["reflection_id"]

    view = service.listing("g1", "n1")
    assert [c["commit_kind"] for c in view["commits"]] == ["conflict_resolution", "work"]
    assert view["summary"] == {"commit_count": 2, "work_count": 1, "revert_count": 0, "file_count": 2,
                               "counts": {"M": 1, "A": 1, "D": 0},
                               "unrecorded_count": 0, "missing_count": 0, "store_available": True,
                               "revertible": True}
    merged = view["commits"][0]
    assert [f["path"] for f in merged["files"] if not f["repeats_work"]] == ["x.txt"]   # the resolved file
    assert merged["repeated_file_count"] == 1
    assert service.revert_blockers("g1", "n1") == []

    # the revert still stops on an unrecorded conflict resolution / merge commit: the merges count there
    assert record.record_commit(commit_sha="f" * 40, commit_kind="conflict_resolution", **common)["status"] == \
        "unrecorded"
    summary = service.summary("g1", "n1")
    assert (summary["commit_count"], summary["work_count"], summary["unrecorded_count"], summary["revertible"]) == \
        (3, 1, 1, False)
    assert [c["commit_sha"] for c in service.revert_blockers("g1", "n1")] == ["f" * 40]


def test_merge_compares_with_the_work_it_brought_not_an_older_work(env):
    _fake, root = env()
    (root / "x.txt").write_text("base\n")
    (root / "y.txt").write_text("y\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    _git(root, "checkout", "-qb", "card")
    (root / "x.txt").write_text("A\n")
    _git(root, "commit", "-qam", "work 1")
    work1 = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge card", "card")
    merge1 = _git(root, "rev-parse", "HEAD")
    (root / "x.txt").write_text("C\n")                                  # another card moved the branch
    _git(root, "commit", "-qam", "other card")
    _git(root, "checkout", "-q", "card")
    (root / "x.txt").write_text("B\n")
    (root / "y.txt").write_text("y2\n")
    _git(root, "commit", "-qam", "work 2")
    work2 = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "main")
    merge2 = _merge_with_conflict(root, "card", {"x.txt": "A\n"})      # resolved back to work 1's content
    common = dict(group_id="g1", node_key="n1", root=root, project_id="p1")
    assert record.record_commit(commit_sha=work1, commit_kind="work", attempt_id="a1", **common)["recorded"]
    assert record.record_merge_commit(group_id="g1", node_key="n1", merge_sha=merge1, result_sha=work1,
                                      attempt_id="a1")["recorded"]
    assert record.record_commit(commit_sha=work2, commit_kind="work", attempt_id="a2", **common)["recorded"]
    assert record.record_commit(commit_sha=merge2, commit_kind="conflict_resolution", attempt_id="a2",
                                **common)["recorded"]

    view = service.listing("g1", "n1")
    assert [c["commit_kind"] for c in view["commits"]] == ["conflict_resolution", "work", "merge", "work"]
    second, first = view["commits"][0], view["commits"][2]
    # x.txt is A after the second merge: work 2 made it B, so the merge changed it (work 1's A does not count)
    assert {f["path"]: f["repeats_work"] for f in second["files"]} == {"x.txt": False, "y.txt": True}
    assert second["repeated_file_count"] == 1
    assert {f["path"]: f["repeats_work"] for f in first["files"]} == {"x.txt": True}
    summary = view["summary"]
    assert (summary["commit_count"], summary["work_count"], summary["file_count"], summary["counts"]) == \
        (4, 2, 2, {"M": 2, "A": 0, "D": 0})


def test_paths_with_no_net_change_are_not_counted(env):
    _fake, root = env()
    (root / "keep.txt").write_text("1\n")
    (root / "back.txt").write_text("1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    (root / "keep.txt").write_text("2\n")
    (root / "back.txt").write_text("2\n")
    (root / "tmp.txt").write_text("t\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "work 1")
    work1 = _git(root, "rev-parse", "HEAD")
    (root / "back.txt").write_text("1\n")                               # restored to its first content
    (root / "tmp.txt").unlink()                                         # added then deleted inside the card
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "work 2")
    work2 = _git(root, "rev-parse", "HEAD")
    common = dict(group_id="g1", node_key="n1", root=root, project_id="p1")
    assert record.record_commit(commit_sha=work1, commit_kind="work", **common)["file_count"] == 3
    assert record.record_commit(commit_sha=work2, commit_kind="work", **common)["file_count"] == 2

    view = service.listing("g1", "n1")
    assert view["summary"] == {"commit_count": 2, "work_count": 2, "revert_count": 0, "file_count": 1,
                               "counts": {"M": 1, "A": 0, "D": 0},
                               "unrecorded_count": 0, "missing_count": 0, "store_available": True,
                               "revertible": True}
    # each commit still lists every file it changed
    assert [sorted(f["path"] for f in c["files"]) for c in view["commits"]] == \
        [["back.txt", "tmp.txt"], ["back.txt", "keep.txt", "tmp.txt"]]


def test_a_revert_is_counted_apart_from_the_work(env):
    """Run, revert, run again: "work 1 · revert 1 · 0 files", then "work 2 · revert 1 · 2 files" (a revert is not
    a second work; the files stay the net change over the card)."""
    _fake, root = env()
    (root / "keep.txt").write_text("1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    (root / "keep.txt").write_text("2\n")
    (root / "new.txt").write_text("n\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "work 1")
    work1 = _git(root, "rev-parse", "HEAD")
    _git(root, "revert", "--no-edit", work1)
    reverted = _git(root, "rev-parse", "HEAD")
    common = dict(group_id="g1", node_key="n1", root=root, project_id="p1")
    assert record.record_commit(commit_sha=work1, commit_kind="work", **common)["file_count"] == 2
    assert record.record_commit(commit_sha=reverted, commit_kind="revert", **common)["file_count"] == 2

    summary = service.summary("g1", "n1")
    assert (summary["commit_count"], summary["work_count"], summary["revert_count"], summary["file_count"]) == \
        (2, 1, 1, 0)
    assert summary["revertible"] is True

    (root / "keep.txt").write_text("2\n")
    (root / "new.txt").write_text("n\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "work 2")
    work2 = _git(root, "rev-parse", "HEAD")
    assert record.record_commit(commit_sha=work2, commit_kind="work", **common)["file_count"] == 2

    view = service.listing("g1", "n1")
    assert sorted(c["commit_kind"] for c in view["commits"]) == ["revert", "work", "work"]
    assert (view["summary"]["commit_count"], view["summary"]["work_count"], view["summary"]["revert_count"],
            view["summary"]["file_count"], view["summary"]["counts"]) == (3, 2, 1, 2, {"M": 1, "A": 1, "D": 0})


def test_non_utf8_paths_stay_distinct(env):

    _fake, root = env()
    (root / "base.txt").write_text("b\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    raw_a, raw_b = b"caf\xe9.txt", b"caf\\xe9.txt"              # Latin-1 bytes vs the literal escape text
    Path(os.fsdecode(os.path.join(os.fsencode(str(root)), raw_a))).write_bytes(b"a\n")
    (root / raw_b.decode()).write_bytes(b"b\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "paths")
    sha = _git(root, "rev-parse", "HEAD")
    assert record.record_commit(group_id="g1", node_key="n1", commit_sha=sha, commit_kind="work",
                                root=root, project_id="p1")["recorded"]
    files = service.card_commits("g1", "n1")[0]["files"]
    by_bytes = {base64.b64decode(f["path_b64"]): f for f in files}
    assert set(by_bytes) == {raw_a, raw_b}
    assert by_bytes[raw_a]["path_utf8"] is False and by_bytes[raw_b]["path_utf8"] is True
    assert by_bytes[raw_a]["path"] == by_bytes[raw_b]["path"]                  # same display, different files
    with zipfile.ZipFile(io.BytesIO(service.card_zip("g1", "n1").read())) as archive:
        names = [n for n in archive.namelist() if "/after/" in n]
        assert len(names) == len(set(names)) == 2
        manifest = json.loads(archive.read("manifest.json"))
    entries = {f["path_b64"]: f["zip_entries"]["after"] for f in manifest["commits"][0]["files"]}
    assert len(set(entries.values())) == 2


def test_unrecorded_commits_are_listed_without_rows(env, monkeypatch):
    fake, root = env(migrate=False)                                  # the reflection tables are missing
    (root / "a.txt").write_text("a\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    base = _git(root, "rev-parse", "HEAD")
    (root / "a.txt").write_text("b\n")
    _git(root, "commit", "-qam", "chat")
    chat = _git(root, "rev-parse", "HEAD")
    view = record.record_commit(group_id="g1", node_key="n1", commit_sha=chat, commit_kind="work", root=root,
                                project_id="p1")
    assert view == {"recorded": False, "status": "unrecorded", "reflection_id": None, "file_count": 0,
                    "error_code": "store_unavailable", "journaled": True}
    fake.conn.execute("INSERT INTO graph_runs VALUES ('r1', 'g1')")
    fake.conn.execute("INSERT INTO graph_node_attempts VALUES ('a1', 'r1', 'n1', ?, ?, NULL, '2026-01-01', NULL)",
                      [base, base])                                   # no change: no work commit
    fake.conn.execute("INSERT INTO graph_node_attempts VALUES ('a2', 'r1', 'n1', ?, ?, NULL, '2026-01-02', NULL)",
                      [base, "e" * 40])
    listing = service.listing("g1", "n1")
    assert {c["commit_sha"]: c["source"] for c in listing["commits"]} == {chat: "journal", "e" * 40: "attempt"}
    assert listing["summary"]["store_available"] is False and listing["summary"]["unrecorded_count"] == 2
    assert len(service.revert_blockers("g1", "n1")) == 2

    fake.conn.executescript(MIGRATION.read_text(encoding="utf-8"))   # the table back, the DB write failing
    fake.fail_inserts = True
    other = record.record_commit(group_id="g1", node_key="n1", commit_sha=base, commit_kind="work", root=root,
                                 project_id="p1")
    assert other["status"] == "unrecorded" and other["journaled"] and other["error_code"] == "store_failed"
    assert base in {c["commit_sha"] for c in service.card_commits("g1", "n1")}


def test_merge_parent_failure_is_recorded(env, monkeypatch):
    _fake, root = env()
    (root / "a.txt").write_text("a\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    head = _git(root, "rev-parse", "HEAD")

    def broken(_root, _sha):
        raise record.ReflectionError("git_failed")
    monkeypatch.setattr(record, "commit_parents", broken)
    view = record.record_merge_commit(group_id="g1", node_key="n1", merge_sha=head, result_sha="d" * 40)
    assert view["status"] == "unrecorded" and view["error_code"] == "git_failed" and view["reflection_id"]
    assert service.revert_blockers("g1", "n1")[0]["commit_sha"] == head


class _MonkeyPatch:
    def __init__(self):
        self._undo = []

    def setattr(self, obj, name, value):
        self._undo.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    def undo(self):
        for obj, name, value in reversed(self._undo):
            setattr(obj, name, value)


def _main() -> int:
    import inspect
    import tempfile
    import traceback
    failed = 0
    for name, test in list(globals().items()):
        if not name.startswith("test_") or not callable(test):
            continue
        patch, tmp = _MonkeyPatch(), Path(tempfile.mkdtemp())
        given = {"tmp_path": tmp, "monkeypatch": patch}
        args = {p: given[p] if p in given else env(tmp, patch) for p in inspect.signature(test).parameters}
        try:
            test(**args)
            print("PASS", name)
        except Exception:
            failed += 1
            print("FAIL", name)
            traceback.print_exc()
        finally:
            patch.undo()
    print("failed:", failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_main())
