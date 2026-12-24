"""Excel and the browser: installed with pip into a folder of their own, and found by the Python of an AI run."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import tools_install

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")

DEBIAN = "NAME=Ubuntu\nID=ubuntu\nID_LIKE=debian\n"


def python(installer, code: str, *before, **env) -> str:
    """What the real Python prints in the environment of an AI run; ``before`` are folders in front."""
    path = os.pathsep.join([*map(str, before), installer.python_path()])
    done = subprocess.run([sys.executable, "-c", code], env={"PYTHONPATH": path, **env}, capture_output=True,
                          text=True, timeout=50)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def package(folder: Path, name: str, text: str) -> Path:
    (folder / name).mkdir(parents=True)
    (folder / name / "__init__.py").write_text(text, encoding="utf-8")
    return folder


def commands(installer) -> list[str]:
    """The Python modules that were started, in short: ``pip install``, ``playwright install-deps`` ..."""
    return [" ".join(call["args"][1:3]) for call in installer.calls() if call["args"][0] == "-m"]


def test_excel_is_installed_and_removed_as_a_folder(installer):
    installer.install("excel")

    view = installer.view("excel")
    assert (view["state"], view["version"], view["update_version"], view["can_install"], view["can_remove"]) == (
        "installed", None, None, True, True)
    assert view["path"] == str(installer.tools_dir / "excel" / "lib")
    options = installer.calls()[0]["args"]
    assert options[:5] == ["-m", "pip", "install", "--only-binary", ":all:"] and options[-1] == "openpyxl"
    assert tools_install.path_dirs(installer.data_dir) == []
    assert python(installer, "import openpyxl; print(openpyxl.OWNER)") == "flowgate"

    tools_install.remove_tool(installer.data_dir, "excel")

    assert installer.view("excel")["state"] == "missing" and not (installer.tools_dir / "excel").exists()
    assert installer.python_path() is None


@pytest.mark.parametrize("mode, error", [("fail", "pip_failed"), ("broken", "test_failed")])
def test_failed_reinstall_keeps_the_working_package(installer, mode, error):
    installer.install("excel")
    installer.python_mode("openpyxl", mode)

    assert installer.install("excel", reinstall=True)["excel"]["error"] == error

    assert (installer.view("excel")["state"], installer.view("excel")["error"]) == ("installed", error)
    assert python(installer, "import openpyxl; print(openpyxl.OWNER)") == "flowgate"


def test_browser_lies_in_the_folder_of_its_package(installer):
    item = installer.install("browser")["browser"]

    assert (item["state"], installer.view("browser")["state"], installer.view("browser")["version"]) == (
        "done", "installed", None)
    assert commands(installer) == ["pip install", "playwright install"]
    assert [call["browsers"] for call in installer.calls()] == [None, "0"]
    assert list((installer.tools_dir / "browser" / "lib").rglob("chrome"))
    tools_install.remove_tool(installer.data_dir, "browser")
    assert not (installer.tools_dir / "browser").exists()


def test_installed_playwright_uses_its_own_chromium_unless_told_otherwise(installer):
    installer.install("browser")
    code = "import os, playwright; print(os.environ['PLAYWRIGHT_BROWSERS_PATH'])"

    assert python(installer, code) == "0"
    assert python(installer, code, PLAYWRIGHT_BROWSERS_PATH="/work/browsers") == "/work/browsers"
    assert "PLAYWRIGHT_BROWSERS_PATH" not in os.environ


@pytest.mark.parametrize("part, mode, error", [
    ("playwright", "fail", "pip_failed"), ("chromium", "fail", "download_failed")])
def test_browser_that_cannot_be_downloaded_leaves_nothing(installer, part, mode, error):
    installer.python_mode(part, mode)

    assert installer.install("browser")["browser"]["error"] == error
    assert installer.view("browser")["state"] == "failed" and not (installer.tools_dir / "browser").exists()


def test_browser_without_system_packages_waits_for_the_person_and_is_not_downloaded_again(installer):
    installer.linux(DEBIAN, administrator=False)
    installer.browser_libraries(False)

    item = installer.install("browser")["browser"]

    lib = installer.tools_dir / "browser" / "lib"
    assert (item["state"], item["stage"], item["error"]) == ("failed", "test", "system_packages_required")
    assert installer.installed_json()["tools"]["browser"]["error"] == "system_packages_required"
    view = installer.view("browser", recheck=True)
    assert (view["state"], view["error"], view["can_install"], view["can_remove"]) == (
        "failed", "system_packages_required", False, True)
    assert view["guide"] == {"reason": "needs_admin", "url": None, "server": "Ubuntu", "command": (
        f"sudo env PYTHONPATH={lib} {installer.python} -m playwright install-deps chromium")}

    installer.browser_libraries(True)
    assert installer.view("browser")["state"] == "failed"
    view = installer.view("browser", recheck=True)

    assert (view["state"], view["error"], view["guide"]) == ("installed", None, None)
    assert installer.installed_json()["tools"]["browser"]["error"] is None
    assert installer.view("browser")["state"] == "installed"
    assert commands(installer) == ["pip install", "playwright install"]


def test_waiting_browser_is_removed_like_an_installed_one(installer):
    installer.browser_libraries(False)
    installer.install("browser")

    tools_install.remove_tool(installer.data_dir, "browser")

    view = installer.view("browser")
    assert (view["state"], view["error"], view["can_install"], view["guide"]) == ("missing", None, True, None)


def test_later_failure_does_not_hide_that_system_packages_are_missing(installer):
    installer.linux(DEBIAN, administrator=False)
    installer.browser_libraries(False)
    installer.install("browser")
    installer.python_mode("playwright", "fail")

    installer.install("browser")

    view = installer.view("browser")
    assert (view["state"], view["error"]) == ("failed", "system_packages_required")


@pytest.mark.parametrize("sudo", [False, True])
def test_administrator_gets_the_system_packages_before_the_check(installer, sudo):
    installer.linux(DEBIAN, administrator=not sudo)
    installer.browser_libraries(False)
    if sudo:
        installer.allow_sudo()

    assert installer.install("browser")["browser"]["state"] == "done"

    assert commands(installer) == ["pip install", "playwright install", "playwright install-deps"]
    calls = [call for call in installer.sudo_calls() if call != "true"]
    assert len(calls) == sudo
    if sudo:
        assert calls[0].startswith("env PYTHONPATH=") and calls[0].endswith("-m playwright install-deps chromium")


def test_browser_that_does_not_start_with_its_packages_is_not_kept(installer):
    installer.linux(DEBIAN)
    installer.browser_libraries(False)
    installer.python_mode("chromium", "never starts")

    assert installer.install("browser")["browser"]["error"] == "test_failed"
    assert not (installer.tools_dir / "browser").exists()


def test_working_browser_is_not_replaced_by_one_that_cannot_start(installer):
    installer.install("browser")
    chrome = next((installer.tools_dir / "browser").rglob("chrome"))
    chrome.write_text("#!/bin/sh\necho 'Chrome 150.1'\n", encoding="utf-8")
    installer.browser_libraries(False)

    assert installer.install("browser", reinstall=True)["browser"]["error"] == "test_failed"

    assert installer.view("browser")["state"] == "installed" and "150.1" in chrome.read_text(encoding="utf-8")


def test_packages_can_be_imported_but_are_not_installed_for_pip(installer):
    installer.install("excel", "browser")
    for tool, name in (("excel", "openpyxl"), ("browser", "playwright")):
        info = installer.tools_dir / tool / "lib" / f"{name}-0.0.1.dist-info"
        info.mkdir(exist_ok=True)
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 0.0.1\n", encoding="utf-8")
    # pip looks for installed packages in the same way: in the folders of sys.path.
    code = ("import json, sys, openpyxl, playwright; from importlib.metadata import distributions; print(json.dumps("
            "[openpyxl.__file__, playwright.__file__, sys.path, [str(d.locate_file('')) for d in distributions()]]))")

    excel, browser, path, installed = json.loads(python(installer, code))

    lib = [str(installer.tools_dir / tool / "lib") for tool in ("excel", "browser")]
    assert [str(Path(file).parent.parent) for file in (excel, browser)] == lib
    assert not set(lib) & {*path, *installed}


def test_package_of_the_project_wins(installer):
    installer.install("excel")
    project = package(installer.folder / "project", "openpyxl", "OWNER = 'project'\n")

    assert python(installer, "import openpyxl; print(openpyxl.OWNER)", project) == "project"


def test_package_in_a_virtual_environment_wins(installer):
    installer.install("excel")
    home = installer.folder / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(home)], check=True, timeout=60)
    ask = "import sysconfig; print(sysconfig.get_path('purelib'))"
    own = {"env": {"PYTHONPATH": installer.python_path()}, "text": True, "timeout": 50}
    packages = Path(subprocess.check_output([home / "bin" / "python", "-c", ask], **own).strip())
    show = [home / "bin" / "python", "-c", "import openpyxl; print(openpyxl.OWNER)"]

    assert subprocess.check_output(show, **own).strip() == "flowgate"
    package(packages, "openpyxl", "OWNER = 'project'\n")

    assert subprocess.check_output(show, **own).strip() == "project"


@pytest.mark.parametrize("ending", ["", "raise RuntimeError('broken')\n"])
def test_sitecustomize_that_was_there_still_runs(installer, ending):
    installer.install("excel")
    other = installer.folder / "other"
    other.mkdir()
    (other / "sitecustomize.py").write_text("import sys\nsys.seen = __file__\n" + ending, encoding="utf-8")
    # The folder of FlowGate in front, as ``child_env`` puts it and as the site folders always come later.
    path = os.pathsep.join([installer.python_path(), str(other)])

    done = subprocess.run([sys.executable, "-c", "import sys, openpyxl; print(sys.seen, openpyxl.OWNER)"],
                          env={"PYTHONPATH": path}, capture_output=True, text=True, timeout=50)

    assert (done.returncode, done.stdout.split()) == (0, [str(other / "sitecustomize.py"), "flowgate"])
    assert ("broken" in done.stderr) == bool(ending)


def test_python_folder_is_written_again_when_it_is_damaged(installer):
    installer.install("excel")
    path = Path(installer.python_path()) / "sitecustomize.py"
    text = path.read_text(encoding="utf-8")
    path.write_text("raise SystemExit(3)\n", encoding="utf-8")

    tools_install.apply_process_path(installer.data_dir)

    assert path.read_text(encoding="utf-8") == text
