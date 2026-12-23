"""The terminal holder as a real process: shells that outlive their connection and the process that opened them."""
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client
from pathlib import Path

import pytest

from flowgate.workspace.terminal import holder as holder_module
from flowgate.workspace.terminal import pty as terminal_pty
from flowgate.workspace.terminal.holder_client import HolderClient, HolderError
from testkit import wait

SERVER = Path(__file__).resolve().parents[3]
WAIT = 20
POSIX = os.name != "nt"
# Runs each line it is given: the same "shell" on every system. What a test looks for is always computed,
# so the echo of the typed line never matches.
SHELL = "import os, subprocess, sys, time\nprint('ready', os.getpid(), flush=True)\nfor line in sys.stdin:\n    exec(line)\n"
OPEN_AND_LEAVE = """
import sys
from flowgate.workspace.terminal import pty
from flowgate.workspace.terminal.holder_client import HolderClient
shell = HolderClient(sys.argv[1]).open(session_id="left", user_id="u", flow_id="f", project_id="p", cwd=sys.argv[2],
                                       argv=[sys.executable, "-u", sys.argv[3]], env=pty.shell_env(), cols=80, rows=24)
print(shell["pid"])
"""


class Terminal:
    """One storage folder with its holder, and a scripted shell to open in it."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.storage = folder / "storage"
        self.script = folder / "shell.py"
        self.script.write_text(SHELL, encoding="utf-8")
        self.client = HolderClient(self.storage)

    def open(self, session_id="one", **changes):
        given = {"user_id": "u1", "flow_id": "f1", "project_id": "p1", "cwd": str(self.folder), "cols": 100, "rows": 30,
                 "argv": [sys.executable, "-u", str(self.script)], "env": terminal_pty.shell_env()}
        return self.client.open(session_id=session_id, **{**given, **changes})

    def attached(self, session_id="one"):
        return next(shell["attached"] for shell in self.client.shells() if shell["session_id"] == session_id)

    def raw(self, key: bytes):
        """A connection without the client."""
        with self.client.files.address() as address:
            return Client(address, family=self.client.files.family, authkey=key)

    def answers(self) -> bool:
        try:
            self.raw(self.client.files.key.read_bytes()).close()
        except (OSError, EOFError):
            return False
        return True


@pytest.fixture
def terminal_holder(tmp_path):
    started = Terminal(tmp_path)
    try:
        yield started
    finally:
        started.client.stop_holder()


def read_until(attachment, text: str) -> str:
    """The output up to the first match of the pattern ``text``. Never pauses: a slow reader is cut off."""
    seen, end, deadline = [], "", time.monotonic() + WAIT
    while time.monotonic() < deadline:
        frame = attachment.read(timeout=0.2)
        if frame is None:
            continue
        assert frame["type"] in ("replay", "output"), frame
        seen.append(frame["data"])
        end = end[-200:] + frame["data"]
        if re.search(text, end):
            return "".join(seen)
    raise AssertionError(f"{text!r} did not arrive")


def last_frame(attachment) -> dict:
    """The frame that ends the attachment, past any output before it."""
    def ended():
        frame = attachment.read(timeout=0.2)
        return frame if frame is not None and frame["type"] not in ("replay", "output") else None

    return wait.until(ended, timeout=WAIT, message="the attachment did not end")


# -- staying alive -----------------------------------------------------------------------------


def test_shell_goes_on_without_a_connection_and_gives_the_missed_output(terminal_holder):
    opened = terminal_holder.open()
    go = terminal_holder.folder / "go"
    first = terminal_holder.client.attach("one")
    read_until(first, "ready")
    first.write(f"while not os.path.exists({str(go)!r}): time.sleep(0.02)\n")
    first.write("print('missed', 6 * 7)\n")
    first.detach()
    wait.until(lambda: not terminal_holder.attached(), timeout=WAIT)
    go.touch()

    second = terminal_holder.client.attach("one")
    read_until(second, "missed 42")
    second.write("print('same', os.getpid() * 1)\n")

    pid = int(re.search(r"same (\d+)", read_until(second, r"same \d+\D")).group(1))
    assert [shell["pid"] for shell in terminal_holder.client.shells()] == [opened["pid"]]
    assert pid == opened["pid"]


def test_shell_outlives_the_process_that_opened_it(terminal_holder):
    opener = subprocess.run(
        [sys.executable, "-c", OPEN_AND_LEAVE, str(terminal_holder.storage), str(terminal_holder.folder),
         str(terminal_holder.script)], cwd=SERVER, capture_output=True, text=True, timeout=60)

    assert opener.returncode == 0, opener.stderr
    assert [shell["pid"] for shell in terminal_holder.client.shells()] == [int(opener.stdout)]
    attachment = terminal_holder.client.attach("left")
    attachment.write("print('alive', 6 * 7)\n")
    read_until(attachment, "alive 42")


def test_list_says_who_where_and_whether_something_runs(terminal_holder):
    terminal_holder.open()
    attachment = terminal_holder.client.attach("one")
    read_until(attachment, "ready")

    shell, = terminal_holder.client.shells()
    assert {key: shell[key] for key in ("session_id", "user_id", "flow_id", "project_id", "cwd", "cols", "rows")} == {
        "session_id": "one", "user_id": "u1", "flow_id": "f1", "project_id": "p1", "cwd": str(terminal_holder.folder),
        "cols": 100, "rows": 30}
    assert shell["attached"] and not shell["running"] and shell["last_used_at"] >= shell["started_at"]

    attachment.resize(70, 20)
    attachment.write("child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n")
    wait.until(lambda: terminal_holder.client.shells()[0]["running"], timeout=WAIT)
    shell, = terminal_holder.client.shells()
    assert (shell["cols"], shell["rows"]) == (70, 20) and shell["last_input_at"]


# -- attaching ---------------------------------------------------------------------------------


def test_new_connection_takes_the_shell_and_the_earlier_one_is_told(terminal_holder):
    terminal_holder.open()
    first = terminal_holder.client.attach("one")
    read_until(first, "ready")

    second = terminal_holder.client.attach("one")

    assert last_frame(first) == {"type": "moved"}
    assert first.over and first.read(timeout=0) is None
    second.write("print('mine', 6 * 7)\n")
    read_until(second, "mine 42")


def test_first_frame_is_all_the_recent_output_once_also_when_there_is_none(terminal_holder):
    terminal_holder.open(argv=[sys.executable, "-c", "input(); print('line', 6 * 7); input()"])
    first = terminal_holder.client.attach("one")
    assert first.read(timeout=WAIT) == {"type": "replay", "data": ""}
    first.write("\n")
    new = ""
    while "line 42" not in new:
        frame = first.read(timeout=WAIT)
        assert frame["type"] == "output"
        new += frame["data"]

    second = terminal_holder.client.attach("one")

    replay = second.read(timeout=WAIT)
    assert replay["type"] == "replay" and "line 42" in replay["data"]
    assert second.read(timeout=0.3) is None


def test_recent_output_stays_within_its_limit_and_starts_at_a_line():
    recent, whole = holder_module.RecentOutput(limit=100), "".join(f"line {n}\r\n" for n in range(300))
    for at in range(0, len(whole), 7):
        recent.append(whole[at:at + 7])
        written, kept = whole[:at + 7], recent.text()
        assert 0 < len(kept) <= 100 and written.endswith(kept)
        assert kept == written or written[:-len(kept)].endswith("\n")


@pytest.mark.parametrize("after, kept", [
    ("", "x" * 200_000), ("\n", "x" * 199_999 + "\n"), ("\nnext line", "next line")])
def test_recent_output_starts_inside_a_line_only_when_no_other_line_follows(after, kept):
    recent = holder_module.RecentOutput(limit=200_000)
    for _ in range(5):
        recent.append("x" * 50_000)
    recent.append(after)

    assert recent.text() == kept


def test_recent_output_is_cut_at_a_line_and_joins_the_new_output_without_a_gap(terminal_holder):
    terminal_holder.open()
    first = terminal_holder.client.attach("one")
    read_until(first, "ready")
    first.write("for n in range(150000): print('%07d' % n)\n")
    read_until(first, "0060000")
    first.detach()

    middle = read_until(terminal_holder.client.attach("one"), "0149999")
    recent = read_until(terminal_holder.client.attach("one"), "0149999")

    assert len(recent) <= holder_module.RECENT_LIMIT
    assert re.match(r"\d{7}\r?\n", recent)
    for text in (middle, recent):
        numbers = [int(number) for number in re.findall(r"^(\d{7})\r?$", text, re.MULTILINE)]
        assert numbers == list(range(numbers[0], 150000))


def test_receiver_that_does_not_read_is_cut_off_and_the_shell_goes_on(terminal_holder):
    terminal_holder.open()
    stuck = terminal_holder.client.attach("one")
    stuck.write("for n in range(250000): print('%07d' % n)\n")

    wait.until(lambda: not terminal_holder.attached(), timeout=WAIT)

    assert last_frame(stuck) == {"type": "lost"}
    read_until(terminal_holder.client.attach("one"), "0249999")


def test_attaching_to_an_unknown_session_is_refused(terminal_holder):
    with pytest.raises(HolderError) as refused:
        terminal_holder.client.attach("nobody")

    assert refused.value.code == "not_found"


# -- ending ------------------------------------------------------------------------------------


def test_close_ends_the_shell_with_everything_below_it(terminal_holder):
    terminal_holder.open()
    beat = terminal_holder.folder / "beat"
    beat.touch()
    attachment = terminal_holder.client.attach("one")
    child = f"import time\nwhile True:\n    open({str(beat)!r}, 'a').write('x')\n    time.sleep(0.02)"
    attachment.write(f"child = subprocess.Popen([sys.executable, '-c', {child!r}])\n")
    wait.until(lambda: beat.stat().st_size > 0, timeout=WAIT)

    record = terminal_holder.client.close("one")

    assert record["reason"] == "closed"
    size = beat.stat().st_size
    wait.never(lambda: beat.stat().st_size != size, duration=0.5)
    assert last_frame(attachment)["reason"] == "closed"
    assert terminal_holder.client.shells() == [] and terminal_holder.client.close("one") is None


def test_shell_that_exits_alone_is_reported_until_it_is_acknowledged(terminal_holder):
    terminal_holder.open()
    attachment = terminal_holder.client.attach("one")
    attachment.write("sys.exit(7)\n")
    assert last_frame(attachment) == {"type": "exit", "reason": "shell_exit", "code": 7}

    terminal_holder.client.stop_holder()        # the record survives the holder
    record, = terminal_holder.client.ended()
    assert (record["session_id"], record["reason"], record["exit_code"]) == ("one", "shell_exit", 7)
    terminal_holder.client.acknowledge(["one"])

    assert terminal_holder.client.ended() == []
    assert terminal_holder.client.end_record("one")["reason"] == "shell_exit"
    assert terminal_holder.client.end_record("nobody") is None


@pytest.mark.skipif(not POSIX, reason="SIGHUP")
def test_shell_that_exits_is_over_although_a_background_program_keeps_its_terminal_open(terminal_holder):
    terminal_holder.open()
    beat = terminal_holder.folder / "beat"
    beat.touch()
    attachment = terminal_holder.client.attach("one")
    child = ("import signal, time\nsignal.signal(signal.SIGHUP, signal.SIG_IGN)\n"
             f"while True:\n    open({str(beat)!r}, 'a').write('x')\n    time.sleep(0.02)")
    attachment.write(f"child = subprocess.Popen([sys.executable, '-c', {child!r}])\n")
    wait.until(lambda: beat.stat().st_size > 0, timeout=WAIT)

    attachment.write("sys.exit(7)\n")

    assert last_frame(attachment) == {"type": "exit", "reason": "shell_exit", "code": 7}
    assert terminal_holder.client.shells() == []
    assert terminal_holder.client.end_record("one")["reason"] == "shell_exit"
    size = beat.stat().st_size
    wait.never(lambda: beat.stat().st_size != size, duration=0.5)


@pytest.mark.parametrize("rebooted, reason", [(False, "error"), (True, "reboot")])
def test_shells_of_a_holder_that_is_gone_are_recorded_by_the_next_one(terminal_holder, rebooted, reason):
    terminal_holder.open()
    terminal_holder.client.stop_holder()
    state = json.loads(terminal_holder.client.files.state.read_text(encoding="utf-8"))
    assert [shell["session_id"] for shell in state["live"]] == ["one"]
    if rebooted:
        state["boot"] = "id:another" if state["boot"].startswith("id:") else "time:1"
        terminal_holder.client.files.state.write_text(json.dumps(state), encoding="utf-8")

    assert [(record["session_id"], record["reason"]) for record in terminal_holder.client.ended()] == [("one", reason)]
    assert terminal_holder.client.shells() == []


def test_shell_that_cannot_start_reports_the_reason(terminal_holder):
    with pytest.raises(terminal_pty.PtyError, match="shell start failed"):
        terminal_holder.open(cwd=str(terminal_holder.folder / "missing"))

    assert terminal_holder.client.shells() == [] and terminal_holder.client.ended() == []


# -- the holder itself -------------------------------------------------------------------------


def test_holder_without_a_shell_ends_itself_but_not_while_one_lives(terminal_holder):
    terminal_holder.client.idle_exit = 0.5
    terminal_holder.open()
    wait.never(lambda: not terminal_holder.answers(), duration=1.5, interval=0.1)

    terminal_holder.client.close("one")

    wait.until(lambda: not terminal_holder.answers(), timeout=WAIT, interval=0.1)


def test_threads_that_find_no_holder_end_up_with_the_same_one(terminal_holder):
    names = ["a", "b", "c", "d"]
    with ThreadPoolExecutor(len(names)) as pool:
        opened = {shell["session_id"]: shell["pid"] for shell in pool.map(terminal_holder.open, names)}

    assert {shell["session_id"]: shell["pid"] for shell in terminal_holder.client.shells()} == opened
    assert sorted(opened) == names


def test_second_holder_of_a_storage_folder_ends_at_once(terminal_holder):
    pid = terminal_holder.client.connect()

    second = subprocess.run([sys.executable, "-m", "flowgate.workspace.terminal.holder", "--storage",
                             str(terminal_holder.storage)], cwd=SERVER, capture_output=True, text=True, timeout=30)

    assert second.returncode == 0, second.stderr
    assert terminal_holder.client.connect() == pid


def test_wrong_key_is_refused_and_the_holder_goes_on(terminal_holder):
    pid = terminal_holder.client.connect()

    with pytest.raises(AuthenticationError):
        terminal_holder.raw(b"not the key")

    assert terminal_holder.client.connect() == pid


def test_other_protocol_version_can_only_ask_for_the_end(terminal_holder):
    pid = terminal_holder.client.connect()
    conn = terminal_holder.raw(terminal_holder.client.files.key.read_bytes())
    conn.send_bytes(json.dumps({"op": "hello", "protocol": holder_module.PROTOCOL + 1}).encode())
    assert json.loads(conn.recv_bytes())["protocol"] == holder_module.PROTOCOL
    conn.send_bytes(b'{"op": "list"}')
    assert json.loads(conn.recv_bytes())["error"] == "protocol"

    conn = terminal_holder.raw(terminal_holder.client.files.key.read_bytes())
    conn.send_bytes(json.dumps({"op": "hello", "protocol": holder_module.PROTOCOL + 1}).encode())
    conn.recv_bytes()
    conn.send_bytes(b'{"op": "shutdown"}')

    wait.until(lambda: not terminal_holder.answers(), timeout=WAIT, interval=0.1)
    assert terminal_holder.client.connect() != pid


@pytest.mark.skipif(not POSIX, reason="file modes and /proc")
def test_files_are_private_and_hold_no_output_and_the_holder_gets_no_server_secret(terminal_holder):
    pid = terminal_holder.client.connect()
    terminal_holder.open()
    attachment = terminal_holder.client.attach("one")
    attachment.write("print('output-%d' % 42)\n")
    read_until(attachment, "output-42")
    terminal_holder.client.close("one")

    files = terminal_holder.client.files
    assert files.folder.stat().st_mode & 0o777 == 0o700
    assert {path.name: path.stat().st_mode & 0o777 for path in (files.key, files.state)} == {
        "authkey": 0o600, "state.json": 0o600}
    assert "output-" not in files.state.read_text(encoding="utf-8")
    environment = Path(f"/proc/{pid}/environ")
    if environment.exists():
        assert "SECRET_KEY" in os.environ and b"SECRET_KEY=" not in environment.read_bytes()
