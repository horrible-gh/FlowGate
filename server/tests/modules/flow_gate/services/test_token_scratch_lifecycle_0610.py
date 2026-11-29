"""token scratch ownership, rollback, and retention regressions."""
from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from flowgate.account.identity.tokens import scratch as token_scratch, service as token_service
from flowgate.account.settings.system import scratch_retention
from flowgate.ai.invoke import service as ai

PROJECT = "project-0610"
OLD = "2000-01-01T00:00:00+00:00"
FUTURE = "2999-01-01T00:00:00+00:00"


@pytest.fixture(autouse=True)
def default_scratch_ttl(monkeypatch):
    monkeypatch.setattr(scratch_retention, "effective_retention", lambda: timedelta(days=7))


@pytest.fixture
def owned(monkeypatch, tmp_path):
    # Exercise real journal/filesystem ownership inside the isolated tmp tree.
    # The document gate otherwise consults a live store unrelated to this fixture.
    from contextlib import nullcontext
    from flowgate.flow.graph.ports import card_document_ports as ports
    def gate(operation, *args, **kwargs):
        if operation == "paths":
            return args[1]()
        if operation == "paths_scope":
            return nullcontext()
        raise AssertionError(operation)
    monkeypatch.setattr(ports, "_handlers", {**ports._handlers, ports.DOCUMENT_WRITE_GATE: gate})
    monkeypatch.setattr(token_scratch.storage_paths, "get_storage_root", lambda: tmp_path)
    monkeypatch.setattr(token_service, "get_storage_root", lambda: tmp_path)
    monkeypatch.setattr(token_scratch.db_projects, "get_by_id", lambda _: {"project_name": "Project"})
    monkeypatch.setattr(token_scratch.storage_paths, "resolve_storage_dir", lambda value, _: Path(value))
    rows = {}
    leases = {}
    monkeypatch.setattr(token_scratch.db_tokens, "get_by_id", lambda token_id: rows.get(token_id))
    monkeypatch.setattr(token_scratch.db_leases, "get_by_token_id", lambda token_id: leases.get(token_id))
    with ai._runs_lock:
        old_runs = dict(ai._runs)
        ai._runs.clear()
    yield tmp_path, rows, leases
    with ai._runs_lock:
        ai._runs.clear()
        ai._runs.update(old_runs)


def _scratch(root, number, *, old=True):
    token_id = f"tok_20261009_{number:06d}"
    path = root / "work" / "Project" / token_id
    token_scratch.create(PROJECT, token_id, path)
    if old:
        manifest_path = path / token_scratch.MANIFEST_NAME
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["created_at"] = OLD
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return token_id, path


def _row(token_id, path, *, consumed_at=None, revoked_at=None, expires_at=FUTURE):
    return {
        "token_id": token_id, "project": PROJECT, "scratch_dir": str(path),
        "consumed_at": consumed_at, "revoked_at": revoked_at,
        "expires_at": expires_at,
    }


def test_active_token_and_active_ai_references_are_preserved(owned):
    root, rows, leases = owned
    active_id, active = _scratch(root, 1)
    rows[active_id] = _row(active_id, active)
    run_id, run_path = _scratch(root, 2)
    rows[run_id] = _row(run_id, run_path, consumed_at=OLD)
    lease_id, lease_path = _scratch(root, 3)
    rows[lease_id] = _row(lease_id, lease_path, revoked_at=OLD)
    leases[lease_id] = {"token_id": lease_id}
    with ai._runs_lock:
        ai._runs["aiv_20261009_000001"] = {
            "status": "running", "project_id": PROJECT,
            "token_scratch_dir": str(run_path),
        }

    assert token_scratch.sweep(PROJECT) == 0
    assert active.is_dir() and run_path.is_dir() and lease_path.is_dir()


def test_terminal_expired_and_manifest_proven_orphan_retention(owned, monkeypatch):
    root, rows, _ = owned
    consumed_id, consumed = _scratch(root, 4)
    rows[consumed_id] = _row(consumed_id, consumed, consumed_at=OLD)
    expired_id, expired = _scratch(root, 5)
    rows[expired_id] = _row(expired_id, expired, expires_at=OLD)
    _, orphan = _scratch(root, 6)
    young_id, young = _scratch(root, 7, old=False)
    rows[young_id] = _row(
        young_id, young, consumed_at=datetime.now(timezone.utc).isoformat()
    )

    lookups = []
    monkeypatch.setattr(token_scratch.db_projects, "get_by_id",
                        lambda project_id: lookups.append(project_id) or {"project_name": "Project"})

    assert token_scratch.sweep(PROJECT) == 3
    assert not consumed.exists() and not expired.exists() and not orphan.exists()
    assert young.exists()
    assert lookups == [PROJECT]  # one project-root lookup per sweep, not per folder


