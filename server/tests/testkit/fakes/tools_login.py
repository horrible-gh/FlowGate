"""A Claude, a Codex and an ``agy`` (Gemini) that only know how to sign in, for the login relay.

No account and no network: the fake commands print what the real ones print and write made-up tokens. Claude and
Codex delete the login that is there when they start, ``agy`` replaces it at the end. ``logins`` drives
``tools_login`` directly; ``server_logins`` puts the same commands on the computer of ``tools_server``. Everything
lives in the folder of the test, ``HOME`` included.

Replaced attributes: the time limits (``limits``), ``os.replace`` (``refuse_replacing``) and ``os.kill``
(``refuse_ending``) of ``tools_login``, and its list of logins.
"""
from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import sys
from pathlib import Path

import pytest

LINK = {"claude": "https://claude.ai/oauth/authorize?code=true&client_id=fake&state=link-secret",
        "codex": "https://auth.openai.com/codex/device",
        "gemini": "https://accounts.google.com/o/oauth2/auth?access_type=offline&client_id=fake&state=google-state"}
USER_CODE = "AB12-CD345"
GOOD_CODE = "pasted-code-secret#state-secret"
GOOGLE_CODE = "4/google-code"
CALLBACK = "http://localhost:8085/oauth2callback?state=google-state&code=4%2Fgoogle-code&scope=email"
NEW_TOKEN = {"claude": "new-claude-token", "codex": "new-codex-token", "gemini": "new-gemini-token"}
SECRETS = ("link-secret", LINK["codex"], USER_CODE, "pasted-code-secret", "state-secret", "google-state", "google-code",
           *NEW_TOKEN.values())
VARIABLE = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
LOGIN_FILE = {"claude": ".credentials.json", "codex": "auth.json", "gemini": "antigravity-oauth-token"}

# Part of both fake programs.
START_CHILD = r'''
def start_child(world, mode):
    code = ("import fcntl, os, sys, threading\nlock = open(sys.argv[1], 'w')\nfcntl.flock(lock, fcntl.LOCK_EX)\n"
            "with open(sys.argv[1] + '.part', 'w') as held:\n    held.write(str(os.getpid()))\n"
            "os.rename(sys.argv[1] + '.part', sys.argv[1] + '.held')\nthreading.Event().wait(50)\n")
    child = [sys.executable, "-c", code, str(world / "login-child.lock")]
    if mode == "child without parent":
        leave = "import subprocess, sys\nsubprocess.Popen(sys.argv[1:], start_new_session=True)\n"
        subprocess.run([sys.executable, "-c", leave, *child])
    else:
        subprocess.Popen(child, start_new_session=mode != "child",
                         env={} if mode == "child without environment" else None)
'''

