"""Where temp files go: a default temp folder that cannot be written, the Flow run folders a test made, and a Flow whose
work folder cannot be told."""
from __future__ import annotations

import tempfile

import pytest


@pytest.fixture
def no_default_temp(tmp_path, monkeypatch):
    """The default temp folder does not exist, so a temp file or folder made without ``dir`` fails."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "no-default-temp"))


@pytest.fixture
def made_run_folders(monkeypatch):
    """Every run folder ``run_folders`` made during the test, in order."""
    from flowgate.delivery.gate import run_folders

    real, made = run_folders.make_in, []

    def recording(root, kind, run_id):
        folder = real(root, kind, run_id)
        made.append(folder)
        return folder

    monkeypatch.setattr(run_folders, "make_in", recording)
    return made


@pytest.fixture
def failing_work_folder(monkeypatch):
    """``failing_work_folder(error)``: from now on telling the work folder of a Flow raises ``error``."""
    from flowgate.delivery.gate import run_folders

    def arm(error: Exception) -> None:
        def project_name(project_id):
            raise error

        monkeypatch.setattr(run_folders, "_project_name", project_name)

    return arm
