"""A real server process and a fake AI CLI for the e2e scenarios.

``e2e_server`` starts ``routers.main:app`` under uvicorn in its own process group, on a free
loopback port, over the database file and the storage folder of the test (seed them first with the
``store`` fixture and ``testkit.seed``). The server runs its own start sequence, so everything a
scenario does after ``start()`` goes through HTTP only.

``fake_cli`` is a provider command: a small Python program the server's invoke engine spawns exactly
as it spawns a vendor CLI (prompt on stdin, ``FLOWGATE_TOKEN`` in the environment). It reads the
prompt, performs the steps of its plan against the server's HTTP API with the worker token, and
records every invocation, so a scenario asserts on what the server really sent and received.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from testkit import wait

SERVER_DIR = Path(__file__).resolve().parents[3]
CONTEXT = "/flowgate"
START_TIMEOUT_SECONDS = 90
STOP_TIMEOUT_SECONDS = 20
LOG_TAIL_CHARS = 6000

FAKE_CLI_SOURCE = r'''
import json, os, re, sys, threading, time, urllib.error, urllib.request

plan_path, log_path = sys.argv[1], sys.argv[2]
prompt = sys.stdin.buffer.read().decode("utf-8", "replace")
token = os.environ.get("FLOWGATE_TOKEN", "")
try:
    with open(log_path + ".started", encoding="utf-8") as handle:
        seen = sum(1 for _ in handle)
except OSError:
    seen = 0
with open(log_path + ".started", "a", encoding="utf-8") as handle:
    handle.write("started\n")
with open(plan_path, encoding="utf-8") as handle:
    steps = json.load(handle)["steps"]
step = steps[min(seen, len(steps) - 1)]
record = {"n": seen, "step": step, "prompt": prompt.replace(token, "<token>") if token else prompt}

if step.get("hold_until"):
    pause, deadline = threading.Event(), time.monotonic() + 100
    while not os.path.exists(step["hold_until"]) and time.monotonic() < deadline:
        pause.wait(0.05)


def post(url, payload):
    data = json.dumps(payload).encode("ascii")
    request = urllib.request.Request(url, data=data, method="POST", headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def get(url):
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


code = 0
if step["kind"] == "chat_reply":
    url = re.search(r"POST (\S+/conversation/\S+/turn)", prompt).group(1)
    key = re.search(r"idempotency_key\W+([A-Za-z0-9_.-]+)", prompt).group(1)
    probe = re.search(r"^fg-probe:\S+$", prompt, re.MULTILINE)
    if step.get("command"):
        status, text = post(url.split("/conversation/")[0] + "/chat-commands", step["command"])
        record["command"] = [status, text[:3000]]
    body = step["text"] + ("\n\n" + probe.group(0) if probe else "")
    status, text = post(url, {"body": body, "idempotency_key": key})
    record.update(status=status, response=text[:2000])
    code = 0 if status in (200, 201) else 1
elif step["kind"] == "card_result":
    base = re.search(r"Artifact registration: POST (\S+)/inbox", prompt).group(1)
    marker = prompt.index("Submission context")
    ctx, _ = json.JSONDecoder().raw_decode(prompt[prompt.index("{", marker):])
    files = step.get("files", {})
    for path, text in files.items():
        status, reply = post(base + "/remote/write", {"path": path, "content": text})
        record.setdefault("writes", []).append([path, status, reply[:300]])
    body = step.get("body", "Done.\n")
    if ctx.get("action") == "edit":
        status, reply = get(base + "/document/" + ctx["doc_id"])
        current = json.loads(reply)["content"]
        body = current.rstrip("\n") + "\n\n" + body
    if files:
        body = body.rstrip("\n") + "\n\n## Changed Files\n\n" + "\n".join("- " + p for p in files) + "\n"
    ctx["content"] = body
    if ctx.get("edit_reason") == "rejected":
        ctx["rejection_response"] = step.get("rejection_response", "Fixed as the review asked.")
    if files or ctx.get("doc_type") in ("TR", "NR"):
        ctx["commit_message"] = step.get("commit_message", "test(e2e): change files")
    status, reply = post(base + "/inbox", ctx)
    record.update(status=status, response=reply[:3000])
    code = 0 if status in (200, 201) else 1
elif step["kind"] == "review":
    base = re.search(r"Submit your review: POST (\S+)/inbox", prompt).group(1)
    doc_id = re.search(r"Review the target document \(([^)]+)\)", prompt).group(1)
    payload = {"action": "review", "project": doc_id.split(".")[0], "doc_id": doc_id, "verdict": step["verdict"],
               "findings": step.get("findings", []), "comment": step.get("comment", "")}
    status, reply = post(base + "/inbox", dict(payload, dry_run=True))
    receipt = json.loads(reply).get("receipt") if status == 200 else None
    record["preflight"] = [status, reply[:600]]
    if receipt:
        payload["receipt"] = receipt
        status, reply = post(base + "/inbox", payload)
    record.update(status=status, response=reply[:3000])
    code = 0 if status in (200, 201) else 1
elif step["kind"] == "question":
    url = re.search(r"POST (\S+/q/\S+/questions)", prompt).group(1)
    status, reply = post(url, {"asker_kind": "ai", "questions": [{"title": step["title"], "body": step["body"]}]})
    record.update(url=url, status=status, response=reply[:2000])
    code = 0 if status in (200, 201) else 1
elif step["kind"] == "exit":
    code = int(step.get("code", 1))
    sys.stderr.write(step.get("stderr", ""))
record["exit_code"] = code
with open(log_path, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(record) + "\n")
sys.exit(code)
'''


class Reply:
    """What the server answered: ``status_code``, ``text`` and ``json()``, shaped like the in-process client's."""

    def __init__(self, status_code: int, text: str):
        self.status_code, self.text = status_code, text

    def json(self):
        return json.loads(self.text)


