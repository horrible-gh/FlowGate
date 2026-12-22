"""Installs Git, Node.js, Claude and Codex into ``<data folder>/tools``.

Shared by the install app and the main server. The install app can import neither ``config``,
``routers.main`` nor ``flowgate``, so this module uses the standard library only. Every process
an install needs (npm, the package manager, the version checks) is started here.

Files below ``<data folder>/tools``:

* ``git``, ``node``, ``claude``, ``codex``: one folder per installed tool, replaced as a whole;
* ``installed.json``: ``{"tools": {<tool>: {version, path, managed, error, skipped}}}``; fields
  written by others are kept;
* ``install.json``: the last install job, so a restarted server can report an interrupted one;
* ``.downloads``, ``.staging``: partial downloads, folders being built;
* ``.old``: replaced folders, and ``<tool>.json`` while a folder and its record are being exchanged.
  A server that finds this file puts the earlier folder and record back.

Failures are ``ToolsError(code, status)``; the screens turn the code into a sentence. Commands and
arguments are fixed here: from outside only a tool name is accepted, and only as a known name.
"""
from __future__ import annotations

import atexit
from collections import deque
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shlex
import shutil
import signal
import stat
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile

BASE_DIR = Path(__file__).resolve().parent
CATALOG_FILE = BASE_DIR / "tools_catalog.json"
OS_RELEASE_FILE = Path("/etc/os-release")

TOOLS = ("git", "node", "claude", "codex", "gemini")
INSTALLABLE = ("git", "node", "claude", "codex")        # also the order of installation
COMMANDS = {"git": "git", "node": "node", "claude": "claude", "codex": "codex", "gemini": "agy"}
NPM_PACKAGES = {"claude": "@anthropic-ai/claude-code", "codex": "@openai/codex"}
NODE_MINIMUM = {"claude": 18, "codex": 16}              # major version each package asks for
LOGIN_ARGS = {"claude": "auth login", "codex": "login"}

LOG_LINES = 40
CHUNK = 256 * 1024
ARCHIVE_LIMIT = 1024 ** 3                               # unpacked bytes
ARCHIVE_ENTRIES = 50_000
NETWORK_TIMEOUT = 30
CHECK_TIMEOUT = 60
NPM_TIMEOUT = 1800
FAILED_CHECK_TTL = 30                                   # seconds a failed version check is remembered
SUDO_CHECK_TTL = 300

_VERSION = re.compile(r"(\d+(?:\.\d+)+)(?:\.windows\.(\d+))?")
_PRIVATE_ENV = re.compile(r"^(?:FLOWGATE_|DB_|SECRET_KEY$)", re.IGNORECASE)
_SECRET_TEXT = re.compile(
    r"(?i)((?:token|password|secret|authorization|_auth)[\"']?\s*[=:]\s*(?:bearer\s+)?)[^\s&\"']+")
_URL_LOGIN = re.compile(r"(\w+://)[^/\s@]+@")

_lock = threading.RLock()               # job state and the JSON files
_current: "_Job | None" = None          # the last job this process started
_versions: dict = {}                    # {(path, mtime, size): (version | None, valid until | None)}
_sudo: "tuple[bool, float] | None" = None
_running: "subprocess.Popen | None" = None      # the child to end when the server exits
_added_folders: frozenset = frozenset()          # what this process put into its PATH
_exiting = threading.Event()


class ToolsError(Exception):
    def __init__(self, code: str, status: int = 500):
        super().__init__(code)
        self.code, self.status = code, status


class _Cancelled(Exception):
    pass


class _ServerExit(Exception):
    pass


class _Job:
    def __init__(self, root: Path, tools: list[str]):
        self.id, self.root, self.state = uuid.uuid4().hex, root, "running"
        self.cancel = threading.Event()
        self.final_step = False         # a package manager runs or a folder is exchanged: no cancel
        self.items = [{"tool": tool, "stage": "waiting", "state": "waiting", "received": None, "total": None,
                       "error": None, "log_tail": deque(maxlen=LOG_LINES)} for tool in tools]
        self.thread: "threading.Thread | None" = None

    def view(self) -> dict:
        with _lock:
            return {"id": self.id, "state": self.state,
                    "cancellable": self.state == "running" and not self.final_step and not self.cancel.is_set(),
                    "items": [{**item, "log_tail": list(item["log_tail"])} for item in self.items]}

    def check_cancel(self) -> None:
        if self.cancel.is_set():
            raise _Cancelled()

    def enter_final_step(self) -> None:
        """A cancel accepted so far ends the tool here; from now until the next tool it is refused."""
        with _lock:
            self.check_cancel()
            self.final_step = True


# ── folders and files ────────────────────────────────────────────────────────

def default_data_dir() -> Path:
    """Same rule as the install app: FLOWGATE_STORAGE_DIR, else ``storage`` next to ``server/``."""
    return Path((os.environ.get("FLOWGATE_STORAGE_DIR") or "").strip() or BASE_DIR.parent / "storage")


def _root(data_dir) -> Path:
    return Path(data_dir).absolute() / "tools"


