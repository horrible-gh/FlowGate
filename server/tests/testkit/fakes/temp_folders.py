"""Where temp files go: a default temp folder that cannot be written, the Flow run folders a test made, the upload
files that moved to disk, a Flow whose work folder cannot be told, a file system without locks and another folder of
the git credential helper."""
from __future__ import annotations

import errno
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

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
def upload_spools(monkeypatch):
    """Every file the default multipart parser moved to disk during the test: ``spools`` are the files, ``folders``
    the folders they are in. Callables added to ``while_reading`` run right after a file has moved."""
    from flowgate.app.http import upload_temp

    real = upload_temp.UploadSpool.rollover
    kept = SimpleNamespace(spools=[], folders=[], while_reading=[])

    def recording(spool):
        in_memory = not spool._rolled
        real(spool)
        if in_memory and spool._rolled:
            kept.spools.append(spool)
            kept.folders.append(_folder_of(spool))
            for act in kept.while_reading:
                act()

    monkeypatch.setattr(upload_temp.UploadSpool, "rollover", recording)
    return kept


def _folder_of(spool) -> Path:
    """Where the unnamed file of ``spool`` is; on a host without ``/proc`` the folder it was told to use."""
    link = f"/proc/self/fd/{spool._file.fileno()}"
    if os.path.exists("/proc/self/fd"):
        return Path(os.readlink(link)).parent
    from flowgate.infra.storage import temp_root
    return temp_root.upload_folder()


@pytest.fixture
def failing_work_folder(monkeypatch):
    """``failing_work_folder(error)``: from now on telling the work folder of a Flow raises ``error``."""
    from flowgate.delivery.gate import run_folders

    def arm(error: Exception) -> None:
        def project_name(project_id):
            raise error

        monkeypatch.setattr(run_folders, "_project_name", project_name)

    return arm


@pytest.fixture
def failing_file_lock(monkeypatch):
    """``failing_file_lock()``: from now on the storage's OS file lock fails as on a file system without locks."""
    from flowgate.infra.storage import filesystem

    def arm() -> None:
        def lock(fd):
            raise OSError(errno.ENOLCK, "no locks")

        monkeypatch.setattr(filesystem, "lock_exclusive", lock)

    return arm


@pytest.fixture
def askpass_folder(monkeypatch):
    """``askpass_folder(folder)``: from now on git's credential helper files are looked up in ``folder``."""
    from flowgate.infra.git import command

    def use(folder) -> None:
        monkeypatch.setattr(command, "_ASKPASS_DIR", folder)

    return use


@pytest.fixture
def failing_sherpa_launch(monkeypatch):
    """``failing_sherpa_launch(step)``: from now on the sherpa runtime fails to make its diagnostics file
    (``"diagnostics"``) or to start its worker process (``"process"``)."""
    from flowgate.workspace.voice import sherpa_runtime

    def arm(step: str) -> None:
        def fail(*_args, **_kwargs):
            raise OSError(errno.ENOSPC if step == "diagnostics" else errno.EAGAIN, "refused")

        if step == "diagnostics":
            monkeypatch.setattr(sherpa_runtime, "tempfile", SimpleNamespace(TemporaryFile=fail))
        else:
            monkeypatch.setattr(sherpa_runtime, "subprocess",
                                SimpleNamespace(Popen=fail, DEVNULL=subprocess.DEVNULL))

    return arm