# argv: <folder of the world> <"claude" | "codex"> <arguments of the command>
FAKE_CLI = r'''
import json, os, shutil, subprocess, sys, threading
from pathlib import Path

world, tool, args = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
if args == ["--version"]:
    print({"claude": "2.0.1 (Claude Code)", "codex": "codex-cli 0.9.0"}[tool])
    sys.exit(0)
settings = json.loads((world / "login.json").read_text())
mode, link = settings["modes"].get(tool, "ok"), settings["links"][tool]
variable = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}[tool]
config = Path(os.environ.get(variable) or Path(os.environ["HOME"]) / ("." + tool))
if not config.is_dir():
    sys.exit("Error: the folder does not exist")
with (world / "logins.jsonl").open("a") as calls:
    calls.write(json.dumps({"tool": tool, "args": args, "config": str(config), "mode": config.stat().st_mode & 0o777,
                            "node": shutil.which("node"), "env": sorted(os.environ)}) + "\n")


def say(text, end="\n"):
    print(text, end=end, flush=True)


def write(name, data):
    (config / name).write_text(json.dumps(data))


login = config / {"claude": ".credentials.json", "codex": "auth.json"}[tool]
if tool == "codex":
    login.unlink(missing_ok=True)
elif login.exists():
    write(login.name, {"claudeAiOauth": {"accessToken": "", "refreshToken": ""}})
if mode == "no link":
    say("\x1b[31mError: sign-in is\x1b[0m switched off")
    sys.exit(1)
if mode == "silent":
    threading.Event().wait(50)
if mode == "plain http":
    link = link.replace("https", "http")
if mode.startswith("child"):
    start_child(world, mode)
if tool == "claude":
    say("Opening browser to sign in...")
    try:
        subprocess.run([os.environ.get("BROWSER") or "xdg-open", link])
    except OSError:
        pass
    say("If the browser didn't open, visit:\n" + link[:40], end="")
    threading.Event().wait(0.05)
    say(link[40:] + "\n")
    say("Paste code here if prompted > ", end="")
    while True:
        line = sys.stdin.readline()
        if not line:
            sys.exit("the input was closed")
        code = line.strip()
        if "://" in code:
            say("That's a web address, not the code. If it's a sign-in link, open it in your browser.")
        elif "#" not in code:
            say("That doesn't look like the full code. Copy all of it, including the # in the middle.")
        else:
            break
else:
    code = settings["user_code"]
    say("\nFollow these steps to sign in:\n\n1. Open this link in your browser\n   \x1b[94m" + link + "\x1b[0m\n")
    say("2. Enter this one-time code \x1b[90m(expires in 15 minutes)\x1b[0m\n   \x1b[94m" + code + "\x1b[0m\n")
    while not (world / "approved").exists():
        threading.Event().wait(0.02)
if mode == "refused":
    if settings["last_words"]:
        write(login.name, {"tokens": {"access_token": settings["tokens"][tool]}})
    say(settings["last_words"] or
        "Login failed: status 400 for " + code + " at " + link + " " + "x" * 20 + " y" * 200)
    sys.exit(1)
if mode == "blank":
    write(login.name, {"claudeAiOauth": {"accessToken": ""}, "tokens": {"access_token": ""}})
elif mode != "no file" and tool == "claude":
    write(login.name, {"claudeAiOauth": {"accessToken": settings["tokens"][tool]}})
    account = {"account no object": "new@example.test", "account empty": {}}.get(mode, {"emailAddress": "new@example.test"})
    if mode != "account missing":
        write(".claude.json", {"oauthAccount": account, "userID": "of the own folder"})
    if mode == "account broken":
        (config / ".claude.json").write_text("{broken")
elif mode != "no file":
    write(login.name, {"tokens": {"access_token": settings["tokens"][tool]}})
say("Login successful.")
'''

# argv: <folder of the world> "gemini" <arguments of the command>
FAKE_AGY = r'''
import json, os, subprocess, sys, threading
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

world, args = Path(sys.argv[1]), sys.argv[3:]
if args == ["--version"]:
    print("1.6.3")
    sys.exit(0)
settings = json.loads((world / "login.json").read_text())
mode, link = settings["modes"].get("gemini", "ok"), settings["links"]["gemini"]
token = Path(os.environ["HOME"], ".gemini", "antigravity-cli", "antigravity-oauth-token")
with (world / "logins.jsonl").open("a") as calls:
    calls.write(json.dumps({"tool": "gemini", "args": args, "cwd": os.getcwd(), "env": sorted(os.environ),
                            "home": os.environ["HOME"], "data": os.environ.get("XDG_DATA_HOME"),
                            "no update": os.environ.get("AGY_CLI_DISABLE_AUTO_UPDATE")}) + "\n")
if args == ["login", "--status"]:
    if mode == "status hangs":
        start_child(world, "child with session")
        threading.Event().wait(50)
    while mode == "status waits" and not (world / "approved").exists():
        threading.Event().wait(0.02)
    if mode == "status refused":
        sys.exit(settings["last_words"])
    if mode == "no login" or not token.exists():
        sys.exit("Error: not signed in; run 'antigravity login' to sign in")
    print("Signed in")
    sys.exit(0)
if args != ["login", "--no-browser"]:
    sys.exit("Error: unknown arguments")
if mode == "no link":
    sys.exit("Error: sign-in is switched off")
if mode.startswith("child"):
    start_child(world, mode)
print("Open this URL in a browser to sign in with Google:\n\n  " + link[:40], end="", flush=True)
threading.Event().wait(0.05)
print(link[40:] + "\n\nPaste the authorization code (or full callback URL) and press Enter:", flush=True)
code = sys.stdin.readline().strip()
if "://" in code:
    code = parse_qs(urlsplit(code).query).get("code", [""])[0]
if mode == "refused":
    sys.exit(settings["last_words"])
if code != settings["google_code"]:
    sys.exit('Error: token exchange failed: oauth2: "invalid_grant" "Bad Request"')
if mode != "no login":
    token.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    token.write_text(settings["tokens"]["gemini"])
print("Login successful.")
'''

