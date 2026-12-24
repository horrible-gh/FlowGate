"""What ``tools_install`` has to know about this computer and about tools that no archive list pins.

* the kind of computer (``platform_key``, ``linux_family``, ``is_musl``) and its name for the screens;
* ``guide``: why a tool cannot be installed here and what a person can do;
* the newest Gemini release, read from Google's own release list;
* where Playwright keeps its Chromium, and how to see that it runs;
* ``tools/python/sitecustomize.py``, which shows the Python packages below ``tools`` to the Python of an AI run.

Standard library only, as ``tools_install``. Nothing here starts a process or remembers anything.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import re
import shlex
import urllib.request

OS_RELEASE_FILE = Path("/etc/os-release")
MUSL_FOLDER = Path("/lib")
# LibreOffice does not join PATH on Windows and macOS.
OFFICE_FOLDERS = ((Path(os.environ.get("ProgramFiles") or r"C:\Program Files") / "LibreOffice" / "program",)
                  if os.name == "nt" else (Path("/Applications/LibreOffice.app/Contents/MacOS"),))

GEMINI_RELEASES = "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/"
GEMINI_DOWNLOADS = "https://storage.googleapis.com/antigravity-public/"
GEMINI_PACKED_NAME = "antigravity"                      # the only file of the archive
RELEASE_LIMIT = 64 * 1024                               # bytes of one entry of the release list

SYSTEM_PACKAGES = {"git": "git", "libreoffice": "libreoffice"}
PACKAGE_MANAGERS = {"debian": "apt-get", "redhat": "dnf", "alpine": "apk"}
DOWNLOAD_PAGES = {
    "git": "https://git-scm.com/downloads",
    "node": "https://nodejs.org/en/download",
    "libreoffice": "https://www.libreoffice.org/download/download-libreoffice/",
}

PYTHON_PATH_VARIABLE = "FLOWGATE_TOOLS_PYTHONPATH"
PYTHON_TOOLS = ("excel", "browser")                     # tools with a ``lib`` folder of Python packages
# First line of the installed ``playwright/__init__.py``: this copy uses the Chromium in its own folder.
OWN_BROWSER = '__import__("os").environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "0")  # added by FlowGate\n'
# Chrome for Windows does not answer ``--version``; it opens a window instead.
START_BROWSER = ("from playwright.sync_api import sync_playwright\n"
                 "with sync_playwright() as p:\n"
                 "    browser = p.chromium.launch()\n"
                 "    print(browser.version)\n"
                 "    browser.close()\n")

SITE_FILE = '''"""Written by FlowGate: the Python of an AI run finds the packages FlowGate installed, after all others."""
import os
import sys
from importlib.machinery import PathFinder

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDERS = [os.path.join(TOOLS, tool, "lib") for tool in ("excel", "browser")]


class _Packages:
    """Python asks this finder last. The folders stay out of sys.path: pip takes what lies there for
    installed, and would leave the package out of the virtual environment of a project."""

    @staticmethod
    def find_spec(name, path=None, target=None):
        return PathFinder.find_spec(name, FOLDERS) if path is None else None


def _run_hidden():
    """Python runs only the first sitecustomize it finds. Run the one that this file hides."""
    from importlib.util import module_from_spec

    here = os.path.dirname(os.path.abspath(__file__))
    spec = PathFinder.find_spec("sitecustomize", [entry for entry in sys.path if os.path.abspath(entry) != here])
    if spec is not None and spec.loader is not None:
        module = module_from_spec(spec)
        sys.modules["sitecustomize"] = module
        spec.loader.exec_module(module)


try:
    _run_hidden()       # Python reports an error of that file and goes on
finally:
    sys.meta_path.append(_Packages)
'''


# ── this computer ────────────────────────────────────────────────────────────

def platform_key() -> str:
    """``linux-x64``, ``windows-arm64`` and the like."""
    machine = platform.machine().lower()
    return platform.system().lower() + "-" + {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64"}.get(machine, machine)


def is_linux() -> bool:
    return platform_key().startswith("linux-")


def _os_release() -> dict[str, str]:
    values = {}
    try:
        for line in OS_RELEASE_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip("\"'")
    except OSError:
        pass
    return values


def linux_family() -> "str | None":
    """``debian``, ``redhat`` or ``alpine``, from ID and ID_LIKE of os-release."""
    values = _os_release()
    names = {values.get("ID", "").lower(), *values.get("ID_LIKE", "").lower().split()}
    for family, members in (("debian", {"debian", "ubuntu"}), ("redhat", {"rhel", "fedora", "centos"}),
                            ("alpine", {"alpine"})):
        if names & members:
            return family
    return None


def is_musl() -> bool:
    """Programs built for glibc do not start here. The same look as in the install script of Gemini."""
    return is_linux() and any(MUSL_FOLDER.glob("libc.musl-*.so.1"))


def release_platform() -> "str | None":
    """``linux_amd64`` and the like; None where neither Gemini nor Playwright's Chromium exists."""
    system, _, cpu = platform_key().partition("-")
    arch = {"x64": "amd64", "arm64": "arm64"}.get(cpu)
    if system not in ("linux", "windows", "darwin") or arch is None or is_musl():
        return None
    return f"{system}_{arch}"


