"""Storage folder: every test gets its own root outside the repository."""
from __future__ import annotations

import pytest

STORAGE_ENV = "FLOWGATE_STORAGE_DIR"


@pytest.fixture
def storage_root(tmp_path, monkeypatch):
    """A per-test storage root; the server resolves it through ``FLOWGATE_STORAGE_DIR``."""
    root = tmp_path / "storage"
    root.mkdir()
    monkeypatch.setenv(STORAGE_ENV, str(root))
    return root


@pytest.fixture
def own_project_storage(storage_root, tmp_path, monkeypatch):
    """``own_project_storage(project_id)``: the system setting names ``storage_root`` instead of the environment (which
    would win over a project's setting), and the project gets a storage root of its own (returned)."""
    from flowgate.account.settings.repository import system_settings
    from flowgate.workspace.project.repository import projects

    system_settings.set_value("storage_root", str(storage_root))
    monkeypatch.delenv(STORAGE_ENV)

    def move(project_id):
        own = tmp_path / "own-storage"
        own.mkdir()
        projects.upsert_settings(project_id, {"storage_root_override": str(own)})
        return own

    return move


@pytest.fixture
def broken_run_scratch(monkeypatch):
    """``broken_run_scratch(project_id)``: the run scratch folders of that project cannot be told."""
    from flowgate.ai.invoke.engine import run_scratch

    broken: set[str] = set()
    chains = run_scratch._scratch_chains

    def answer(project_id):
        if project_id in broken:
            raise OSError("storage unavailable")
        return chains(project_id)

    monkeypatch.setattr(run_scratch, "_scratch_chains", answer)
    return broken.add


@pytest.fixture
def tracked_run(monkeypatch):
    """``tracked_run(run_id, scratch)``: this server holds a running run that uses ``scratch``."""
    from flowgate.ai.invoke import service

    def track(run_id, scratch):
        monkeypatch.setitem(service._runs, run_id,
                            {"run_id": run_id, "status": "running", "scratch_dir": str(scratch)})

    return track


@pytest.fixture
def unreadable_leases(monkeypatch):
    """``unreadable_leases()``: from then on the run leases cannot be read."""
    from flowgate.ai.invoke.repository import group_ai_leases

    def fail(_run_id):
        raise RuntimeError("database unavailable")

    return lambda: monkeypatch.setattr(group_ai_leases, "get_by_run_id", fail)


@pytest.fixture
def report_originals(tmp_path, monkeypatch):
    """The TV/TVR original folders ``(current, archive)``, created outside the storage root and the repository."""
    from flowgate.infra.storage import paths

    monkeypatch.setattr(paths, "_REPORT_ORIGINALS_BASE", tmp_path / "originals")
    folders = paths.report_original_dirs()
    for folder in folders:
        folder.mkdir(parents=True)
    return folders