def _bin_dir(folder: Path, tool: str) -> Path:
    if tool == "git":
        return folder / "cmd"
    if tool == "node":
        return folder if os.name == "nt" else folder / "bin"
    return folder / "node_modules" / ".bin"


def _exe(folder: Path, tool: str) -> Path:
    name = COMMANDS[tool]
    if os.name == "nt":
        name += ".cmd" if tool in NPM_PACKAGES else ".exe"
    return _bin_dir(folder, tool) / name


def _managed_exe(root: Path, tool: str) -> "Path | None":
    """The executable FlowGate installed. A folder gets its final name only after its check passed."""
    if tool not in INSTALLABLE:
        return None
    exe = _exe(root / tool, tool)
    return exe if exe.is_file() else None


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    """Temp file in the same folder, then one replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _record(data: dict, tool: str) -> dict:
    tools = data.get("tools")
    entry = tools.get(tool) if isinstance(tools, dict) else None
    return entry if isinstance(entry, dict) else {}


def _update_record(root: Path, tool: str, **fields) -> None:
    """Change the engine's fields of one tool in ``installed.json``; everything else stays."""
    with _lock:
        data = _read_json(root / "installed.json")
        if not isinstance(data.get("tools"), dict):
            data["tools"] = {}
        data["tools"][tool] = {"version": None, "path": None, "managed": False, "error": None, "skipped": False,
                               **_record(data, tool), **fields}
        _write_json(root / "installed.json", data)


def _catalog(tool: str) -> dict:
    entry = _read_json(CATALOG_FILE).get(tool)
    return entry if isinstance(entry, dict) else {}


