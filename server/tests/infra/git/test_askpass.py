"""The fixed ASKPASS files beside infra/git/command.py: what git gets from them, and a call that cannot use them."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from flowgate.infra.git import command
from flowgate.infra.git.credentials import GitServiceError
from testkit.fakes.temp_folders import askpass_folder, no_default_temp  # noqa: F401 -- fixtures

SOURCE = Path(command.__file__).resolve().parent
LAUNCHER = "askpass.bat" if os.name == "nt" else "askpass.sh"
SECRET = "s3 cr$t\"'%x"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def credential() -> dict:
    """What git itself reads through the launcher, asked as for an https remote."""
    env = {**os.environ, "GIT_ASKPASS": str(command._askpass_launcher()), "FLOWGATE_ASKPASS_PYTHON": sys.executable,
           "FLOWGATE_GIT_ASK_USER": "someone", "FLOWGATE_GIT_ASK_PASS": SECRET, "GIT_TERMINAL_PROMPT": "0"}
    proc = subprocess.run(["git", "-c", "credential.helper=", "credential", "fill"], env=env, capture_output=True,
                          text=True, timeout=30, input="protocol=https\nhost=example.test\n\n")
    assert proc.returncode == 0, proc.stderr
    return dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)


def copy_of_the_files(folder: Path) -> Path:
    folder.mkdir()
    for name in ("askpass.py", "askpass.sh", "askpass.bat"):
        shutil.copy(SOURCE / name, folder / name)
    (folder / "askpass.sh").chmod(0o755)
    return folder


def test_git_reads_the_user_and_the_secret_through_the_launcher():
    answers = credential()

    assert (answers["username"], answers["password"]) == ("someone", SECRET)


def test_a_code_tree_path_with_spaces(tmp_path, askpass_folder):
    askpass_folder(copy_of_the_files(tmp_path / "with space"))

    assert credential()["password"] == SECRET


@pytest.mark.parametrize("missing", ["askpass.py", LAUNCHER])
def test_a_git_call_without_a_helper_file_is_refused(tmp_path, askpass_folder, missing):
    folder = copy_of_the_files(tmp_path / "helper")
    (folder / missing).unlink()
    askpass_folder(folder)

    with pytest.raises(GitServiceError) as caught:
        command._run_git(["--version"], secret="s")

    assert caught.value.code == "git_askpass_unavailable"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_a_git_call_whose_launcher_is_not_executable_is_refused(tmp_path, askpass_folder):
    folder = copy_of_the_files(tmp_path / "helper")
    (folder / "askpass.sh").chmod(0o644)
    askpass_folder(folder)

    with pytest.raises(GitServiceError) as caught:
        command._run_git(["--version"], secret="s")

    assert caught.value.code == "git_askpass_unavailable"
    assert (folder / "askpass.sh").stat().st_mode & 0o777 == 0o644  # the server changes no file of the code tree


def test_a_git_call_with_a_secret_makes_no_temp_folder(tmp_path, askpass_folder, no_default_temp, storage_root):
    askpass_folder(copy_of_the_files(tmp_path / "helper"))

    proc = command._run_git(["-c", 'alias.ask=!"$GIT_ASKPASS" Username', "ask"], username="someone", secret="s3cret")

    assert proc.returncode == 0 and proc.stdout.strip() == "someone", proc.stderr
    assert list(storage_root.iterdir()) == []