def test_relative_tokens_scratch_dir_resolves_to_owned_path(owned, monkeypatch):
    root, rows, _ = owned
    token_id, path = _scratch(root, 13)
    rows[token_id] = _row(token_id, path, consumed_at=OLD)
    rows[token_id]["scratch_dir"] = str(path.relative_to(root))
    monkeypatch.setattr(
        token_scratch.storage_paths, "resolve_storage_dir",
        lambda value, _: root / value,
    )
    assert token_scratch.sweep(PROJECT) == 1
    assert not path.exists()


def test_legacy_path_mismatch_and_symlink_fail_closed(owned, tmp_path):
    root, rows, _ = owned
    legacy = root / "work" / "Project" / "tok_20261009_000008"
    legacy.mkdir(parents=True)
    mismatch_id, mismatch = _scratch(root, 9)
    rows[mismatch_id] = _row(mismatch_id, mismatch, consumed_at=OLD)
    rows[mismatch_id]["scratch_dir"] = str(root / "elsewhere")
    forged_id, forged = _scratch(root, 10)
    manifest_path = forged / token_scratch.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["scratch_path"] = str(root / "elsewhere")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    target = tmp_path / "outside"
    target.mkdir()
    link = root / "work" / "Project" / "tok_20261009_000011"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        link = None

    assert token_scratch.sweep(PROJECT) == 0
    assert legacy.exists() and mismatch.exists() and forged.exists()
    assert target.exists()
    if link is not None:
        assert link.is_symlink()


def test_reparse_guard_blocks_candidate(owned, monkeypatch):
    root, rows, _ = owned
    token_id, path = _scratch(root, 12)
    rows[token_id] = _row(token_id, path, consumed_at=OLD)
    original = token_scratch._unsafe_link
    monkeypatch.setattr(token_scratch, "_unsafe_link", lambda candidate: candidate == path or original(candidate))
    assert token_scratch.sweep(PROJECT) == 0
    assert path.exists()


class _Store:
    @contextmanager
    def transaction(self):
        yield