def _platform_key() -> str:
    machine = platform.machine().lower()
    return platform.system().lower() + "-" + {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64"}.get(machine, machine)


def _build(tool: str) -> "dict | None":
    """The pinned archive of a tool for this computer."""
    return (_catalog(tool).get("builds") or {}).get(_platform_key())


# ── versions ─────────────────────────────────────────────────────────────────

def _parse_version(text: str) -> "str | None":
    """``git version 2.56.1.windows.2`` is 2.56.1.2, as in the MinGit file names."""
    match = _VERSION.search(text or "")
    return ".".join(part for part in match.groups() if part) if match else None


def _version_key(version: "str | None") -> tuple:
    return tuple(int(part) for part in re.findall(r"\d+", version or ""))


def _major(version: "str | None") -> int:
    return (_version_key(version) or (0,))[0]


def _child_env(path: "str | None" = None) -> dict[str, str]:
    """The server's environment without the server's own settings and keys."""
    env = {key: value for key, value in os.environ.items() if not _PRIVATE_ENV.match(key)}
    if path is not None:
        env["PATH"] = path
    return env


def _quick_run(argv: list[str], env: dict[str, str]) -> "tuple[int | None, str]":
    try:
        done = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=20,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None, ""
    return done.returncode, done.stdout.decode("utf-8", "replace")


def _probe_version(exe: "Path | str", env: dict[str, str]) -> "str | None":
    """What ``<exe> --version`` reports; None when it does not run. Remembered until the file changes."""
    try:
        info = os.stat(exe)
    except OSError:
        return None
    key = (str(exe), info.st_mtime_ns, info.st_size)
    known = _versions.get(key)
    if known and (known[1] is None or time.monotonic() < known[1]):
        return known[0]
    code, output = _quick_run([str(exe), "--version"], env)
    version = _parse_version(output) if code == 0 else None
    _versions[key] = (version, None if version else time.monotonic() + FAILED_CHECK_TTL)
    return version


# ── tools of the computer, PATH ──────────────────────────────────────────────

def _path_key(folder) -> str:
    return os.path.normcase(os.path.normpath(str(folder)))


def _own_folders(root: Path) -> set[str]:
    """The tool folders of this data folder, and those of another one chosen earlier in the wizard."""
    return _added_folders | {_path_key(_bin_dir(root / tool, tool)) for tool in INSTALLABLE}


def _foreign_path(root: Path) -> str:
    """PATH without the folders FlowGate adds itself."""
    own = _own_folders(root)
    parts = os.environ.get("PATH", "").split(os.pathsep)
    return os.pathsep.join(part for part in parts if part and _path_key(part) not in own)


def _system_exe(root: Path, command: str) -> "str | None":
    return shutil.which(command, path=_foreign_path(root))


def _system_tool(root: Path, tool: str) -> "tuple[str, str] | None":
    """``(version, path)`` of a working tool that FlowGate did not install."""
    exe = _system_exe(root, COMMANDS[tool])
    if exe is None:
        return None
    # Node decides the order of PATH, so its own check cannot use the ordered PATH.
    env = _child_env() if tool == "node" else _child_env(_path_with_tools(root))
    version = _probe_version(exe, env)
    return (version, exe) if version else None


def _managed_node_first(root: Path) -> bool:
    """The Node of the computer is older than the AI tools need."""
    system = _system_tool(root, "node")
    return system is not None and _major(system[0]) < max(NODE_MINIMUM.values())


def _path_with_tools(root: Path) -> str:
    """The PATH of this process with the installed tools in place (unchanged when there are none)."""
    current = os.environ.get("PATH", "")
    own = _own_folders(root)
    parts = current.split(os.pathsep) if current else []
    rest = [part for part in parts if not part or _path_key(part) not in own]
    dirs = _tool_dirs(root)
    if not dirs and len(rest) == len(parts):
        return current
    front = []
    if _managed_exe(root, "node") and _managed_node_first(root):
        front = [str(_bin_dir(root / "node", "node"))]
    return os.pathsep.join(front + rest + [folder for folder in dirs if folder not in front])


def _tool_dirs(root: Path) -> list[str]:
    return [str(_bin_dir(root / tool, tool)) for tool in ("node", "claude", "codex", "git") if _managed_exe(root, tool)]


def path_dirs(data_dir) -> list[str]:
    """Folders of the tools FlowGate installed, Git last."""
    return _tool_dirs(_root(data_dir))


def apply_process_path(data_dir) -> None:
    """Put the installed tools into this process's PATH: at the end, so tools of the computer win,
    except a Node installed because the computer's Node is too old. Repeating changes nothing."""
    global _added_folders
    path = _path_with_tools(_root(data_dir))
    _added_folders |= {_path_key(folder) for folder in path_dirs(data_dir)}
    if path != os.environ.get("PATH", ""):
        os.environ["PATH"] = path


def _npm_script(folder: Path) -> Path:
    modules = folder / "node_modules" if os.name == "nt" else folder / "lib" / "node_modules"
    return modules / "npm" / "bin" / "npm-cli.js"


def _system_npm(root: Path, node: str) -> "list[str] | None":
    npm = _system_exe(root, "npm")
    if npm is None:
        return None
    real = Path(os.path.realpath(npm))
    for script in (real, real.parent / "node_modules" / "npm" / "bin" / "npm-cli.js"):
        if script.name == "npm-cli.js" and script.is_file():
            return [node, str(script)]
    return None if os.name == "nt" else [npm]


def _managed_version(root: Path, tool: str, exe: Path) -> "str | None":
    entry = _record(_read_json(root / "installed.json"), tool)
    if entry.get("path") == str(exe) and isinstance(entry.get("version"), str):
        return entry["version"]
    return _probe_version(exe, _child_env(_path_with_tools(root)))


def _node_runtime(root: Path, minimum: int) -> "tuple[str, list[str]] | None":
    """``(node, npm command)`` that can install and run a package asking for ``minimum``."""
    system = _system_tool(root, "node")
    if system and _major(system[0]) >= minimum:
        npm = _system_npm(root, system[1])
        if npm:
            return system[1], npm
    exe = _managed_exe(root, "node")
    if exe and _major(_managed_version(root, "node", exe)) >= minimum and _npm_script(root / "node").is_file():
        return str(exe), [str(exe), str(_npm_script(root / "node"))]
    return None


# ── Git from the package manager ─────────────────────────────────────────────

def _linux_family() -> "str | None":
    """``debian`` or ``redhat``, from ID and ID_LIKE of os-release."""
    values = {}
    try:
        for line in OS_RELEASE_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip("\"'").lower()
    except OSError:
        return None
    names = {values.get("ID", ""), *values.get("ID_LIKE", "").split()}
    if names & {"debian", "ubuntu"}:
        return "debian"
    return "redhat" if names & {"rhel", "fedora", "centos"} else None


def _is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _sudo_works() -> bool:
    global _sudo
    if _sudo is None or time.monotonic() >= _sudo[1]:
        sudo = shutil.which("sudo")
        works = sudo is not None and _quick_run([sudo, "-n", "true"], _child_env())[0] == 0
        _sudo = works, time.monotonic() + SUDO_CHECK_TTL
    return _sudo[0]


def _package_commands() -> "list[list[str]] | None":
    """The commands that install Git without asking for a password, or None."""
    family = _linux_family()
    manager = shutil.which({"debian": "apt-get", "redhat": "dnf"}.get(family, "")) if family else None
    if manager is None:
        return None
    if _is_root():
        prefix = []
    elif _sudo_works():
        prefix = [shutil.which("sudo"), "-n"]
    else:
        return None
    commands = [[*prefix, manager, "install", "-y", "git"]]
    return [[*prefix, manager, "update"], *commands] if family == "debian" else commands


def _manual_git_command() -> "str | None":
    return {"debian": "sudo apt-get update && sudo apt-get install -y git",
            "redhat": "sudo dnf install -y git"}.get(_linux_family())


# ── what the screens read ────────────────────────────────────────────────────

def _login_command(root: Path, tool: str, exe: str) -> str:
    node = _managed_exe(root, "node")
    runtime = _node_runtime(root, NODE_MINIMUM[tool])
    if runtime is None or runtime[0] != str(node):
        node = None                     # the Node of the computer is used, as for the install
    if os.name == "nt":                 # PowerShell
        def quoted(text):
            return "'" + str(text).replace("'", "''") + "'"
        prefix = f"$env:Path = {quoted(str(node.parent) + ';')} + $env:Path; " if node else ""
        return f"{prefix}& {quoted(exe)} {LOGIN_ARGS[tool]}"
    prefix = f"PATH={shlex.quote(str(node.parent))}:\"$PATH\" " if node else ""
    return f"{prefix}{shlex.quote(exe)} {LOGIN_ARGS[tool]}"


def _can_install(root: Path, tool: str, managed: bool, system) -> bool:
    if tool == "git":
        return managed or system is None and (_build("git") is not None or _package_commands() is not None)
    if tool == "node":
        if _build("node") is None:
            return False
        return managed or system is None or _node_runtime(root, max(NODE_MINIMUM.values())) is None
    if system is not None and not managed:
        return False
    return _build("node") is not None or _node_runtime(root, NODE_MINIMUM[tool]) is not None


def _tool_view(root: Path, data: dict, tool: str) -> dict:
    entry = _record(data, tool)
    view = {"tool": tool, "state": "missing", "version": None, "path": None, "managed": False,
            "can_install": False, "can_remove": False, "update_version": None,
            "skipped": entry.get("skipped") is True, "error": None, "manual_command": None, "login_command": None}
    if tool == "gemini":
        exe = _system_exe(root, COMMANDS[tool])
        view["state"] = "system" if exe else "manual"
        if exe:
            view.update(path=exe, version=_probe_version(exe, _child_env(_path_with_tools(root))))
        return view
    error = entry["error"] if isinstance(entry.get("error"), str) else None
    managed = _managed_exe(root, tool)
    system = None if managed else _system_tool(root, tool)
    view["can_install"] = _can_install(root, tool, managed is not None, system)
    if managed:
        version = _managed_version(root, tool, managed)
        view.update(state="installed", version=version, path=str(managed), managed=True, error=error)
        view["can_remove"] = tool != "node" or not _managed_ai_tools(root)
        newest = _catalog(tool).get("version") if tool not in NPM_PACKAGES and _build(tool) else None
        if newest and _version_key(newest) > _version_key(version):
            view["update_version"] = newest
    elif system:
        # An old failure is over once the computer has a usable tool.
        view.update(state="system", version=system[0], path=system[1], error=error if view["can_install"] else None)
    elif error:
        view.update(state="failed", error=error)
    if tool == "git" and not managed and not system and not view["can_install"]:
        view["manual_command"] = _manual_git_command()
    if tool in NPM_PACKAGES and view["path"]:
        view["login_command"] = _login_command(root, tool, view["path"])
    return view


def snapshot(data_dir) -> dict:
    """The whole state for a screen. Reads only; creates no folder."""
    root = _root(data_dir)
    install = _last_job(root)
    data = _read_json(root / "installed.json")
    return {"data_dir": str(root.parent), "tools_dir": str(root), "in_container": os.path.exists("/.dockerenv"),
            "install": install, "tools": [_tool_view(root, data, tool) for tool in TOOLS]}


# ── jobs ─────────────────────────────────────────────────────────────────────

def is_busy() -> bool:
    with _lock:
        return _current is not None and _current.state == "running"


def _outcome(items: list) -> str:
    states = {item["state"] for item in items}
    return "cancelled" if "cancelled" in states else "failed" if states - {"done"} else "done"


def _last_job(root: Path) -> "dict | None":
    """The running or last job of this data folder. One that a server exit cut off becomes failed."""
    with _lock:
        live = _current if _current is not None and _current.root == root else None
        if live is not None and live.state == "running":
            return live.view()
        try:
            _undo_exchanges(root)
            settled = True
        except (OSError, ToolsError):
            settled = False             # tried again on the next read
        if live is not None:
            return live.view()
        saved = _read_json(root / "install.json")
        if not isinstance(saved.get("id"), str) or not isinstance(saved.get("items"), list):
            return None
        items = []
        for item in saved["items"]:
            if isinstance(item, dict) and item.get("tool") in TOOLS:
                log = item.get("log_tail")
                kept = {key: item.get(key) for key in ("tool", "stage", "state", "received", "total", "error")}
                items.append({**kept, "log_tail": log[-LOG_LINES:] if isinstance(log, list) else []})
        job = {"id": saved["id"], "state": saved.get("state"), "cancellable": False, "items": items}
        if job["state"] in ("done", "failed", "cancelled"):
            return job
        cut_off = [item for item in items if item["state"] not in ("done", "failed", "cancelled")]
        for item in cut_off:
            item.update(state="failed", error="interrupted")
        job["state"] = "failed" if cut_off else _outcome(items)
        if not settled:
            return job
        try:
            for item in cut_off:
                _update_record(root, item["tool"], error="interrupted")
            _write_json(root / "install.json", job)
        except OSError:
            pass                        # still reported as failed; tried again on the next read
        return job


def get_install(data_dir, install_id: str) -> dict:
    job = _last_job(_root(data_dir))
    if job is None or job["id"] != install_id:
        raise ToolsError("install_not_found", 404)
    return job


def cancel_install(install_id: str) -> dict:
    with _lock:
        if _current is None or _current.id != install_id:
            raise ToolsError("install_not_found", 404)
        if _current.state != "running" or _current.final_step:
            raise ToolsError("not_cancellable", 409)
        _current.cancel.set()
        return _current.view()


def _needs_install(root: Path, tool: str, reinstall: bool) -> bool:
    """False for a tool of the computer and for an installed one that is current."""
    managed = _managed_exe(root, tool)
    if managed:
        newest = _catalog(tool).get("version") if tool not in NPM_PACKAGES else None
        return reinstall or bool(newest and _version_key(newest) > _version_key(_managed_version(root, tool, managed)))
    if tool == "node":
        return _node_runtime(root, max(NODE_MINIMUM.values())) is None
    return _system_tool(root, tool) is None


def start_install(data_dir, tools, skipped=(), reinstall: bool = False) -> dict:
    """Start one background job for ``tools`` and return it. Node.js joins the job when an AI tool
    needs it. Tools that are already there finish at once; ``skipped`` is only recorded."""
    global _current
    root = _root(data_dir)
    tools, skipped = tuple(tools), tuple(skipped)
    if any(tool not in INSTALLABLE for tool in tools) or any(tool not in TOOLS for tool in skipped):
        raise ToolsError("unknown_tool", 422)
    with _lock:
        if is_busy():
            raise ToolsError("install_busy", 409)
        _last_job(root)                 # settles a job that an earlier server left behind
        try:
            _undo_exchanges(root)       # a new job empties .old, so nothing may be left to put back
        except OSError:
            raise ToolsError("write_failed", 500) from None
    wanted = {tool for tool in tools if _needs_install(root, tool, reinstall)}
    minimum = max((NODE_MINIMUM[tool] for tool in wanted if tool in NPM_PACKAGES), default=0)
    if minimum and _node_runtime(root, minimum) is None:
        wanted.add("node")
    with _lock:
        if is_busy():
            raise ToolsError("install_busy", 409)
        job = _Job(root, [tool for tool in INSTALLABLE if tool in tools or tool in wanted])
        for item in job.items:
            if item["tool"] not in wanted:
                item.update(stage="done", state="done")
        if not wanted:
            job.state = "done"
        try:
            for tool in skipped:
                if tool not in tools:
                    _update_record(root, tool, skipped=True)
            for item in job.items:
                _update_record(root, item["tool"], skipped=False)
            _write_json(root / "install.json", job.view())
        except OSError:
            raise ToolsError("write_failed", 500) from None
        _current = job
        if wanted:
            job.thread = threading.Thread(target=_work, args=(job,), name="tools-install", daemon=True)
            job.thread.start()
        return job.view()


def _save(job: _Job) -> None:
    try:
        _write_json(job.root / "install.json", job.view())
    except OSError:
        pass                            # the job in memory stays the truth while the server runs


def _set(job: _Job, item: dict, **fields) -> None:
    with _lock:
        item.update(fields)
        _save(job)


def _log(item: dict, line: str) -> None:
    line = _URL_LOGIN.sub(r"\1", _SECRET_TEXT.sub(r"\1[hidden]", line)).rstrip()
    if line:
        with _lock:
            item["log_tail"].append(line[:500])


def _work(job: _Job) -> None:
    try:
        for folder in (".staging", ".old"):
            shutil.rmtree(job.root / folder, ignore_errors=True)
        node_failed = False
        for item in job.items:
            if item["state"] == "done":
                continue
            with _lock:
                job.final_step = False
            if job.cancel.is_set():
                _set(job, item, state="cancelled")
                continue
            tool = item["tool"]
            _set(job, item, state="running")
            try:
                if node_failed and tool in NPM_PACKAGES:
                    raise ToolsError("node_failed")
                _install(job, item)
                _set(job, item, state="done", stage="done")
            except _Cancelled:
                _set(job, item, state="cancelled")
            except _ServerExit:
                return
            except Exception as exc:  # noqa: BLE001 -- one failed tool must not stop the others
                if isinstance(exc, ToolsError):
                    code = exc.code
                else:
                    code = "write_failed" if isinstance(exc, OSError) else "install_failed"
                    _log(item, f"{type(exc).__name__}: {exc}")
                with _lock:
                    cancelled = job.cancel.is_set()     # e.g. a download that timed out after the cancel
                    _set(job, item, **({"state": "cancelled"} if cancelled else {"state": "failed", "error": code}))
                if cancelled:
                    continue
                node_failed = node_failed or tool == "node"
                try:
                    _update_record(job.root, tool, error=code)
                except OSError:
                    pass
            finally:
                shutil.rmtree(job.root / ".staging" / tool, ignore_errors=True)
    finally:
        if not _exiting.is_set():       # else the next start reports the job as interrupted
            with _lock:
                job.state = "cancelled" if job.cancel.is_set() else _outcome(job.items)
                _save(job)


def _install(job: _Job, item: dict) -> None:
    tool = item["tool"]
    build = _build(tool) if tool not in NPM_PACKAGES else None
    if tool in NPM_PACKAGES or build:
        version, folder, used = _prepare_archive(job, item, build) if build else _prepare_npm(job, item)
        job.enter_final_step()
        _exchange(job.root, tool, folder, version=version, path=str(_exe(job.root / tool, tool)), managed=True,
                  error=None, skipped=False)
        _discard(used)
    elif tool == "git":
        version = _install_git_package(job, item)
        _versions.clear()
        _update_record(job.root, tool, version=version, path=_system_exe(job.root, tool), managed=False,
                       error=None, skipped=False)
    else:
        raise ToolsError("unsupported_platform")
    apply_process_path(job.root.parent)


def _prepare_archive(job: _Job, item: dict, build: dict) -> tuple[str, Path, Path]:
    """``(version, tested folder, download that is no longer needed once the folder is in place)``."""
    tool = item["tool"]
    archive = _fetch(job, item, build)
    _set(job, item, stage="extract")
    staged = job.root / ".staging" / tool
    _extract(archive, staged, job.check_cancel)
    folder = staged / build["root"] if build.get("root") else staged
    return _test(job, item, folder, os.environ.get("PATH", "")), folder, archive


def _prepare_npm(job: _Job, item: dict) -> tuple[str, Path, Path]:
    tool, package = item["tool"], NPM_PACKAGES[item["tool"]]
    runtime = _node_runtime(job.root, NODE_MINIMUM[tool])
    if runtime is None:
        raise ToolsError("node_failed")
    node, npm = runtime
    _set(job, item, stage="install")
    staged, cache = job.root / ".staging" / tool, job.root / ".downloads" / "npm"
    staged.mkdir(parents=True)
    # Newer npm versions run the install script of a package only when the project allows it.
    _write_json(staged / "package.json", {"private": True, "allowScripts": {package: True}})
    path = os.pathsep.join([str(Path(node).parent), os.environ.get("PATH", "")])
    code, _ = _run(job, item, [*npm, "install", "--no-audit", "--no-fund", "--no-update-notifier", "--loglevel=http",
                               "--cache", str(cache), "--prefix", str(staged), package + "@latest"],
                   cwd=staged, env=_child_env(path), timeout=NPM_TIMEOUT)
    if code != 0:
        raise ToolsError("npm_failed")
    return _test(job, item, staged, path), staged, cache


def _install_git_package(job: _Job, item: dict) -> str:
    commands = _package_commands()
    if commands is None:
        raise ToolsError("manual_required")
    job.enter_final_step()
    _set(job, item, stage="install")
    env = {**_child_env(), "DEBIAN_FRONTEND": "noninteractive"}
    for command in commands:            # a failed index update still leaves the install to decide
        code, _ = _run(job, item, command, cwd=job.root, env=env, timeout=None)
    if code != 0:
        raise ToolsError("package_manager_failed")
    _set(job, item, stage="test")
    system = _system_tool(job.root, "git")
    if system is None:
        raise ToolsError("test_failed")
    return system[0]


def _test(job: _Job, item: dict, folder: Path, path: str) -> str:
    """Run ``<tool> --version`` from the new folder; only a tool that answers is installed."""
    _set(job, item, stage="test")
    code, output = _run(job, item, [str(_exe(folder, item["tool"])), "--version"], cwd=folder,
                        env=_child_env(path), timeout=CHECK_TIMEOUT)
    version = _parse_version(output) if code == 0 else None
    if version is None:
        raise ToolsError("test_failed")
    return version


# ── replacing and removing a tool folder ─────────────────────────────────────

def _rename(source: Path, target: Path) -> None:
    """Windows refuses while a file inside is in use, briefly also after a check has just ended."""
    tries = 10 if os.name == "nt" else 1
    for left in reversed(range(tries)):
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            if left:
                time.sleep(0.3)
            elif os.name == "nt" or isinstance(exc, PermissionError):
                raise ToolsError("in_use", 409) from exc
            else:
                raise


def _discard(path: Path) -> None:
    """Delete what is no longer needed. A rest that stays does no harm: the next job cleans up."""
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _place(entry: dict) -> dict:
    """The fields of a record that belong to the installed folder."""
    return {"version": entry.get("version"), "path": entry.get("path"), "managed": entry.get("managed") is True}


def _exchange(root: Path, tool: str, folder: "Path | None", **fields) -> None:
    """Give ``folder`` the final name of the tool (None only takes the tool away) and record ``fields``.

    Both happen or neither: ``.old/<tool>.json`` says how to go back, and deleting it is the moment
    the exchange counts. After an error, or a server exit before that, the earlier state returns."""
    final, journal = root / tool, root / ".old" / f"{tool}.json"
    old = journal.with_name(f"{tool}-{uuid.uuid4().hex}")
    before = _record(_read_json(root / "installed.json"), tool)
    try:
        _write_json(journal, {"folder": old.name if final.exists() else None, **_place(before)})
        if final.exists():
            _rename(final, old)
        if folder is not None:
            _rename(folder, final)
        _update_record(root, tool, **fields)
        journal.unlink()
    except BaseException:
        try:
            _undo_exchanges(root)
        except (OSError, ToolsError):
            pass                        # the journal stays: tried again on the next read
        raise
    _versions.clear()
    _discard(old)


def _undo_exchanges(root: Path) -> None:
    """Put back the folder and the record of every exchange that did not finish. Can be repeated."""
    for tool in INSTALLABLE:
        final, journal = root / tool, root / ".old" / f"{tool}.json"
        if not journal.exists():
            continue
        try:
            before = json.loads(journal.read_text(encoding="utf-8"))
        except ValueError:
            before = None
        if not isinstance(before, dict) or "folder" not in before:
            # A damaged journal: keep the folder that is there, else take the replaced one.
            left = sorted(journal.parent.glob(tool + "-*"))
            if left and not final.exists():
                _rename(left[0], final)
            journal.unlink()
            continue
        unwanted = journal.with_name(f"{tool}-{uuid.uuid4().hex}")
        old = journal.with_name(before["folder"]) if before["folder"] else None
        if final.exists() and (old is None or old.exists()):
            _rename(final, unwanted)
        if old is not None and old.exists():
            _rename(old, final)
        if _place(before) != _place(_record(_read_json(root / "installed.json"), tool)):
            _update_record(root, tool, **_place(before))
        _versions.clear()
        journal.unlink()
        _discard(unwanted)


def _managed_ai_tools(root: Path) -> list[str]:
    return [tool for tool in NPM_PACKAGES if _managed_exe(root, tool)]


def remove_tool(data_dir, tool: str) -> None:
    """Delete a tool FlowGate installed. A tool of the computer is never touched."""
    root = _root(data_dir)
    if tool not in TOOLS:
        raise ToolsError("unknown_tool", 422)
    with _lock:
        if is_busy():
            raise ToolsError("install_busy", 409)
        try:
            _undo_exchanges(root)
            if _managed_exe(root, tool) is None:
                raise ToolsError("not_managed", 409)
            if tool == "node" and _managed_ai_tools(root):
                raise ToolsError("needed_by_ai_tools", 409)
            _exchange(root, tool, None, version=None, path=None, managed=False, error=None, skipped=False)
        except OSError:
            raise ToolsError("write_failed", 500) from None
    apply_process_path(data_dir)


# ── processes ────────────────────────────────────────────────────────────────

def _run(job: _Job, item: dict, argv: list[str], *, cwd: Path, env: dict[str, str],
         timeout: "float | None") -> "tuple[int | None, str]":
    """Run a command with its output in the item's log. Without a timeout it is never interrupted."""
    global _running
    if timeout is not None:
        job.check_cancel()
    _log(item, "$ " + " ".join([Path(argv[0]).name, *argv[1:]]))
    group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
             if os.name == "nt" else {"start_new_session": True})
    try:
        process = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", **group)
    except OSError as exc:
        _log(item, f"{type(exc).__name__}: {exc}")
        return None, ""
    output: deque = deque(maxlen=200)

    def read() -> None:
        try:
            for line in process.stdout:
                output.append(line)
                _log(item, line)
        except (OSError, ValueError):
            pass

    reader = threading.Thread(target=read, name="tools-install-log", daemon=True)
    reader.start()
    if timeout is not None:
        _running = process
    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        while True:
            try:
                code = process.wait(0.2)
                break
            except subprocess.TimeoutExpired:
                pass
            if deadline is None:
                continue
            if job.cancel.is_set() or time.monotonic() >= deadline:
                _kill_tree(process)
                job.check_cancel()
                _log(item, f"stopped after {timeout:g} seconds")
                raise ToolsError("timed_out")
    finally:
        _running = None
        reader.join(5)
        if not reader.is_alive():
            process.stdout.close()
    if _exiting.is_set():
        raise _ServerExit()
    if timeout is not None:
        job.check_cancel()              # a child ended by the cancel is not a failure
    return code, "".join(output)


