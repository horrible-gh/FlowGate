"""Stand-ins for the tool installer: a local download server, a Node archive with a fake npm, a Gemini release, a
Python with a fake pip and Playwright, and a computer with chosen tools.

Nothing here reaches the internet or changes the host. The ``installer`` fixture gives a ``ToolsWorld``:

* PATH holds only ``world.bin``; ``system(...)`` puts a tool of the computer there;
* the catalog names archives of ``world.server`` (``Range``, a hold in the middle of a file, wrong bytes, a cut);
* the fake Node, npm, Python and package managers are shell scripts that run ``FAKE_PROGRAM``; ``npm_mode`` and
  ``python_mode`` choose what npm, pip and Playwright do. ``python -c`` is the real Python.

Replaced attributes of ``tools_install``: ``CATALOG_FILE``, ``PYTHON``, ``_is_root``, ``_rename`` and
``_write_json`` (only by ``lock_folders`` and ``at_step``, which still call the real ones), ``ARCHIVE_LIMIT`` (only by
``limit_archives``), ``NETWORK_TIMEOUT`` (only by ``network_timeout``) and the state of the last job. Of
``tools_extra``: ``OS_RELEASE_FILE``, ``MUSL_FOLDER``, ``OFFICE_FOLDERS``, the two addresses of Gemini, and
``platform`` (only by ``computer``).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shlex
import shutil
import stat
import sys
import tarfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

NEW_NODE = "20.1.0"
PACKAGE_MANAGERS = ("apt-get", "dnf", "apk")

# argv: <folder of the world> <"node" | "npm" | "python" | a package manager> <arguments of the command>
FAKE_PROGRAM = r'''
import json, os, shlex, shutil, subprocess, sys, threading
from pathlib import Path

world, command, args = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
if command == "node":
    if args == ["--version"]:
        print("v" + os.environ.get("FAKE_NODE_VERSION", "0.0.0"))
        sys.exit(0)
    assert args.pop(0).endswith("npm-cli.js") and Path(sys.argv[3]).is_file()
settings = json.loads((world / "npm.json").read_text())
with (world / "calls.jsonl").open("a") as calls:
    calls.write(json.dumps({"command": command, "args": args, "node": shutil.which("node"), "env": sorted(os.environ),
                            "browsers": os.environ.get("PLAYWRIGHT_BROWSERS_PATH")}) + "\n")
if command in ("apt-get", "dnf", "apk"):
    if args[0] in ("install", "add") and settings["apt"] == "ok":
        name = {"git": "git", "libreoffice": "soffice"}[args[-1]]
        shutil.copy(world / ("packaged-" + name), world / "bin" / name)
    print(command + " " + args[0])
    sys.exit(0 if settings["apt"] == "ok" else 100)
if command == "python":
    if args[:2] == ["-m", "pip"]:
        package = args[-1]
        mode = settings["modes"].get(package, "ok")
        if mode == "fail":
            print("ERROR: No matching distribution found for " + package)
            sys.exit(1)
        folder = Path(args[args.index("--target") + 1]) / package
        folder.mkdir()
        broken = "raise ImportError('broken')\n" if mode == "broken" else ""
        (folder / "__init__.py").write_text('"""A stand-in."""\n' + broken + "OWNER = 'flowgate'\n")
        sys.exit(0)
    if args[:2] == ["-m", "playwright"]:
        mode = settings["modes"].get("chromium", "ok")
        if args[2] == "install-deps":
            if mode != "never starts":
                (world / "libraries").touch()
            sys.exit(0)
        if mode == "fail":
            sys.exit(1)
        browsers = Path(os.environ["PYTHONPATH"]) / "playwright" / "driver" / "package" / ".local-browsers"
        exe = browsers / "chromium-1" / "chrome-linux64" / "chrome"
        exe.parent.mkdir(parents=True)
        libraries = shlex.quote(str(world / "libraries"))
        exe.write_text("#!/bin/sh\n[ -e " + libraries + " ] || { echo 'libnss3.so: cannot open shared object file'; "
                       "exit 127; }\necho 'Google Chrome for Testing 161.0.1.2'\n")
        exe.chmod(0o755)
        sys.exit(0)
    os.execv(sys.executable, [sys.executable, *args])

package = args[-1].rsplit("@", 1)[0]
name = {"@anthropic-ai/claude-code": "claude", "@openai/codex": "codex"}[package]
mode = settings["modes"].get(name, "ok")
print("npm http fetch GET 200 https://user:pw@registry.test/" + name + "?token=very-secret")
if mode == "fail":
    print("npm error network", flush=True)
    sys.exit(1)
if mode == "hang":
    child = ("import fcntl, sys, threading\n"
             "lock = open(sys.argv[1], 'w')\n"
             "fcntl.flock(lock, fcntl.LOCK_EX)\n"
             "open(sys.argv[1] + '.held', 'w').close()\n"
             "threading.Event().wait(50)\n")
    subprocess.run([sys.executable, "-c", child, str(world / "child.lock")])
    sys.exit(1)
prefix = Path(args[args.index("--prefix") + 1])
target = prefix / "node_modules" / package / "bin" / (name + ".js")
target.parent.mkdir(parents=True)
target.write_text("#!/bin/sh\n" + ("exit 3\n" if mode == "broken" else "echo '" + settings["versions"][name] + "'\n"))
target.chmod(0o755)
(prefix / "node_modules" / ".bin").mkdir()
(prefix / "node_modules" / ".bin" / name).symlink_to("../" + package + "/bin/" + name + ".js")
'''


def tar_bytes(entries: list) -> bytes:
    """A tar.gz of ``(name, bytes)`` files and ``(name, None, tarfile type, link text)`` members."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data, *special in entries:
            info = tarfile.TarInfo(name)
            if special:
                info.type, info.linkname = special[0], special[1]
                archive.addfile(info)
            else:
                info.size, info.mode = len(data), 0o755
                archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def zip_bytes(entries: list) -> bytes:
    """A ZIP of ``(name, bytes)`` files and ``(name, link text, "link")`` symbolic links."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data, *special in entries:
            info = zipfile.ZipInfo(name)
            info.external_attr = ((stat.S_IFLNK if special else stat.S_IFREG) | 0o755) << 16
            archive.writestr(info, data)
    return buffer.getvalue()


class DownloadServer:
    """Serves ``files`` on a local port and records ``(path, Range header)`` of every request."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.requests: list = []
        self.ignore_range = False
        self.hold_answer = False                # not even the status line before the gate opens
        self.hold_at = self.cut_at = None       # byte position in the answer; a held answer goes on up to the cut
        self.gate = threading.Event()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                server.answer(self)

            def log_message(self, *args):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.thread = threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def url(self, name: str) -> str:
        return f"http://127.0.0.1:{self.http.server_address[1]}/{name}"

    def answer(self, request) -> None:
        wanted = request.headers.get("Range")
        self.requests.append((request.path, wanted))
        if self.hold_answer:
            self.gate.wait(20)
        data = self.files.get(request.path.lstrip("/"))
        small = request.path.endswith(".json")  # the release list is never held or cut
        if data is None:
            request.send_error(404)
            return
        start = int(re.findall(r"\d+", wanted)[0]) if wanted and not self.ignore_range else 0
        request.send_response(206 if start else 200)
        if start:
            request.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        request.send_header("Content-Length", str(len(data) - start))
        request.end_headers()
        body = data[start:]
        stop = self.hold_at if self.hold_at is not None else self.cut_at
        try:
            if stop is None or small:
                request.wfile.write(body)
                return
            request.wfile.write(body[:stop])
            request.wfile.flush()
            if self.hold_at is not None:
                self.gate.wait(20)
                request.wfile.write(body[stop:self.cut_at])
        except OSError:
            pass                                # the installer closed the connection

    def close(self) -> None:
        self.gate.set()
        self.http.shutdown()
        self.http.server_close()