def test_successful_issue_records_manifest_and_db_scratch_path(owned, monkeypatch):
    root, _, _ = owned
    token_id = "tok_20261009_000098"
    captured = {}
    monkeypatch.setattr(token_service, "_next_token_id", lambda: token_id)
    monkeypatch.setattr(token_service, "_active_pepper", lambda: ("v1", "pepper"))
    monkeypatch.setattr(token_service, "to_storage_relative", lambda path, _: str(path))
    monkeypatch.setattr(token_service, "get_store", lambda: _Store())
    monkeypatch.setattr(token_scratch, "sweep_on_issue", lambda _: None)
    monkeypatch.setattr(token_service.db_tokens, "create", lambda data: captured.update(data) or {})
    monkeypatch.setattr(token_service.db_events, "create", lambda _: None)

    issued = token_service.issue(PROJECT, None, "new", None, "user")
    path = Path(issued["scratch_dir"])
    manifest = json.loads((path / token_scratch.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert path == root / "work" / "Project" / token_id
    assert captured["scratch_dir"] == str(path)
    assert manifest["project_id"] == PROJECT
    assert manifest["token_id"] == token_id
    assert manifest["scratch_path"] == str(path)


def test_issue_returns_before_background_sweep_finishes(owned, monkeypatch):
    token_id = "tok_20261009_000097"
    started, release = threading.Event(), threading.Event()
    threads = []

    def slow_sweep(project_id):
        started.set()
        release.wait(10)
        return 0

    original = token_scratch.sweep_on_issue
    monkeypatch.setattr(token_service, "_next_token_id", lambda: token_id)
    monkeypatch.setattr(token_service, "_active_pepper", lambda: ("v1", "pepper"))
    monkeypatch.setattr(token_service, "to_storage_relative", lambda path, _: str(path))
    monkeypatch.setattr(token_service, "get_store", lambda: _Store())
    monkeypatch.setattr(token_service.db_tokens, "create", lambda _: {})
    monkeypatch.setattr(token_service.db_events, "create", lambda _: None)
    monkeypatch.setattr(token_scratch, "sweep", slow_sweep)
    monkeypatch.setattr(token_scratch, "_last_sweep", {})
    monkeypatch.setattr(token_scratch, "_sweeping", set())
    monkeypatch.setattr(token_scratch, "sweep_on_issue", lambda project: threads.append(original(project)))

    try:
        issued = token_service.issue(PROJECT, None, "new", None, "user")
        assert issued["token_id"] == token_id
        assert started.wait(5)
        assert threads[0] is not None and threads[0].is_alive()
    finally:
        release.set()
    threads[0].join(5)
    assert not threads[0].is_alive()
    assert token_scratch._sweeping == set()


def test_issue_sweep_keeps_hourly_interval_and_single_flight(monkeypatch, caplog):
    calls, release = [], threading.Event()

    def slow_sweep(project_id):
        calls.append(project_id)
        release.wait(10)
        if len(calls) > 1:
            raise RuntimeError("sweep boom")
        return 0

    monkeypatch.setattr(token_scratch, "sweep", slow_sweep)
    monkeypatch.setattr(token_scratch, "_last_sweep", {})
    monkeypatch.setattr(token_scratch, "_sweeping", set())

    first = token_scratch.sweep_on_issue(PROJECT)
    try:
        assert first is not None
        assert token_scratch.sweep_on_issue(PROJECT) is None  # within the hour
        token_scratch._last_sweep[PROJECT] -= 3601
        assert token_scratch.sweep_on_issue(PROJECT) is None  # previous sweep still running
    finally:
        release.set()
    first.join(5)
    assert calls == [PROJECT]

    second = token_scratch.sweep_on_issue(PROJECT)  # hour elapsed and nothing running
    assert second is not None
    second.join(5)
    assert calls == [PROJECT, PROJECT]
    assert "token scratch issue sweep failed" in caplog.text
    assert token_scratch._sweeping == set()
    assert token_scratch.sweep_on_issue(PROJECT) is None


@pytest.mark.parametrize("scope,fail_at", [
    ("new", "insert"), ("new", "event"), ("chat", "claim"),
])
def test_issue_failure_removes_its_new_scratch(owned, monkeypatch, scope, fail_at):
    root, _, _ = owned
    token_id = "tok_20261009_000099"
    monkeypatch.setattr(token_service, "_next_token_id", lambda: token_id)
    monkeypatch.setattr(token_service, "_active_pepper", lambda: ("v1", "pepper"))
    monkeypatch.setattr(token_service, "to_storage_relative", lambda path, _: str(path))
    monkeypatch.setattr(token_service, "get_store", lambda: _Store())
    monkeypatch.setattr(token_scratch, "sweep_on_issue", lambda _: None)
    monkeypatch.setattr(token_service, "_resolve_chat_source_access", lambda *_: (None, True))
    monkeypatch.setattr(token_service.db_tokens, "create", lambda _: (_ for _ in ()).throw(RuntimeError("insert")) if fail_at == "insert" else {})
    monkeypatch.setattr(token_service.db_events, "create", lambda _: (_ for _ in ()).throw(RuntimeError("event")) if fail_at == "event" else None)
    if fail_at == "claim":
        from flowgate.interaction.chat.repository import user_chat_source_access
        monkeypatch.setattr(user_chat_source_access, "claim", lambda *_: (_ for _ in ()).throw(RuntimeError("claim")))

    with pytest.raises(RuntimeError, match=fail_at):
        token_service.issue(PROJECT, None, scope, None, "user")
    assert not (root / "work" / "Project" / token_id).exists()


def test_issue_skips_existing_folder_without_touching_its_contents(owned, monkeypatch):
    root, rows, _ = owned
    existing_id, existing = _scratch(root, 200, old=False)
    marker = existing / "keep.txt"
    marker.write_text("earlier owner", encoding="utf-8")
    fresh_id = "tok_20261009_" + "a" * 32
    ids = iter([existing_id, fresh_id])
    monkeypatch.setattr(token_service, "_next_token_id", lambda: next(ids))
    monkeypatch.setattr(token_service, "_active_pepper", lambda: ("v1", "pepper"))
    monkeypatch.setattr(token_service, "to_storage_relative", lambda path, _: str(path))
    monkeypatch.setattr(token_service, "get_store", lambda: _Store())
    monkeypatch.setattr(token_scratch, "sweep_on_issue", lambda _: None)
    monkeypatch.setattr(token_service.db_tokens, "create", lambda data: rows.update({data["token_id"]: data}))
    monkeypatch.setattr(token_service.db_events, "create", lambda _: None)
    issued = token_service.issue(PROJECT, None, "new", None, "user")
    assert issued["token_id"] == fresh_id
    assert marker.read_text(encoding="utf-8") == "earlier owner"
    assert list(rows) == [fresh_id]


def test_issue_collision_exhaustion_is_safe_503(owned, monkeypatch):
    from fastapi import HTTPException
    root, _, _ = owned
    token_id, folder = _scratch(root, 201, old=False)
    monkeypatch.setattr(token_service, "_next_token_id", lambda: token_id)
    monkeypatch.setattr(token_service, "_active_pepper", lambda: ("v1", "pepper"))
    monkeypatch.setattr(token_service, "to_storage_relative", lambda path, _: str(path))
    with pytest.raises(HTTPException) as error:
        token_service.issue(PROJECT, None, "new", None, "user")
    assert error.value.status_code == 503
    assert "FileExistsError" not in error.value.detail
    assert folder.exists()


def test_startup_sweeps_after_lease_recovery(monkeypatch):
    from flowgate.app import lifecycle as startup
    calls = []
    for name in ("configure_console_encoding", "record_deployment", "preload_singletons",
                 "recover_ai_invoke_leases", "sweep_ai_run_scratches", "sweep_token_scratches",
                 "recover_git_sessions", "encrypt_ai_provider_keys"):
        monkeypatch.setattr(startup, name, lambda name=name: calls.append(name))
    threads = []
    real_start = startup.start_scratch_sweeps
    monkeypatch.setattr(startup, "start_scratch_sweeps", lambda: threads.append(real_start()) or threads[-1])
    startup.run_all()
    # the sweeps run on one background thread started after lease recovery.
    assert len(threads) == 1 and threads[0].name == "startup-scratch-sweep"
    threads[0].join(10)
    assert not threads[0].is_alive()
    assert (calls.index("recover_ai_invoke_leases") < calls.index("sweep_ai_run_scratches")
            < calls.index("sweep_token_scratches"))


def test_startup_sweep_reclaims_old_manifest_orphan(owned, monkeypatch):
    root, _, _ = owned
    _, orphan = _scratch(root, 100)
    monkeypatch.setattr(token_scratch.db_projects, "list_projects", lambda: [{"project_id": PROJECT}])
    assert token_scratch.startup_sweep() == 1
    assert not orphan.exists()


def test_create_accepts_normal_storage_root(owned):
    root, _, _ = owned
    token_id = "tok_20261009_000101"
    child = root / "work" / "Project" / token_id
    token_scratch.create(PROJECT, token_id, child)
    assert (child / token_scratch.MANIFEST_NAME).is_file()


def test_create_rejects_linked_storage_root(owned, monkeypatch, tmp_path, caplog):
    real = tmp_path / "real_storage"
    real.mkdir()
    link = tmp_path / "linked_storage"
    try:
        link.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlink unavailable")
    monkeypatch.setattr(token_scratch.storage_paths, "get_storage_root", lambda: link)
    token_id = "tok_20261009_000102"
    with pytest.raises(token_scratch.TokenScratchStorageUnsafe) as caught:
        token_scratch.create(PROJECT, token_id, link / "work" / "Project" / token_id)
    assert isinstance(caught.value, ValueError)
    assert str(link) not in str(caught.value)
    assert "symlink" in caplog.text
    assert not (real / "work").exists()


def test_create_rejects_lstat_failure(owned, monkeypatch, caplog):
    root, _, _ = owned
    original = Path.lstat
    def fail_root(self, *args, **kwargs):
        if self == root:
            raise OSError("simulated lstat failure")
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, "lstat", fail_root)
    token_id = "tok_20261009_000103"
    with pytest.raises(token_scratch.TokenScratchStorageUnsafe):
        token_scratch.create(PROJECT, token_id, root / "work" / "Project" / token_id)
    assert "lstat_failed" in caplog.text


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows junction only")
def test_create_rejects_junction_storage_root(owned, monkeypatch, tmp_path):
    import subprocess
    target = tmp_path / "junction_target"
    target.mkdir()
    junction = tmp_path / "junction_root"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(target)],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        pytest.skip("junction creation unavailable")
    monkeypatch.setattr(token_scratch.storage_paths, "get_storage_root", lambda: junction)
    token_id = "tok_20261009_000104"
    with pytest.raises(token_scratch.TokenScratchStorageUnsafe):
        token_scratch.create(PROJECT, token_id, junction / "work" / "Project" / token_id)
    assert not (target / "work").exists()