def _kill_tree(process: subprocess.Popen) -> None:
    """End the process and everything it started (npm runs the package scripts as children)."""
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        _quick_run([str(taskkill), "/F", "/T", "/PID", str(process.pid)], _child_env())
    else:
        for sign in (signal.SIGTERM, signal.SIGKILL):       # the group outlives its first process
            try:
                os.killpg(process.pid, sign)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                process.wait(3)
            except subprocess.TimeoutExpired:
                pass
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        process.kill()


@atexit.register
def _end_with_server() -> None:
    _exiting.set()
    process = _running
    if process is not None and process.poll() is None:
        _kill_tree(process)


# ── downloads ────────────────────────────────────────────────────────────────

def _fetch(job: _Job, item: dict, build: dict) -> Path:
    """The verified archive. An interrupted download stays as ``.part`` and is continued; a file
    with the wrong SHA-256 is deleted."""
    size, folder = build["size_bytes"], job.root / ".downloads"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / build["filename"]
    partial = target.with_name(target.name + ".part")
    _set(job, item, stage="download", received=0, total=size)
    if target.exists():
        os.replace(target, partial)     # verified below like a fresh download
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > size:
        partial.unlink()
        offset = 0
    if offset < size:
        offset = _download(job, item, build["url"], partial, offset, size)
        if offset < size:
            _log(item, f"connection closed after {offset} of {size} bytes")
            raise ToolsError("download_failed")
    _set(job, item, stage="verify", received=size)
    digest = hashlib.sha256()
    with partial.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            job.check_cancel()
            digest.update(chunk)
    if digest.hexdigest() != build["sha256"]:
        partial.unlink()
        raise ToolsError("checksum_mismatch")
    os.replace(partial, target)
    return target


