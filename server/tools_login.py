"""Signs Claude, Codex and Gemini in for the settings screen: runs the login command of the CLI and passes
on its link and its codes.

The commands of Claude and Codex delete the login that is there as soon as they start. So such a command
always gets a new folder of its own as ``CLAUDE_CONFIG_DIR`` or ``CODEX_HOME``. The real folder is written
only after the command and everything it started have ended and left a complete login.

Gemini (``agy``) leaves the old login alone until the new one is complete, and keeps it in the keyring of
the system or in a file. So it runs with the real home folder and saves the login itself; its own folder
is only the working directory and the mark of its processes. ``agy login --status`` in the same
environment then tells whether the login is there.

Claude's login is two files, which no system replaces in one step. So a save first writes a record
into the own folder. A save that a killed server cut off is finished from there at the next start
(``clear_leftovers``). One that fails is undone; an undo that fails too is tried again at the next
start of the server or of a login. The own folder is deleted as soon as no save is open.

Like ``tools_install`` this module uses the standard library only. The executable, the environment of
an AI run, the place for the own folders and the owner of a Windows process tree are arguments; the
arguments of the commands are fixed.

Links, one-time codes, pasted codes and tokens are never logged and never written to a file of
FlowGate. Only the link and the one-time code are in an answer, for the person who signs in.
"""
from __future__ import annotations

import atexit
import codecs
import contextlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid

ARGUMENTS = {"claude": ("auth", "login"), "codex": ("login", "--device-auth"), "gemini": ("login", "--no-browser")}
GEMINI_STATUS = ("login", "--status")
CODE_TOOLS = ("claude", "gemini")       # the person pastes a code; Codex shows one instead
FOLDER_VARIABLE = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
GEMINI_MARK = "FLOWGATE_LOGIN_FOLDER"   # shows _family the own folder; agy does not use it
LOGIN_FILE = {"claude": ".credentials.json", "codex": "auth.json"}
TOKEN = {"claude": ("claudeAiOauth", "accessToken"), "codex": ("tokens", "access_token")}
CLAUDE_STATE_FILE = ".claude.json"

LINK_TIMEOUT = 60                       # seconds until the link has to be there
LOGIN_TIMEOUT = 15 * 60                 # seconds for the whole login; a one-time code lives as long
STATUS_TIMEOUT = 15                     # seconds for the look at Gemini's new login; shorter than END_WAIT
KEEP_ENDED = 10 * 60                    # seconds the end of a login can be read
END_WAIT = 30                           # seconds a caller waits for the end of a login
LOOK_PAUSE = 1                          # seconds between two looks at the processes of a running command
UNDO_PAUSES = (0, 0.2, 0.5, 1)          # seconds before each try to undo a save
CODE_LIMIT = 4096
DETAIL_LIMIT = 160
OUTPUT_LIMIT = 64 * 1024

_ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\^_])")
# Both have to be followed by a space or a line end: the output arrives in pieces.
_LINK = re.compile(r"https://[^\s\"'<>]+(?=\s)")
_ONE_TIME_CODE = re.compile(r"(?<!\S)[A-Z0-9]{4,8}-[A-Z0-9]{4,8}(?=\s)")
# Claude keeps waiting after these answers: a code cut short, a verification code or an address.
_ASKS_AGAIN = re.compile(
    r"That(?:.s a web address| doesn.t look like the full code| looks like a verification code| address only works)"
    r"[^\n]*\n")
# "\0" stands for a known secret: the whole word around it goes.
_NOT_FOR_DETAIL = re.compile(
    r"(?<!\S)\S*\0\S*|(?<!\w)\w+://\S+|(?<!\S)[A-Z0-9]{4,8}-[A-Z0-9]{4,8}(?!\S)|Paste code here[^>\n]*>"
    r"|(?i:bearer[ \t]+|(?:token|secret|password|api[ _-]?key)[\"']?[ \t]*[:=][ \t]*)\S+")