# A server that is killed while it saves a login: right before it replaces the real file number ``at`` (from 0),
# or right after the last one. argv: JSON [tool, command, env, own folders, code, at, number of real files]
KILLED_SERVER = r'''
import json, os, signal, sys, threading
from pathlib import Path
import tools_login

tool, exe, env, own, code, at, files = json.loads(sys.argv[1])
replace, done = os.replace, 0


def killing(source, target):
    global done
    real = Path(own) not in Path(target).parents
    if real and done == at:
        os.kill(os.getpid(), signal.SIGKILL)
    replace(source, target)
    done += real
    if real and done == at == files:
        os.kill(os.getpid(), signal.SIGKILL)


os.replace = killing
login = tools_login.start(tool, exe, env, Path(own))
while tools_login.get(login["id"])["state"] == "starting":
    threading.Event().wait(0.02)
if tool == "claude":
    tools_login.send_code(login["id"], code)
threading.Event().wait(20)
'''


class FakeOwner:
    """The owner of a Windows process tree. ``left``: the answers about its processes, one for each look."""

    def __init__(self, *left):
        self.active, self._left = True, list(left)

    def terminate(self) -> bool:
        return False

    def process_ids(self):
        return self._left.pop(0)


class LoginWorld:
    def __init__(self, folder: Path, commands: Path, own: Path, monkeypatch):
        import tools_login

        self.engine, self.folder, self.own, self._patch = tools_login, folder, own, monkeypatch
        self.home, self._commands = folder / "home", commands
        self.home.mkdir(parents=True, exist_ok=True)
        commands.mkdir(parents=True, exist_ok=True)
        self.env = {"HOME": str(self.home), "PATH": str(commands)}
        self._modes: dict = {}
        self._last_words = None
        self._program, self._agy = folder / "login_cli.py", folder / "login_agy.py"
        self._program.write_text(START_CHILD + FAKE_CLI, encoding="utf-8")
        self._agy.write_text(START_CHILD + FAKE_AGY, encoding="utf-8")
        self._save_modes()
        opened = shlex.quote(str(folder / "browser-opened"))
        self._script(commands / "xdg-open", f": > {opened}")

    # -- the commands ----------------------------------------------------------------------------
    @staticmethod
    def _script(path: Path, line: str) -> Path:
        path.write_text(f"#!/bin/sh\n{line}\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def _save_modes(self) -> None:
        (self.folder / "login.json").write_text(json.dumps(
            {"modes": self._modes, "links": LINK, "user_code": USER_CODE, "google_code": GOOGLE_CODE,
             "tokens": NEW_TOKEN, "last_words": self._last_words}), encoding="utf-8")

    def command(self, tool: str, path: "Path | None" = None) -> str:
        """Put the fake command at ``path`` (default: among the commands of the computer)."""
        program, name = (self._agy, "agy") if tool == "gemini" else (self._program, tool)
        words = [sys.executable, str(program), str(self.folder), tool]
        line = "exec " + " ".join(shlex.quote(word) for word in words) + ' "$@"'
        return str(self._script(path or self._commands / name, line))

    def mode(self, tool: str, mode: str) -> None:
        """``ok``, ``no link``, ``silent`` (prints nothing), ``plain http``, ``refused`` (after the code), ``no file``
        or ``blank`` (ends well without a login), ``account missing``, ``account broken``, ``account no object`` or
        ``account empty`` (ends well with a token), or one that starts a process that stays: ``child``, and with a
        session of its own ``child with session``, ``child without environment`` and ``child without parent``.
        Gemini knows ``ok``, ``no link``, ``refused``, the ``child`` ones, ``no login`` (ends well, but the status finds
        none), ``status refused`` (after a good login), ``status waits`` (until ``approve``) and ``status hangs`` (with
        a process of its own)."""
        self._modes[tool] = mode
        self._save_modes()

    def refuse_with(self, tool: str, last_words: str, mode: str = "refused") -> None:
        """The command fails after it has written a login, and ``last_words`` are its last output. With the mode
        ``status refused`` it is the status command of Gemini that fails."""
        self._last_words = last_words
        self.mode(tool, mode)

    def killed_while_saving(self, tool: str, at: int) -> None:
        """Another server process signs in and is killed right before it replaces the real file number ``at``, or
        after the last one if there is no such file."""
        self.approve()
        words = [tool, self.command(tool), self.env, str(self.own), GOOD_CODE, at, 2 if tool == "claude" else 1]
        ended = subprocess.run([sys.executable, "-c", KILLED_SERVER, json.dumps(words)], timeout=60,
                               env={**os.environ, "PYTHONPATH": str(Path(self.engine.__file__).parent)})
        assert ended.returncode == -signal.SIGKILL

    def approve(self) -> None:
        """The person enters the one-time code of Codex on the web page (or a waiting status of Gemini goes on)."""
        (self.folder / "approved").touch()

    def calls(self) -> list[dict]:
        path = self.folder / "logins.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def browser_opened(self) -> bool:
        return (self.folder / "browser-opened").exists()

    def child_started(self) -> bool:
        return (self.folder / "login-child.lock.held").exists()

    def child_known(self, login: dict) -> bool:
        """The relay has seen the process the command started."""
        pid = int((self.folder / "login-child.lock.held").read_text())
        return pid in self.engine._logins[login["id"]]._known

    def child_running(self) -> bool:
        """The process the command started holds a file lock as long as it lives."""
        import fcntl

        with open(self.folder / "login-child.lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
        return False

    # -- the files -------------------------------------------------------------------------------
    def real_folder(self, tool: str) -> Path:
        if tool == "gemini":
            return self.home / ".gemini" / "antigravity-cli"
        return Path(self.env.get(VARIABLE[tool]) or self.home / f".{tool}")

    def login_file(self, tool: str) -> Path:
        return self.real_folder(tool) / LOGIN_FILE[tool]

    def state_file(self) -> Path:
        """The ``.claude.json`` of the person."""
        return (self.real_folder("claude") if self.env.get(VARIABLE["claude"]) else self.home) / ".claude.json"

    def sign_in_before(self, tool: str) -> None:
        """The person has a login already."""
        self.real_folder(tool).mkdir(parents=True, exist_ok=True)
        old = {"claude": '{"claudeAiOauth": {"accessToken": "old"}}', "codex": '{"tokens": {"access_token": "old"}}',
               "gemini": "old"}
        self.login_file(tool).write_text(old[tool], encoding="utf-8")
        if tool == "claude":
            state = {"numStartups": 7, "oauthAccount": {"emailAddress": "old@example.test"},
                     "projects": {"/work/\uc791\uc5c5": {"history": ["cut emoji \ud83d"]}}}
            self.state_file().write_text(json.dumps(state), encoding="utf-8")

    def token(self, tool: str) -> str:
        if tool == "gemini":
            return self.login_file(tool).read_text(encoding="utf-8")
        data = json.loads(self.login_file(tool).read_text(encoding="utf-8"))
        return data["claudeAiOauth"]["accessToken"] if tool == "claude" else data["tokens"]["access_token"]

    def real_files(self) -> dict[str, bytes]:
        return {str(path.relative_to(self.home)): path.read_bytes() for path in self.home.rglob("*") if path.is_file()}

    def own_folders(self) -> list[Path]:
        return list(self.own.glob("*")) if self.own.exists() else []

    # -- driving the relay -----------------------------------------------------------------------
    def start(self, tool: str) -> dict:
        return self.engine.start(tool, self.command(tool), dict(self.env), self.own)

    def reach(self, login: dict, *states: str) -> dict:
        """The login once it is in one of ``states``."""
        from testkit import wait

        def look():
            view = self.engine.get(login["id"])
            return view if view["state"] in states else None

        return wait.until(look, timeout=20, message=f"the login did not reach {states}")

    def ready(self, tool: str) -> dict:
        """A started login that waits for the person."""
        return self.reach(self.start(tool), "waiting")

    def finish(self, login: dict) -> dict:
        """The person does the part of a person."""
        if login["tool"] == "codex":
            self.approve()
        else:
            self.engine.send_code(login["id"], GOOD_CODE if login["tool"] == "claude" else GOOGLE_CODE)
        return self.reach(login, "done", "failed")

    def limits(self, *, link: float = 60, login: float = 900, keep: float = 600, end: float = 30, look: float = 1,
               undo: tuple = (0, 0), status: float = 15) -> None:
        for name, value in (("LINK_TIMEOUT", link), ("LOGIN_TIMEOUT", login), ("KEEP_ENDED", keep), ("END_WAIT", end),
                            ("LOOK_PAUSE", look), ("UNDO_PAUSES", undo), ("STATUS_TIMEOUT", status)):
            self._patch.setattr(self.engine, name, value)

    def refuse_replacing(self, target: Path, after: int = 0):
        """``target`` can be replaced ``after`` times and then no more, as when another process holds it on Windows.
        Returns a call that ends this."""
        replace, held, seen = os.replace, [True], []

        def refusing(source, destination):
            if held and Path(destination) == target:
                seen.append(source)
                if len(seen) > after:
                    raise PermissionError(13, "in use")
            replace(source, destination)

        self._patch.setattr(self.engine.os, "replace", refusing)
        return held.clear

    def refuse_ending(self):
        """No process can be ended. Returns a call that ends this."""
        kill, held = os.kill, [True]

        def refusing(pid, sign):
            if held:
                raise PermissionError(1, "not permitted")
            kill(pid, sign)

        self._patch.setattr(self.engine.os, "kill", refusing)
        return held.clear

    def close(self) -> None:
        self.engine.shutdown()


@pytest.fixture
def logins(tmp_path, monkeypatch):
    """A ``LoginWorld`` without a server."""
    import tools_login

    monkeypatch.setattr(tools_login, "_logins", {})
    world = LoginWorld(tmp_path / "world", tmp_path / "world" / "bin", tmp_path / "world" / "own", monkeypatch)
    try:
        yield world
    finally:
        world.close()


@pytest.fixture
def server_logins(tools_server, monkeypatch):
    """A ``LoginWorld`` whose commands are found by ``tools_server`` (after ``command(tool)``)."""
    import tools_login

    monkeypatch.setattr(tools_login, "_logins", {})
    computer = tools_server.world
    world = LoginWorld(computer.folder, computer.bin, computer.tools_dir / ".login", monkeypatch)
    try:
        yield world
    finally:
        world.close()