def _download(job: _Job, item: dict, url: str, partial: Path, offset: int, size: int) -> int:
    """Append to ``partial`` from ``offset``; returns the number of bytes now there."""
    headers = {"User-Agent": "FlowGate-Tools/1", "Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    job.check_cancel()
    _log(item, f"GET {url}" + (f" from byte {offset}" if offset else ""))

    def failed(exc: Exception) -> ToolsError:
        _log(item, f"{type(exc).__name__}: {exc}")
        return ToolsError("download_failed")

    try:
        response = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=NETWORK_TIMEOUT)
    except (OSError, http.client.HTTPException) as exc:
        if isinstance(exc, urllib.error.HTTPError) and exc.code == 416:
            partial.unlink(missing_ok=True)
        raise failed(exc) from None
    with response:
        if response.status == 206:
            content_range = response.headers.get("Content-Range", "")
            if not (content_range.startswith(f"bytes {offset}-") and content_range.endswith(f"/{size}")):
                partial.unlink(missing_ok=True)
                raise failed(ValueError("unexpected Content-Range " + content_range))
        elif response.status == 200:
            offset = 0                  # the server ignored the range: start over, never append
        else:
            raise failed(ValueError(f"unexpected status {response.status}"))
        with partial.open("ab" if offset else "wb") as out:
            while True:
                job.check_cancel()
                try:
                    chunk = response.read1(CHUNK)
                except (OSError, http.client.HTTPException) as exc:
                    raise failed(exc) from None
                if not chunk:
                    return offset
                offset += len(chunk)
                if offset > size:
                    out.close()
                    partial.unlink()
                    raise failed(ValueError("more bytes than the catalog lists"))
                out.write(chunk)
                out.flush()
                with _lock:
                    item["received"] = offset