# All that is shown of the output of Gemini. Its tokens are not in a file that could be read here, and nothing
# tells an unknown token from a word. So only these fixed texts get out, and nothing that stands around them.
_GEMINI_DETAIL = re.compile(
    r"Error: token exchange failed: oauth2: \"(?:invalid_request|invalid_client|invalid_grant|unauthorized_client"
    r"|unsupported_grant_type|invalid_scope)\"(?: \"Bad Request\")?"
    r"|Error: not signed in; run 'antigravity login' to sign in")
_LONG_WORD = re.compile(r"[\w.#~+=-]{8,}")
_TOKEN_NAME = re.compile(r"token|secret|key", re.IGNORECASE)

# The record of a save in the own folder: what a later start has to do with it.
_FINISH, _UNDO = ".flowgate-finish.json", ".flowgate-undo.json"

_log = logging.getLogger(__name__)
_lock = threading.RLock()               # the state of every login, and saving one
_starting = threading.Lock()            # one start at a time, so a tool never has two logins
_logins: "dict[str, _Login]" = {}


class LoginError(Exception):
    def __init__(self, code: str, status: int):
        super().__init__(code)
        self.code, self.status = code, status


class _Login:
    def __init__(self, tool: str, exe: str, env: dict[str, str], folder: Path, new_owner=None):
        self.id, self.tool, self.state = uuid.uuid4().hex, tool, "starting"
        self.url = self.user_code = self.error = self.detail = None
        self.ended: "float | None" = None
        self._exe, self._env, self._own = exe, env, folder / f"{tool}-{self.id}"
        self._new_owner = new_owner
        self._known: dict[int, bytes] = {}      # processes of the command, see _family
        self._began = time.monotonic()
        self._stop = threading.Event()
        self._stdin = None
        self._text = ""                 # the output since the last step, without escape sequences
        self._pasted: list[str] = []
        self._thread = threading.Thread(target=self._work, name="tools-login", daemon=True)

    def begin(self) -> None:
        self._thread.start()

    def view(self) -> dict:
        with _lock:
            return {"id": self.id, "tool": self.tool, "state": self.state, "url": self.url,
                    "user_code": self.user_code, "error": self.error, "detail": self.detail}

    def stop(self) -> None:
        self._stop.set()

    def wait_end(self) -> bool:
        """False if the login, which includes every process of its command, has not ended in time."""
        if self.ended is None:
            self._thread.join(END_WAIT)
        return self.ended is not None

    def refuse(self) -> None:
        self.state, self.error, self.ended = "failed", "login_start_failed", time.monotonic()

    def send_code(self, code: str) -> None:
        with _lock:
            if self.tool not in CODE_TOOLS or self.state != "waiting" or self._stop.is_set():
                raise LoginError("code_not_expected", 409)
            try:
                line = code.encode("utf-8") + b"\n"
            except UnicodeEncodeError:
                line = b""
            if not line or not code.strip() or len(code) > CODE_LIMIT or code.splitlines() != [code]:
                raise LoginError("code_invalid", 422)
            self._pasted += [code, *code.split("#")]
            self.state, self.error, self._text = "checking", None, ""
            stdin = self._stdin
        try:
            stdin.write(line)
            stdin.flush()
        except (OSError, ValueError):
            pass                        # the command has just ended, which decides the login

    # -- the thread of the login -----------------------------------------------------------------
    def _work(self) -> None:
        state, error = "failed", "login_start_failed"
        try:
            self._own.mkdir(mode=0o700, parents=True)
            state, error = self._run()
        except Exception as exc:  # noqa: BLE001 -- the screen has to learn about the end
            _log.warning("login of %s: %s", self.tool, _reason(exc))
        tokens = _tokens_in(self._own / LOGIN_FILE[self.tool]) if self.tool in LOGIN_FILE else []
        _delete_own(self._own)
        with _lock:
            # After a failed save the output only says that the command went well.
            if state == "failed" and error != "login_save_failed":
                self.detail = self._last_line(tokens)
            self.state, self.error, self.ended = state, error, time.monotonic()
            self._text, self._pasted, self._stdin = "", [], None
            self._env = {}
        _log.info("login of %s ended: %s", self.tool, error or state)

    def _run(self) -> "tuple[str, str | None]":
        """Run the command to its end; returns the final state and the error code."""
        code, timeout = self._command(ARGUMENTS[self.tool], self._wait)
        if self.tool == "gemini" and code == 0:
            return self._confirm()
        with _lock:                     # a cancel is accepted up to here; afterwards the login is saved
            if self._stop.is_set():
                return "cancelled", None
            if timeout:
                return "failed", timeout
            if code is None or self.state == "starting":
                return "failed", "login_start_failed"
            if code != 0:
                return "failed", "login_failed"
            return self._save()

    def _confirm(self) -> "tuple[str, str | None]":
        """Gemini has saved its login. A cancel cannot take that back, so it no longer changes the end."""
        with _lock:
            self._text = ""             # from here on the output tells why there is no login
        try:
            code, _ = self._command(GEMINI_STATUS, self._wait_status)
        except OSError as exc:
            _log.warning("login of %s not confirmed: %s", self.tool, _reason(exc))
            code = None
        return ("done", None) if code == 0 else ("failed", "login_failed")

    def _command_env(self) -> dict[str, str]:
        env = {**self._env, FOLDER_VARIABLE.get(self.tool, GEMINI_MARK): str(self._own), "BROWSER": _no_browser()}
        if self.tool == "gemini":
            env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
        return env

    def _command(self, arguments: tuple, wait) -> "tuple[int | None, str | None]":
        """Run one command of the CLI for as long as ``wait`` takes, then end everything it started. Returns
        its exit code, None if it could not be started, and what ``wait`` returned."""
        owner, options = None, {"start_new_session": True}
        if os.name == "nt":
            owner = self._new_owner(self.id)
            if not owner.active:        # nothing else can tell there that every process has ended
                return None, None
            options = {"creationflags": owner.creationflags(
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)}
        try:
            process = subprocess.Popen([self._exe, *arguments], cwd=str(self._own), env=self._command_env(),
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       **options)
        except BaseException:
            if owner:
                owner.close()
            raise
        reader = threading.Thread(target=self._read, args=(process.stdout,), name="tools-login-output", daemon=True)
        try:
            if owner and not owner.attach(process):
                return None, None
            with _lock:
                self._stdin = process.stdin
            reader.start()
            timeout = wait(process)
        finally:
            self._end(process, owner)   # also what a command that ended by itself left running
        reader.join(5)
        for pipe in (process.stdin, process.stdout):
            if pipe is process.stdin or not reader.is_alive():
                try:
                    pipe.close()
                except (OSError, ValueError):
                    pass
        return process.returncode, timeout

    def _wait(self, process: subprocess.Popen) -> "str | None":
        """Wait for the end of the command or a cancel; returns the error code of a time limit."""
        looked = self._began
        while process.poll() is None and not self._stop.wait(0.1):
            if time.monotonic() - looked >= LOOK_PAUSE and _has_proc():
                self._known.update(_family(process.pid, os.fsencode(self._own), self._known))
                looked = time.monotonic()
            passed = time.monotonic() - self._began
            if passed >= LOGIN_TIMEOUT:
                return "login_timeout"
            if passed >= LINK_TIMEOUT and self.state == "starting":
                return "login_start_failed"
        return None

    @staticmethod
    def _wait_status(process: subprocess.Popen) -> None:
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(STATUS_TIMEOUT)

    def _end(self, process: subprocess.Popen, owner) -> None:
        """End the command and everything it started. Returns only when none of it runs any more: until
        then the login has not ended, so no other login of the tool starts."""
        began, warned = time.monotonic(), False
        while not _tree_ended(process, owner, os.fsencode(self._own), self._known):
            if not warned and time.monotonic() - began >= 10:
                _log.warning("login of %s: its processes do not end", self.tool)
                warned = True
            time.sleep(1 if warned else 0.05)
        process.wait()
        if owner:
            owner.close()

    def _read(self, stream) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            try:
                chunk = stream.read1(4096)
            except (OSError, ValueError):
                return
            if not chunk:
                return
            with _lock:
                self._take(decoder.decode(chunk))

    def _take(self, part: str) -> None:
        self._text = _ESCAPES.sub("", self._text + part)[-OUTPUT_LIMIT:]
        if self.state == "starting":
            link = _LINK.search(self._text)
            code = _ONE_TIME_CODE.search(self._text, link.end()) if link and self.tool == "codex" else None
            if link and (code or self.tool in CODE_TOOLS):
                self.url, self.user_code = link.group(), code.group() if code else None
                self.state, self._text = "waiting", self._text[(code or link).end():]
        elif self.state == "checking" and self.tool == "claude":
            again = _ASKS_AGAIN.search(self._text)
            if again:
                self.state, self.error, self._text = "waiting", "code_incomplete", self._text[again.end():]

    def _last_line(self, tokens: list[str]) -> "str | None":
        """The last output without a link, a code or a token. What is known is taken out by its value,
        however short it is; a token that is not known by its look. Of Gemini only known messages are shown."""
        if self.tool == "gemini":
            shown = _GEMINI_DETAIL.findall(self._text)
            return shown[-1] if shown else None
        known = [*self._pasted, *tokens, self.user_code or ""]
        values = [value for text in known for value in (text.strip(), " ".join(text.split()))]
        secrets = sorted({value for value in values if value}, key=len, reverse=True)
        text = self._text
        for secret in secrets:
            text = text.replace(secret, "\0")
        text = _LONG_WORD.sub(_no_token, _NOT_FOR_DETAIL.sub("", text))
        lines = [line for line in (_without(line, secrets) for line in text.splitlines()) if line]
        return lines[-1][:DETAIL_LIMIT] if lines else None

    # -- the real folder -------------------------------------------------------------------------
    def _save(self) -> "tuple[str, str | None]":
        account = None
        try:
            usable = _has_token(self.tool, json.loads((self._own / LOGIN_FILE[self.tool]).read_bytes()))
            if self.tool == "claude":   # the token alone would stand next to the account of the old login
                account = _settings((self._own / CLAUDE_STATE_FILE).read_bytes()).get("oauthAccount")
                usable = usable and isinstance(account, dict) and bool(account)
        except (OSError, ValueError):
            usable = False
        if not usable:
            return "failed", "login_failed"
        try:
            _start_save(self._own, self.tool, self._env, account)
        except Exception as exc:  # noqa: BLE001 -- whatever it is, the login could not be saved
            _log.warning("login of %s not saved: %s", self.tool, _reason(exc))
            return "failed", "login_save_failed"
        return "done", None