class ToolsWorld:
    def __init__(self, engine, folder: Path, monkeypatch):
        self.engine, self.folder, self._monkeypatch = engine, folder, monkeypatch
        self.data_dir, self.bin = folder / "data", folder / "bin"
        self.data_dir.mkdir(parents=True)
        self.bin.mkdir()
        self.server = DownloadServer()
        self.catalog: dict = {}
        self._steps: dict = {}
        self._watching = self._folders_locked = self._exchanging = False
        self._settings = {"apt": "ok", "modes": {}, "versions": {"claude": "2.0.1 (Claude Code)", "codex": "codex-cli 0.9.0"}}
        self._program = folder / "program.py"
        self._program.write_text(FAKE_PROGRAM, encoding="utf-8")
        self._script(folder / "packaged-git", "echo git version 2.40.1")
        self._script(folder / "packaged-soffice", "echo 'LibreOffice 24.2.7.2 420(Build:2)'")
        self.python = self._script(folder / "python", self._call("python"))
        self.browser_libraries(True)
        self._save_settings()
        self.offer_node(NEW_NODE)
        self.offer_gemini("1.6.3")

    @property
    def tools_dir(self) -> Path:
        return self.data_dir / "tools"

    # -- the computer ------------------------------------------------------------------------
    @staticmethod
    def _script(path: Path, line: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{line}\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def _call(self, command: str) -> str:
        words = [sys.executable, str(self._program), str(self.folder), command]
        return "exec " + " ".join(shlex.quote(word) for word in words) + ' "$@"'

    def system(self, command: str, answer: str) -> Path:
        """The computer has ``command``, and ``--version`` prints ``answer``."""
        return self._script(self.bin / command, f"echo '{answer}'")

    def system_npm(self) -> None:
        self._script(self.bin / "npm", self._call("npm"))

    def linux(self, distribution: str, *, administrator: bool = True) -> None:
        """``/etc/os-release`` text and whether packages can be installed without a password."""
        (self.folder / "os-release").write_text(distribution, encoding="utf-8")
        self._monkeypatch.setattr(self.engine, "_is_root", lambda: administrator)
        for name in PACKAGE_MANAGERS:
            self._script(self.bin / name, self._call(name))

    def allow_sudo(self) -> None:
        """The user of the server may use ``sudo`` without a password. Every call is noted in ``sudo.log``."""
        log = shlex.quote(str(self.folder / "sudo.log"))
        self._script(self.bin / "sudo", f'[ "$1" = "-n" ] || exit 1\nshift\necho "$*" >> {log}\n'
                                        'PATH="$PATH:/usr/bin:/bin"\nexport PATH\nexec "$@"')

    def sudo_calls(self) -> list[str]:
        path = self.folder / "sudo.log"
        return path.read_text().splitlines() if path.exists() else []

    def musl(self) -> None:
        """The C library of Alpine Linux."""
        (self.folder / "lib").mkdir(exist_ok=True)
        (self.folder / "lib" / "libc.musl-x86_64.so.1").touch()

    def computer(self, system: str, machine: str) -> None:
        """What Python's ``platform`` says about the computer. Commands stay shell scripts."""
        self._monkeypatch.setattr(self.engine.tools_extra, "platform",
                                  SimpleNamespace(system=lambda: system, machine=lambda: machine))

    def office_folder(self) -> Path:
        """LibreOffice lies in the folder of its own installer, not in PATH."""
        return self._script(self.folder / "office" / "soffice", "echo 'LibreOffice 25.8.1.1 54'")

    def browser_libraries(self, there: bool) -> None:
        """The system packages Chromium needs are installed or not."""
        path = self.folder / "libraries"
        path.touch() if there else path.unlink(missing_ok=True)

    def lock_folders(self, locked: bool = True) -> None:
        """Finished tool folders are in use, as on Windows: they cannot be renamed."""
        self._watch()
        self._folders_locked = locked

    def at_step(self, step: str, action) -> None:
        """Call ``action`` once, in the thread of the installer, when the next job reaches ``step``.

        ``test``: the new tool is about to be tried; ``announced``: the way back is written down;
        ``moved away``: the old folder has left; ``in place``: the new folder has its name;
        ``recording`` / ``recorded``: just before / after ``installed.json`` is written for it;
        ``finished``: every tool is done and the job is about to end."""
        self._watch()
        self._steps[step] = action
        self._exchanging = False

    def _reached(self, step: str) -> None:
        action = self._steps.pop(step, None)
        if action is not None:
            action()

    def _watch(self) -> None:
        if self._watching:
            return
        self._watching = True
        rename, write_json = self.engine._rename, self.engine._write_json

        def watched_rename(source, target):
            leaves = Path(source).parent == self.tools_dir
            if leaves and self._folders_locked:
                raise self.engine.ToolsError("in_use", 409)
            rename(source, target)
            self._exchanging = True
            self._reached("moved away" if leaves else "in place")

        def watched_write(path, data):
            record = path.name == "installed.json" and self._exchanging
            if record:
                self._reached("recording")
            write_json(path, data)
            if record:
                self._reached("recorded")
            elif path.parent.name == ".old":
                self._reached("announced")
            elif path.name == "install.json" and data["state"] == "running":
                if any((item["stage"], item["state"]) == ("test", "running") for item in data["items"]):
                    self._reached("test")
                if all(item["state"] == "done" for item in data["items"]):
                    self._reached("finished")

        self._monkeypatch.setattr(self.engine, "_rename", watched_rename)
        self._monkeypatch.setattr(self.engine, "_write_json", watched_write)

    def copy_disk(self) -> None:
        """Keep what a server that ended at this moment would leave in the tools folder."""
        shutil.copytree(self.tools_dir, self.folder / "copy", symlinks=True)

    def restart_from_copy(self) -> None:
        """A new server process finds the tools folder as ``copy_disk`` kept it."""
        shutil.rmtree(self.tools_dir)
        (self.folder / "copy").rename(self.tools_dir)
        self._monkeypatch.setattr(self.engine, "_current", None)
        self._monkeypatch.setattr(self.engine, "_versions", {})

    def network_timeout(self, seconds: float) -> None:
        self._monkeypatch.setattr(self.engine, "NETWORK_TIMEOUT", seconds)

    def python_path(self) -> "str | None":
        """The folder the server keeps for the ``PYTHONPATH`` of AI runs."""
        return os.environ.get(self.engine.tools_extra.PYTHON_PATH_VARIABLE)

    def limit_archives(self, size: int) -> None:
        self._monkeypatch.setattr(self.engine, "ARCHIVE_LIMIT", size)

    # -- what can be downloaded -----------------------------------------------------------------
    def offer(self, tool: str, version: str, filename: str, data: bytes, root: str = "") -> bytes:
        """The catalog pins ``data`` as the archive of ``tool`` for this computer."""
        self.server.files[filename] = data
        self.catalog[tool] = {"version": version, "builds": {self.engine.tools_extra.platform_key(): {
            "filename": filename, "url": self.server.url(filename), "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), "root": root}}}
        (self.folder / "catalog.json").write_text(json.dumps(self.catalog), encoding="utf-8")
        return data

    def node_archive(self, version: str) -> bytes:
        root = f"node-v{version}"
        node = f"#!/bin/sh\nexport FAKE_NODE_VERSION={version}\n{self._call('node')}\n"
        return tar_bytes([(f"{root}/bin/node", node.encode()),
                          (f"{root}/bin/npm", None, tarfile.SYMTYPE, "../lib/node_modules/npm/bin/npm-cli.js"),
                          (f"{root}/lib/node_modules/npm/bin/npm-cli.js", b"// npm\n")])

    def offer_node(self, version: str) -> bytes:
        return self.offer("node", version, f"node-v{version}.tar.gz", self.node_archive(version), f"node-v{version}")

    def offer_git(self, answer: str = "git version 2.56.1.windows.2") -> bytes:
        script = f"#!/bin/sh\necho '{answer}'\n".encode()
        return self.offer("git", "2.56.1.2", "MinGit.zip", zip_bytes([("cmd/git", script), ("etc/gitconfig", b"")]))

    def offer_gemini(self, version: str, data: "bytes | None" = None, **release) -> bytes:
        """Google's release list names ``data`` for this computer; ``release`` replaces fields of the entry."""
        target = self.engine.tools_extra.release_platform()
        windows = target.startswith("windows_")
        calls = shlex.quote(str(self.folder / "agy.log"))
        program = f"#!/bin/sh\necho \"$*\" >> {calls}\necho {version}\n".encode()
        if data is None:
            data = program if windows else tar_bytes([("antigravity", program)])
        name = f"public/{version}/cli_{target}" + (".exe" if windows else ".tar.gz")
        self.server.files[name] = data
        entry = {"version": version, "url": self.server.url(name), "sha512": hashlib.sha512(data).hexdigest(), **release}
        self.server.files[f"manifests/{target}.json"] = json.dumps(entry).encode()
        return data

    def gemini_calls(self) -> list[str]:
        return (self.folder / "agy.log").read_text().splitlines()

    # -- npm, pip and the package manager ----------------------------------------------------------
    def _save_settings(self) -> None:
        (self.folder / "npm.json").write_text(json.dumps(self._settings), encoding="utf-8")

    def npm_mode(self, tool: str, mode: str) -> None:
        """``ok``, ``fail`` (npm ends with an error), ``broken`` (the tool does not start) or ``hang``."""
        self._settings["modes"][tool] = mode
        self._save_settings()

    def python_mode(self, part: str, mode: str) -> None:
        """``openpyxl`` and ``playwright``: ``ok``, ``fail`` (pip ends with an error) or ``broken`` (it cannot be
        imported). ``chromium``: ``ok``, ``fail`` (no download) or ``never starts`` (packages do not help)."""
        self.npm_mode(part, mode)

    def npm_version(self, tool: str, answer: str) -> None:
        self._settings["versions"][tool] = answer
        self._save_settings()

    def break_package_manager(self) -> None:
        self._settings["apt"] = "fail"
        self._save_settings()

    def calls(self) -> list[dict]:
        path = self.folder / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def npm_child_started(self) -> bool:
        return (self.folder / "child.lock.held").exists()

    def npm_child_running(self) -> bool:
        """The process npm started holds a file lock as long as it lives."""
        import fcntl

        with open(self.folder / "child.lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
        return False

    # -- driving the installer ----------------------------------------------------------------------
    def finish(self, job: dict) -> dict:
        from testkit import wait

        wait.until(lambda: not self.engine.is_busy(), timeout=30, message="the install did not finish")
        return self.engine.get_install(self.data_dir, job["id"])

    def install(self, *tools: str, **options) -> dict:
        """Install and return ``{tool: item}`` of the finished job."""
        job = self.finish(self.engine.start_install(self.data_dir, tools, **options))
        return {item["tool"]: item for item in job["items"]}

    def view(self, tool: str, recheck: bool = False) -> dict:
        return next(row for row in self.engine.snapshot(self.data_dir, recheck)["tools"] if row["tool"] == tool)

    def installed_json(self) -> dict:
        return json.loads((self.tools_dir / "installed.json").read_text(encoding="utf-8"))

    def close(self) -> None:
        self.server.gate.set()
        job = self.engine._current
        if job is not None and job.thread is not None:
            job.cancel.set()
            job.thread.join(20)
        self.server.close()


@pytest.fixture
def installer(tmp_path, monkeypatch):
    """A ``ToolsWorld`` on a computer without any of the tools."""
    import tools_install

    monkeypatch.setattr(tools_install, "CATALOG_FILE", tmp_path / "world" / "catalog.json")
    extra = tools_install.tools_extra
    monkeypatch.setattr(extra, "OS_RELEASE_FILE", tmp_path / "world" / "os-release")
    monkeypatch.setattr(extra, "MUSL_FOLDER", tmp_path / "world" / "lib")
    monkeypatch.setattr(extra, "OFFICE_FOLDERS", (tmp_path / "world" / "office",))
    monkeypatch.setattr(tools_install, "_is_root", lambda: False)
    monkeypatch.setattr(tools_install, "_current", None)
    monkeypatch.setattr(tools_install, "_versions", {})
    monkeypatch.setattr(tools_install, "_sudo", None)
    monkeypatch.setattr(tools_install, "_added_folders", frozenset())
    monkeypatch.setenv("PATH", str(tmp_path / "world" / "bin"))
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv(extra.PYTHON_PATH_VARIABLE, "")      # noted, so that the end of the test takes it out again
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    world = ToolsWorld(tools_install, tmp_path / "world", monkeypatch)
    monkeypatch.setattr(tools_install, "PYTHON", str(world.python))
    monkeypatch.setattr(extra, "GEMINI_RELEASES", world.server.url("manifests/"))
    monkeypatch.setattr(extra, "GEMINI_DOWNLOADS", world.server.url("public/"))
    try:
        yield world
    finally:
        world.close()