# ── archives ─────────────────────────────────────────────────────────────────

def _bad_archive() -> ToolsError:
    return ToolsError("archive_invalid")


def _member_name(raw: str) -> PurePosixPath:
    name = PurePosixPath(raw.replace("\\", "/"))
    if name.is_absolute() or ".." in name.parts or ":" in raw or "\0" in raw:
        raise _bad_archive()
    return name


def _link_inside(base: PurePosixPath, link: str) -> None:
    """Refuse a link text that is absolute or climbs out of the archive."""
    if not link or link.startswith("/") or "\\" in link or ":" in link or "\0" in link:
        raise _bad_archive()
    depth = len(base.parts)
    for part in PurePosixPath(link).parts:
        depth += -1 if part == ".." else 0 if part == "." else 1
        if depth < 0:
            raise _bad_archive()


def _tar_members(source: tarfile.TarFile):
    """``(name, kind, executable, size, link text, opener)`` per member."""
    for info in source:
        kind = "dir" if info.isdir() else "file" if info.isfile() else "link" if info.issym() else None
        yield (info.name, kind, bool(info.mode & 0o111), info.size if kind == "file" else 0, info.linkname,
               lambda info=info: source.extractfile(info))


def _zip_members(source: zipfile.ZipFile):
    for info in source.infolist():
        mode = info.external_attr >> 16
        link = ""
        if stat.S_ISLNK(mode):
            if info.file_size > 4096:
                raise _bad_archive()
            link = source.read(info).decode("utf-8", "replace")
        kind = "link" if link else "dir" if info.is_dir() else "file"
        yield (info.filename, kind, bool(mode & 0o111), info.file_size, link, lambda info=info: source.open(info))