# ── secrets ──────────────────────────────────────────────────────────────────

def _no_token(word: re.Match) -> str:
    """Words of a message have no digits among their letters; tokens do."""
    text = word.group()
    mixed = any(char.isdigit() for char in text) and any(char.isalpha() for char in text)
    return "" if mixed or len(text) >= 32 else text


def _without(line: str, secrets: list[str]) -> str:
    """Repeated until nothing changes: what was taken out before can have put another one together."""
    while True:
        shorter = " ".join(line.split())
        for secret in secrets:
            shorter = shorter.replace(secret, "")
        if shorter == line:
            return line
        line = shorter


def _tokens_in(path: Path) -> list[str]:
    """The tokens of a login file, also of a login that was not finished."""
    try:
        rest = [json.loads(path.read_bytes())]
    except (OSError, ValueError):
        return []
    found: list[str] = []
    while rest:
        item = rest.pop()
        if isinstance(item, dict):
            found += [value for name, value in item.items() if isinstance(value, str) and _TOKEN_NAME.search(name)]
            rest += item.values()
        elif isinstance(item, list):
            rest += item
    return found


# ── files ────────────────────────────────────────────────────────────────────

def _reason(exc: Exception) -> str:
    """Without the message, which can quote what was read."""
    return f"{type(exc).__name__} {getattr(exc, 'strerror', None) or ''}".strip()