def server_name() -> str:
    """The name of this server for a person: ``Alpine Linux``, ``Windows ARM64``."""
    name = _os_release().get("NAME") if is_linux() else None
    if name:
        return name
    system, _, cpu = platform_key().partition("-")
    system = {"darwin": "macOS", "windows": "Windows", "linux": "Linux"}.get(system, system)
    return f"{system} {cpu.upper() if cpu.startswith('arm') else cpu}".strip()


def office() -> "str | None":
    """LibreOffice in the folder of its own installer. On Windows ``soffice.com`` is the one that prints."""
    for folder in OFFICE_FOLDERS:
        for name in ("soffice.com", "soffice.exe", "soffice"):
            if (folder / name).is_file():
                return str(folder / name)
    return None


# ── package managers and what a person can do ────────────────────────────────

def package_steps(family: str, package: str) -> list[list[str]]:
    """The arguments for the package manager, one list per call."""
    if family == "alpine":
        return [["update"], ["add", package]]
    install = ["install", "-y", package]
    return [["update"], install] if family == "debian" else [install]


def _package_command(family: str, package: str) -> str:
    return {"debian": f"sudo apt-get update && sudo apt-get install -y {package}",
            "redhat": f"sudo dnf install -y {package}",
            "alpine": f"sudo apk add {package}"}[family]


def guide(tool: str, python: str, lib: Path) -> dict:
    """Why ``tool`` cannot be installed on this computer, and the command or page that helps.

    ``python`` and ``lib`` are the ones of the installed Playwright."""
    family = linux_family()
    reason, command, url = "unsupported", None, None
    if tool in ("claude", "codex"):
        reason = "needs_node"
    elif tool in SYSTEM_PACKAGES and family:
        reason, command = "needs_admin", _package_command(family, SYSTEM_PACKAGES[tool])
    elif tool == "node" and family == "alpine":
        reason, command = "by_hand", _package_command(family, "nodejs npm")
    elif tool in DOWNLOAD_PAGES:
        reason, url = "by_hand", DOWNLOAD_PAGES[tool]
    elif tool == "browser" and family == "debian" and release_platform():
        reason = "needs_admin"
        command = (f"sudo env {shlex.quote(f'PYTHONPATH={lib}')} {shlex.quote(python)}"
                   " -m playwright install-deps chromium")
    return {"reason": reason, "command": command, "url": url, "server": server_name()}


# ── Gemini ───────────────────────────────────────────────────────────────────

def gemini_build(timeout: float) -> dict:
    """The newest release for this computer. An answer that cannot be used is a ``ValueError``."""
    target = release_platform()
    request = urllib.request.Request(f"{GEMINI_RELEASES}{target}.json", headers={"User-Agent": "FlowGate-Tools/1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        release = json.loads(response.read(RELEASE_LIMIT))
    url, digest = (release.get("url"), release.get("sha512")) if isinstance(release, dict) else (None, None)
    if not isinstance(url, str) or not url.startswith(GEMINI_DOWNLOADS) or ".." in url.split("/"):
        raise ValueError(f"unexpected address in the release list: {url}")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{128}", digest):
        raise ValueError("the release list has no SHA-512")
    # Named after its content: the rest of an earlier release is never continued with a newer one.
    suffix = ".exe" if target.startswith("windows_") else ".tar.gz"
    return {"filename": f"agy-{digest[:16].lower()}{suffix}", "url": url, "sha512": digest.lower()}


# ── Python packages ──────────────────────────────────────────────────────────

def browser_check(python: str, lib: Path) -> "list[str] | None":
    """The command that shows whether the downloaded Chromium starts; None without a Chromium."""
    if os.name == "nt":
        return [python, "-c", START_BROWSER]
    browsers = lib / "playwright" / "driver" / "package" / ".local-browsers"
    for pattern in ("chromium-*/chrome-linux*/chrome", "chromium-*/chrome-mac*/*.app/Contents/MacOS/*"):
        for exe in sorted(browsers.glob(pattern)):
            return [str(exe), "--version"]
    return None


def site_folder(tools: Path) -> "str | None":
    """The folder for ``PYTHONPATH``, with its file in place; None while no Python packages are installed."""
    if not any((tools / tool / "lib").is_dir() for tool in PYTHON_TOOLS):
        return None
    target = tools / "python" / "sitecustomize.py"
    try:
        if not target.is_file() or target.read_text(encoding="utf-8") != SITE_FILE:
            target.parent.mkdir(parents=True, exist_ok=True)
            fresh = target.with_name("sitecustomize.new")
            with fresh.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(SITE_FILE)
            os.replace(fresh, target)
    except (OSError, ValueError):
        pass                            # an earlier file still does its work
    return str(target.parent) if target.is_file() else None