def _extract(archive: Path, destination: Path, check_cancel) -> None:
    """Unpack files, folders and symbolic links that stay inside the archive (Node's ``bin/npm`` is
    one). Anything else is refused: absolute paths, ``..``, devices, hard links, oversized content."""
    destination.mkdir(parents=True)
    links = []
    total = 0
    try:
        with (zipfile.ZipFile(archive) if archive.name.endswith(".zip") else tarfile.open(archive, "r:*")) as source:
            members = _zip_members(source) if isinstance(source, zipfile.ZipFile) else _tar_members(source)
            for count, (raw, kind, executable, size, link, opener) in enumerate(members, start=1):
                check_cancel()
                name = _member_name(raw)
                total += size
                if kind is None or total > ARCHIVE_LIMIT or count > ARCHIVE_ENTRIES:
                    raise _bad_archive()
                path = destination.joinpath(*name.parts)
                if kind == "link":
                    _link_inside(name.parent, link)
                    links.append((path, link))
                elif kind == "dir":
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with opener() as data, path.open("wb") as out:
                        for chunk in iter(lambda: data.read(CHUNK), b""):
                            check_cancel()
                            out.write(chunk)
                    if executable and os.name != "nt":
                        path.chmod(0o755)
        # Links come last, so no file is ever written through one.
        link_paths = {path for path, _ in links}
        if any(parent in link_paths for path in link_paths for parent in path.parents):
            raise _bad_archive()        # a link below a link would be created outside its folder
        for path, link in links:
            path.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(link, path)
        base = os.path.realpath(destination)
        for path, _ in links:           # a chain of links can still lead outside
            real = os.path.realpath(path)
            if not os.path.exists(real) or os.path.commonpath([base, real]) != base:
                raise _bad_archive()
    except (tarfile.TarError, zipfile.BadZipFile, EOFError, FileExistsError, NotADirectoryError, IsADirectoryError,
            NotImplementedError, RuntimeError, ValueError) as exc:
        raise _bad_archive() from exc