def _has_token(tool: str, data) -> bool:
    """A command that started but did not finish leaves the file with empty tokens."""
    group, name = TOKEN[tool]
    tokens = data.get(group) if isinstance(data, dict) else None
    token = tokens.get(name) if isinstance(tokens, dict) else None
    return isinstance(token, str) and bool(token)


def _home(env: dict[str, str]) -> Path:
    return Path(env.get("USERPROFILE" if os.name == "nt" else "HOME") or Path.home())


def _real_folder(tool: str, env: dict[str, str]) -> Path:
    return Path(env.get(FOLDER_VARIABLE[tool]) or _home(env) / f".{tool}")


def _settings(text: bytes) -> dict:
    """The content of a ``.claude.json``. One that is no JSON object is an error: replacing it would lose it."""
    decoded = text.decode("utf-8-sig")
    data = json.loads(decoded) if decoded.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def _with_account(text: bytes, account: "dict | None") -> bytes:
    """``text`` with another account; everything else in it stays."""
    data = {**_settings(text), "oauthAccount": account}
    if account is None:
        del data["oauthAccount"]
    # ASCII output: the file can hold half emojis (cut texts), which UTF-8 cannot.
    return json.dumps(data, indent=2).encode("ascii")


def _content(path: Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _delete(path: Path) -> None:
    try:
        path.unlink()
    except (FileNotFoundError, NotADirectoryError):
        pass


def _write(path: Path, data: bytes) -> None:
    """A new file (mode 0600), complete on the disk when this returns."""
    _delete(path)
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(handle, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


# ── saving a login ───────────────────────────────────────────────────────────
#
# Next to a real file a save uses ``<name>.<own folder>.new`` (the new content) and, for Claude's account,
# ``.old`` (the content before). Both are complete before the first real file is replaced.

def _beside(target: Path, own: Path, ending: str) -> Path:
    return target.with_name(f"{target.name}.{own.name}.{ending}")


def _start_save(own: Path, tool: str, env: dict[str, str], account: "dict | None") -> None:
    login = os.path.realpath(_real_folder(tool, env) / LOGIN_FILE[tool])       # a link stays a link
    state = None
    if tool == "claude":
        folder = _real_folder(tool, env) if env.get(FOLDER_VARIABLE[tool]) else _home(env)
        state = os.path.realpath(folder / CLAUDE_STATE_FILE)
    record = {"tool": tool, "login": login, "state": state, "account": account}
    _write(own / "record", json.dumps(record).encode("ascii"))
    os.replace(own / "record", own / _FINISH)
    _finish_save(own)


def _finish_save(own: Path) -> None:
    """Do what the record says, from any point an earlier try got to. An error is raised after the real
    files have their old content again."""
    record = json.loads((own / _FINISH).read_bytes())
    login = Path(record["login"])
    try:
        data = (own / LOGIN_FILE[record["tool"]]).read_bytes()
        if _content(login) != data:     # else everything was replaced: this file is the last one
            login.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write(_beside(login, own, "new"), data)
            if record["state"]:
                _replace_account(Path(record["state"]), own, record["account"])
            os.replace(_beside(login, own, "new"), login)
    except Exception:
        _give_up(own, record)
        raise
    _close_save(own, record)            # if that fails, the next start repeats it


def _replace_account(state: Path, own: Path, account: dict) -> None:
    state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    before = _content(state)
    if _settings(before).get("oauthAccount") != account:        # else an earlier try has done it
        _write(_beside(state, own, "old"), before)
        _write(_beside(state, own, "new"), _with_account(before, account))
        os.replace(_beside(state, own, "new"), state)


def _give_up(own: Path, record: dict) -> None:
    try:
        os.replace(own / _FINISH, own / _UNDO)
    except OSError:
        pass                            # if the undo fails too, the next start finishes the save instead
    for pause in UNDO_PAUSES:
        time.sleep(pause)
        if _undone(own, record):
            return
    _log.error("login of %s: the old account cannot be restored now, the next start tries again", record["tool"])


def _undone(own: Path, record: dict) -> bool:
    """Undo a save. Only the account can have been replaced: the login file is the last one."""
    try:
        if record["state"]:
            _restore_account(Path(record["state"]), own, record["account"])
    except OSError:
        return False
    return _close_save(own, record)


def _restore_account(state: Path, own: Path, account: dict) -> None:
    old = _beside(state, own, "old")
    if not old.exists():
        return
    before, now = old.read_bytes(), _content(state)
    try:
        if now == _with_account(before, account):
            if before:
                os.replace(old, state)
            else:
                state.unlink()
        elif _settings(now).get("oauthAccount") == account:     # Claude has written the file since
            _write(_beside(state, own, "new"), _with_account(now, _settings(before).get("oauthAccount")))
            os.replace(_beside(state, own, "new"), state)
    except ValueError:
        pass                            # somebody has broken the file since; it is not ours to replace


def _close_save(own: Path, record: dict) -> bool:
    """Delete the files next to the real ones, then the record."""
    try:
        for target in filter(None, (record["login"], record["state"])):
            for ending in ("new", "old"):
                _delete(_beside(Path(target), own, ending))
        for name in (_FINISH, _UNDO):
            _delete(own / name)
    except OSError:
        return False
    return True


def _delete_own(own: Path) -> bool:
    """False if a save is still open: then its record stays, and the login only if it is still needed."""
    if (own / _FINISH).exists():
        return False
    if (own / _UNDO).exists():
        for path in list(own.iterdir()):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            elif path.name != _UNDO:
                with contextlib.suppress(OSError):
                    path.unlink()
        return False
    shutil.rmtree(own, ignore_errors=True)
    return True


def clear_leftovers(folder: Path, tool: str = "") -> bool:
    """Finish or undo the saves that were cut off and delete the own folders of ended logins: all when the
    server starts, those of ``tool`` before its next login. False if a save is still open."""
    closed = True
    for own in list(folder.glob(f"{tool}*")):
        try:
            if (own / _FINISH).exists():
                _finish_save(own)
            elif (own / _UNDO).exists():
                _undone(own, json.loads((own / _UNDO).read_bytes()))
        except Exception as exc:  # noqa: BLE001 -- the server has to start
            _log.warning("a login that was cut off is not saved: %s", _reason(exc))
        closed = _delete_own(own) and closed
    return closed


def make_config_folders(env: dict[str, str]) -> None:
    """Create the folders ``CLAUDE_CONFIG_DIR`` and ``CODEX_HOME`` name: Codex does not start without."""
    for name in FOLDER_VARIABLE.values():
        if env.get(name):
            try:
                Path(env[name]).mkdir(mode=0o700, parents=True, exist_ok=True)
            except OSError as exc:
                _log.warning("the folder of %s cannot be created: %s", name, _reason(exc))


def keep_gemini_folder(env: dict[str, str], kept: Path) -> None:
    """Make ``.gemini`` in the home folder a link to ``kept``, unless there is one already. For a container:
    its home folder goes with it, and no variable names another folder for Gemini."""
    try:
        folder = _home(env) / ".gemini"
        if not os.path.lexists(folder):
            kept.mkdir(mode=0o700, parents=True, exist_ok=True)
            kept.chmod(0o700)           # it can be there already, with other rights
            folder.symlink_to(kept, target_is_directory=True)
    except (OSError, RuntimeError) as exc:      # RuntimeError: the user has no home folder
        _log.warning("the login of gemini will not outlast the container: %s", _reason(exc))


# ── processes ────────────────────────────────────────────────────────────────

def _no_browser() -> str:
    """A program that ignores the link it is given. The person opens it on the own computer."""
    if os.name == "nt":
        return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "where.exe")
    return "true"


def _tree_ended(process: subprocess.Popen, owner, mark: bytes, known: "dict[int, bytes]") -> bool:
    """End the command and everything it started; True if nothing of it was running any more. The caller
    repeats this until then: a kill takes a moment, and it can fail."""
    try:
        if os.name == "nt":
            return _job_ended(owner) if owner.active else _taskkill(process.pid)
        if _has_proc():
            return _family_ended(process.pid, mark, known)
        process.poll()
        os.killpg(process.pid, signal.SIGKILL)
        return False
    except ProcessLookupError:
        return True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _job_ended(owner) -> bool:
    """The Job Object holds every process of the command, whoever started it."""
    owner.terminate()
    return owner.process_ids() == frozenset()           # None: Windows did not say


def _taskkill(pid: int) -> bool:
    """For a command the Job Object did not take."""
    system = os.environ.get("SystemRoot", r"C:\Windows")
    done = subprocess.run([str(Path(system) / "System32" / "taskkill.exe"), "/F", "/T", "/PID", str(pid)],
                          env={"SystemRoot": system}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    return done.returncode == 0


def _has_proc() -> bool:
    return os.path.exists("/proc/self/stat")


def _family(root: int, mark: bytes, known: "dict[int, bytes]") -> "dict[int, bytes]":
    """``{pid: start time}`` of the running processes of the command: its session, every process with the
    own folder (``mark``) in its environment, those ``known`` from before, and whatever these started.
    The environment is inherited, so it also shows a process that left the session and lost its parent."""
    table = {}
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) == os.getpid():
            continue
        try:
            row = Path("/proc", name, "stat").read_bytes().rpartition(b")")[2].split()
            try:
                marked = mark in Path("/proc", name, "environ").read_bytes()
            except PermissionError:     # of another user
                marked = False
        except OSError:                 # it has just ended
            continue
        if row[0] not in (b"Z", b"X"):
            table[int(name)] = (int(row[1]), int(row[2]), int(row[3]), row[19], marked)
    found = {pid for pid, (_, group, session, start, marked) in table.items()
             if marked or root in (group, session) or known.get(pid) == start}
    while True:
        more = {pid for pid, (parent, group, session, _, _) in table.items()
                if pid not in found and not found.isdisjoint((parent, group, session))}
        if not more:
            return {pid: table[pid][3] for pid in found}
        found |= more


def _family_ended(root: int, mark: bytes, known: "dict[int, bytes]") -> bool:
    """Stop all first: a stopped process starts no other and keeps its children, so none is missed."""
    stopped: dict[int, bytes] = {}
    while True:
        fresh = {pid: start for pid, start in _family(root, mark, {**known, **stopped}).items()
                 if stopped.get(pid) != start}
        if not fresh:
            break
        _signal_all(fresh, signal.SIGSTOP)
        stopped.update(fresh)
    known.update(stopped)
    _signal_all(stopped, signal.SIGKILL)
    return not stopped


def _signal_all(pids, sign: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, sign)
        except OSError:
            pass                        # ended, or not ours to end: the next look tells


# ── what the server calls ────────────────────────────────────────────────────

def _find(login_id: str) -> _Login:
    with _lock:
        for old in [login for login in _logins.values()
                    if login.ended is not None and time.monotonic() - login.ended >= KEEP_ENDED]:
            del _logins[old.id]
        if login_id not in _logins:
            raise LoginError("login_not_found", 404)
        return _logins[login_id]


def start(tool: str, exe: str, env: dict[str, str], folder: Path, new_owner=None) -> dict:
    """Start the login of ``tool``. One of the same tool that still runs is cancelled first. While its
    processes do not end, or its save cannot be closed, the new login fails without running anything.
    ``new_owner`` makes the owner of a Windows process tree (``WindowsProcessOwner``); needed there only."""
    if os.name == "nt":                 # names of variables have no case there
        env = {name.upper(): value for name, value in env.items()}
    with _starting:
        ready = cancel_tool(tool) and clear_leftovers(folder, f"{tool}-")
        login = _Login(tool, exe, env, folder, new_owner)
        with _lock:
            _logins[login.id] = login
            if ready:
                login.begin()
            else:
                login.refuse()
    return login.view()


def get(login_id: str) -> dict:
    return _find(login_id).view()


def send_code(login_id: str, code: str) -> dict:
    login = _find(login_id)
    login.send_code(code)
    return login.view()


def cancel(login_id: str) -> dict:
    """Returns after the command has ended. A login that ended before keeps its state, and so does one
    whose processes do not end in time: it is cancelled when they have."""
    login = _find(login_id)
    login.stop()
    login.wait_end()
    return login.view()


def _cancel_all(logins: "list[_Login]") -> bool:
    for login in logins:
        login.stop()
    return all([login.wait_end() for login in logins])


def cancel_tool(tool: str) -> bool:
    """False if a login of ``tool`` has not ended: its processes may still use the tool."""
    with _lock:
        running = [login for login in _logins.values() if login.tool == tool and login.ended is None]
    return _cancel_all(running)


@atexit.register
def shutdown() -> None:
    """End every login with the server."""
    with _lock:
        running = [login for login in _logins.values() if login.ended is None]
    if not _cancel_all(running):
        _log.error("the server stops, but processes of a login still run")