class ServerClient:
    """HTTP client of the running server. ``login`` keeps the access token for later requests."""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.token: str | None = None

    def request(self, method: str, path: str, *, json_body=None, params=None, token: str | None = None) -> Reply:
        url = f"{self.base_url}{CONTEXT}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"Accept": "application/json"}
        data = None
        if json_body is not None:
            data = json.dumps(json_body).encode("ascii")
            headers["Content-Type"] = "application/json"
        bearer = token or self.token
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return Reply(response.status, response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as error:
            return Reply(error.code, error.read().decode("utf-8", "replace"))

    def get(self, path: str, **kwargs) -> Reply:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs) -> Reply:
        return self.request("POST", path, **kwargs)

    def patch(self, path: str, **kwargs) -> Reply:
        return self.request("PATCH", path, **kwargs)

    def put(self, path: str, **kwargs) -> Reply:
        return self.request("PUT", path, **kwargs)

    def login(self, user: dict) -> dict:
        reply = self.post("/auth/login", json_body={"username": user["username"], "password": user["password"]})
        body = reply.json()
        if reply.status_code != 200 or "access_token" not in body:
            raise AssertionError(f"login failed for {user['username']}: {reply.status_code} {reply.text}")
        self.token = body["access_token"]
        return body


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class ServerProcess:
    """One uvicorn process of the real application. ``start`` is called after the test has seeded its data."""

    def __init__(self, db_path: Path, storage_root: Path, runtime: Path):
        self.db_path, self.storage_root, self.runtime = Path(db_path), Path(storage_root), Path(runtime)
        self.port: int | None = None
        self._proc: subprocess.Popen | None = None
        self._log = None

    @property
    def log_path(self) -> Path:
        return self.runtime / "server.log"

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def log_tail(self) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-LOG_TAIL_CHARS:]
        except OSError:
            return ""

    def _environment(self) -> dict:
        # The server gets no FLOWGATE_* variable of the host (a Self-check run exports its own).
        env = {k: v for k, v in os.environ.items() if not k.startswith("FLOWGATE_")}
        env.update({
            "TESTING": "0",
            "SECRET_KEY": os.environ.get("SECRET_KEY", "test-secret-key-for-testing-only-32c"),
            "ALLOWED_ORIGIN": "http://localhost",
            "CONTEXT": CONTEXT,
            "DB_TYPE": "sqlite3",
            "DB_PATH": str(self.db_path),
            # The file is a copy of the migrated original: the start sequence must not migrate it again.
            "AUTO_MIGRATION": "false",
            "RATE_LIMIT_DEFAULT": "1000000/minute",
            "RATE_LIMIT_LOGIN": "1000000/minute",
            "GIT_ASK_YESNO": "false",
            "GIT_TERMINAL_PROMPT": "0",
            "USERNAME": "flowgate-test",
            "PYTHONPATH": str(SERVER_DIR),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
            "FLOWGATE_STORAGE_DIR": str(self.storage_root),
            "FLOWGATE_PORT": str(self.port),
            "FLOWGATE_BIND_HOST": "127.0.0.1",
            "FLOWGATE_TOKEN_PEPPER_ACTIVE_ID": "test",
            "FLOWGATE_TOKEN_PEPPER_test": "test-token-pepper-for-testing-only",
            "FLOWGATE_GIT_REMOTE_RETRY_DELAYS": "0,0",
            # The fake CLI registers its result before it exits: no late commit for the judge to wait for.
            "FLOWGATE_ORACLE_SETTLE_SEC": "0",
            # The servers of a test run share one source tree: none of them builds its help site.
            "FLOWGATE_HELP_BUILD": "off",
        })
        return env

    def start(self) -> "ServerProcess":
        assert self._proc is None, "server already started"
        self.port = _free_port()
        self._log = open(self.log_path, "wb")
        command = [sys.executable, "-m", "uvicorn", "routers.main:app", "--host", "127.0.0.1",
                   "--port", str(self.port), "--timeout-graceful-shutdown", "3", "--log-level", "warning"]
        self._proc = subprocess.Popen(command, cwd=str(SERVER_DIR), env=self._environment(), stdout=self._log,
                                      stderr=subprocess.STDOUT, start_new_session=(os.name != "nt"))
        try:
            wait.until(self._accepting, timeout=START_TIMEOUT_SECONDS, interval=0.1)
        except AssertionError as error:
            tail = self.log_tail()
            self.stop()
            raise AssertionError(f"server did not come up: {error}\n--- server log tail ---\n{tail}") from None
        return self

    def _accepting(self) -> bool:
        if self._proc.poll() is not None:
            raise AssertionError(f"server exited with status {self._proc.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=1):
                return True
        except OSError:
            return False

    def client(self) -> ServerClient:
        return ServerClient(self.base_url)

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            self._signal(proc, signal.SIGTERM if os.name != "nt" else None)
            try:
                proc.wait(timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                self._signal(proc, signal.SIGKILL if os.name != "nt" else None, force=True)
                proc.wait(timeout=STOP_TIMEOUT_SECONDS)
            if os.name != "nt":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)   # whatever the server's children left in its group
                except (ProcessLookupError, PermissionError):
                    pass
        if self._log is not None:
            self._log.close()
            self._log = None

    @staticmethod
    def _signal(proc, signum, force: bool = False) -> None:
        try:
            if os.name == "nt":
                proc.kill() if force else proc.terminate()
            else:
                os.killpg(proc.pid, signum)
        except (ProcessLookupError, PermissionError):
            pass


class FakeCli:
    """A provider command whose behaviour is a list of steps; invocation ``n`` runs ``steps[n]`` (the last one repeats).

    Step kinds: ``{"kind": "chat_reply", "text": ..., "command": {...}}`` appends the AI turn of a chat run through the
    worker route (with ``command``, it first asks the server to run that command and waits for the answer);
    ``{"kind": "card_result", "body": ..., "files": {path: text}}`` writes the files and registers the card's result
    document; ``{"kind": "review", "verdict": "pass"|"issues", "findings": [...]}`` reports a review;
    ``{"kind": "question", "title": ..., "body": ...}`` registers a question on the card's document;
    ``{"kind": "exit", "code": 1, "stderr": ...}`` ends at once with that status. A step with ``hold_until`` (a
    path) waits for that file to exist before it acts, so a scenario can stop the process while it works.
    """

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.script = self.folder / "fake_ai.py"
        self.plan = self.folder / "plan.json"
        self.log = self.folder / "invocations.jsonl"
        self.script.write_text(FAKE_CLI_SOURCE, encoding="utf-8")
        self.steps([{"kind": "exit", "code": 0}])

    @property
    def command(self) -> str:
        return " ".join(shlex.quote(part) for part in (sys.executable, str(self.script), str(self.plan), str(self.log)))

    def steps(self, steps: list[dict]) -> "FakeCli":
        self.plan.write_text(json.dumps({"steps": steps}), encoding="utf-8")
        return self

    @property
    def started(self) -> int:
        """How many times the server started the command (a killed one counts; it leaves no record)."""
        marks = Path(str(self.log) + ".started")
        return len(marks.read_text(encoding="utf-8").splitlines()) if marks.exists() else 0

    def invocations(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.fixture
def e2e_runtime():
    """A folder of this test for the server log and the fake CLI files; removed with everything in it."""
    folder = Path(tempfile.mkdtemp(prefix="flowgate-e2e-"))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def fake_cli(e2e_runtime) -> FakeCli:
    return FakeCli(e2e_runtime)


@pytest.fixture
def e2e_server(db_path, storage_root, e2e_runtime):
    """A not yet started ``ServerProcess`` over this test's database and storage; stopped at the end of the test."""
    server = ServerProcess(db_path, storage_root, e2e_runtime)
    try:
        yield server
    finally:
        server.stop()
