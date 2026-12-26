"""The CLI wire of a connection probe: one prompt through a real child process on the product CLI boundary.

``probe_cli_completion`` is what a connection test and AI evaluation send one prompt through. The command is a
small Python child; its scratch lives in the test's storage folder and is gone when the probe ends.
"""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

from flowgate.ai.invoke.engine import runtime as probe
from flowgate.ai.invoke.engine.providers import cli as provider_cli
from testkit import wait

HANG = "import threading\nthreading.Event().wait(120)\n"


def script(tmp_path, body):
    path = tmp_path / "provider.py"
    path.write_text(body)
    return f'"{sys.executable}" "{path}"'


@pytest.fixture
def ask(project):
    def run(command, **over):
        args = dict(project_id=project["project_id"], kind="custom", command=command, prompt="ping", timeout=20,
                    handle=probe.ProbeHandle())
        args.update(over)
        return provider_cli.probe_cli_completion(**args)
    return run


@pytest.fixture
def leftovers(storage_root):
    """Names of the scratch folders still on disk."""
    return lambda: sorted(path.name for path in Path(storage_root).rglob("aiv2_*"))


def test_prompt_goes_through_stdin_and_stdout_is_the_answer(tmp_path, ask, leftovers):
    outcome = ask(script(tmp_path, "import sys\nprint('echo:' + sys.stdin.read())\n"))

    assert outcome.kind == probe.PROBE_OK and "echo:ping" in outcome.text
    assert leftovers() == []


def test_child_does_not_inherit_the_flowgate_token(tmp_path, ask, monkeypatch):
    monkeypatch.setenv("FLOWGATE_TOKEN", "must-not-leak")

    outcome = ask(script(tmp_path, "import os\nprint('token=' + repr(os.environ.get('FLOWGATE_TOKEN')))\n"))

    assert outcome.kind == probe.PROBE_OK and "must-not-leak" not in outcome.text


def test_child_runs_in_a_managed_scratch_that_is_deleted_afterwards(tmp_path, ask, leftovers):
    outcome = ask(script(tmp_path, (
        "import json, os\n"
        "print(json.dumps({'cwd': os.getcwd(), 'scratch': os.environ.get('FLOWGATE_SCRATCH'),\n"
        "                  'tmp': os.environ.get('TMP')}))\n")))

    seen = json.loads(outcome.text)
    cwd = Path(seen["cwd"]).resolve()
    assert outcome.kind == probe.PROBE_OK and cwd.name.startswith("aiv2_")
    assert Path(seen["scratch"]).resolve() == cwd and Path(seen["tmp"]).resolve().is_relative_to(cwd)
    assert leftovers() == []


def test_answer_longer_than_a_run_last_message_is_returned_whole(tmp_path, ask):
    answer = json.dumps({"instruction": "x", "files": [{"path": "a.txt", "content": "\uac00" * probe.LAST_MESSAGE_MAX_BYTES}]},
                        ensure_ascii=False)
    reply = tmp_path / "reply.json"
    reply.write_bytes(answer.encode("utf-8"))
    command = script(tmp_path, (
        "import sys\n"
        "sys.stdin.read()\n"
        f"sys.stdout.buffer.write(open(r'{reply}', 'rb').read())\n"))

    outcome = ask(command, kind="claude")

    assert outcome.kind == probe.PROBE_OK and outcome.text == answer


def test_codex_command_gets_the_flags_a_run_would_give_it(tmp_path, ask):
    command = script(tmp_path, (
        "import pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "assert '--skip-git-repo-check' in args, args\n"
        "pathlib.Path(args[args.index('--output-last-message') + 1]).write_text('answer-from-file')\n"
        "print('stdout noise')\n"))

    outcome = ask(command, kind="codex")

    assert outcome.kind == probe.PROBE_OK and outcome.text == "answer-from-file"


@pytest.mark.parametrize("kind", ["custom", "copilot"])
def test_title_request_reads_the_whole_output_where_the_last_message_is_only_a_block(tmp_path, ask, kind):
    command = script(tmp_path, "print('title line\\n\\nstatus line')\n")

    assert ask(command, kind=kind).text == "status line"
    assert ask(command, kind=kind, title_output=True).text == "title line\n\nstatus line"


@pytest.mark.parametrize("kind, body", [
    ("codex", "import pathlib, sys\nargs = sys.argv[1:]\n"
              "pathlib.Path(args[args.index('--output-last-message') + 1]).write_text('answer')\n"),
    ("copilot", "import json\nprint(json.dumps({'type': 'assistant.message', 'data': {'content': 'answer'}}))\n"),
    ("gemini", "import json\n"
               "print(json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': 'answer'}}))\n"),
])
def test_title_request_reads_the_answer_alone_where_the_kind_marks_it(tmp_path, ask, kind, body):
    outcome = ask(script(tmp_path, body + "print('status line')\n"), kind=kind, title_output=True)

    assert outcome.kind == probe.PROBE_OK and outcome.text == "answer"


@pytest.mark.parametrize("command", [None, "", "   "])
def test_empty_command_is_a_launch_failure_and_leaves_no_scratch(ask, leftovers, command):
    assert ask(command).kind == probe.PROBE_LAUNCH_FAILED
    assert leftovers() == []


def test_non_zero_exit_is_an_execution_failure(tmp_path, ask, leftovers):
    assert ask(script(tmp_path, "import sys\nsys.exit(3)\n")).kind == probe.PROBE_EXECUTION_FAILED
    assert leftovers() == []


def test_gemini_error_result_is_an_execution_failure_even_on_exit_zero(tmp_path, ask):
    command = script(tmp_path, (
        "import json\n"
        "print(json.dumps({'event': 'result', 'result': {'status': 'ERROR', 'error': 'agy-boom'}}))\n"))

    assert ask(command, kind="gemini").kind == probe.PROBE_EXECUTION_FAILED


def test_command_that_outlives_the_limit_is_killed_and_reported_as_a_timeout(tmp_path, ask, leftovers):
    started = time.monotonic()

    assert ask(script(tmp_path, HANG), timeout=1).kind == probe.PROBE_TIMEOUT
    assert time.monotonic() - started < 20 and leftovers() == []


def test_handle_cancelled_before_the_call_reports_cancelled(tmp_path, ask):
    handle = probe.ProbeHandle()
    handle.cancel()

    assert ask(script(tmp_path, HANG), handle=handle).kind == probe.PROBE_CANCELLED


def test_cancel_in_flight_kills_the_child_and_removes_the_scratch(tmp_path, ask, leftovers):
    beat = tmp_path / "beat.txt"
    command = script(tmp_path, (
        "import threading\n"
        "pause = threading.Event()\n"
        "while True:\n"
        f"    with open(r'{beat}', 'a') as out:\n"
        "        out.write('x\\n')\n"
        "    pause.wait(0.1)\n"))
    handle, result = probe.ProbeHandle(), []
    worker = threading.Thread(target=lambda: result.append(ask(command, handle=handle, timeout=60)))
    worker.start()
    try:
        wait.until(lambda: beat.exists() and beat.stat().st_size > 0, timeout=15, message="the child never started")
        handle.cancel()
        worker.join(15)
        assert not worker.is_alive(), "cancel left the CLI process running"
        assert result[0].kind == probe.PROBE_CANCELLED
        size = beat.stat().st_size
        wait.never(lambda: beat.stat().st_size != size, duration=0.6)
        assert leftovers() == []
    finally:
        handle.cancel()
        worker.join(15)
