"""POST /system/ai-settings/test-provider: the launch probe of an editor form (CLI), what it skips and refuses.

The probe starts the form's command on this host (a small Python child here), feeds the prompt on stdin and
reports exit code, output tails and whether the command runs with permission confirmation switched off.
"""
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from flowgate.ai.invoke.engine.providers import api as provider_api  # noqa: F401  (loads the invoke engine first)
from flowgate.ai.providers import provider_probe
from testkit.fakes.temp_folders import no_default_temp  # noqa: F401 -- fixture

PROBE = "/api/v1/system/ai-settings/test-provider"
PROJECT_PROBE = "/api/v1/projects/{}/ai-settings/test-provider"
MISSING_PROGRAM = "flowgate-no-such-program-xyz"
# Stays alive until the probe's timeout ends it (the wait is an event, not a sleep).
HANG = "import threading\nthreading.Event().wait(120)\n"


def script(tmp_path, body, name="probe_cli.py"):
    """A shell command line that runs ``body`` with this interpreter; extra words become its argv."""
    path = tmp_path / name
    path.write_text(body)
    return f'"{sys.executable}" "{path}"'


def probe(client, **form):
    response = client.post(PROBE, json=form)
    assert response.status_code == 200, response.json()
    return response.json()


def test_command_that_exits_zero_and_answers_is_reported_ok(client, tmp_path, store):
    body = probe(client, kind="custom", cli_command=script(tmp_path, "import sys\nprint(sys.stdin.read().split()[-1])\n"))

    assert (body["status"], body["launched"], body["timed_out"], body["exit_code"]) == ("ok", True, False, 0)
    assert (body["ok"], body["exec_type"], body["kind"], body["permission_skip"]) == (True, "cli", "custom", False)
    assert isinstance(body["duration_ms"], int) and body["duration_ms"] >= 0
    assert body["os"] and body["shell"] and "exited 0" in body["message"]


@pytest.mark.parametrize("output", ["", "version 1.0"])
def test_exit_zero_without_the_default_challenge_answer_is_not_a_pass(client, tmp_path, store, output):
    command = script(tmp_path, f"print({output!r}, end='')\n")

    body = probe(client, kind="custom", cli_command=command)

    assert (body["status"], body["reason"], body["exit_code"], body["launched"]) == (
        "command_failed", "no_response", 0, True)
    assert body["stdout_tail"] == output


@pytest.mark.parametrize("prompt, fed", [(None, None), ("", None), ("ping", "ping")])
def test_prompt_is_fed_on_stdin_and_an_empty_one_falls_back_to_the_default(client, tmp_path, store, prompt, fed):
    command = script(tmp_path, "import sys\nsys.stdout.write('got:' + sys.stdin.read())\n")

    body = probe(client, kind="custom", cli_command=command, prompt=prompt)

    assert body["status"] == "ok", body
    if fed is None:
        assert re.fullmatch(r"got:Reply with exactly this text and nothing else: fg-probe-[0-9a-f]{12}",
                            body["stdout_tail"])
    else:
        assert body["stdout_tail"] == f"got:{fed}"


def test_prompt_is_fed_as_utf8_bytes(client, tmp_path, store):
    command = script(tmp_path, "import sys\nsys.stdout.write(sys.stdin.buffer.read().hex())\n")

    body = probe(client, kind="custom", cli_command=command, prompt="\u3042")

    assert body["stdout_tail"] == "e38182"


def test_command_that_exits_non_zero_is_a_failure_with_its_stderr_tail(client, tmp_path, store):
    command = script(tmp_path, "import sys\nsys.stderr.write('boom-detail')\nsys.exit(3)\n")

    body = probe(client, kind="custom", cli_command=command)

    assert (body["status"], body["reason"], body["launched"], body["timed_out"]) == ("command_failed", "command_failed",
                                                                                     False, False)
    assert body["exit_code"] == 3 and "boom-detail" in body["stderr_tail"] and "code 3" in body["message"]


def test_gemini_that_is_not_signed_in_needs_a_login(client, tmp_path, store):
    command = script(tmp_path, "import sys\nsys.exit(\"Error: not signed in; run 'antigravity login' to sign in\")\n")

    body = probe(client, kind="gemini", cli_command=command)

    assert (body["status"], body["reason"], body["exit_code"]) == ("login_required", "login_required", 1)


def test_command_that_does_not_exist_is_a_failure_not_an_error(client, store):
    body = probe(client, kind="custom", cli_command=MISSING_PROGRAM + " --flag")

    assert (body["status"], body["reason"], body["launched"]) == ("command_failed", "command_failed", False)
    assert body["exit_code"] not in (0, None) and body["stderr_tail"]


def test_output_is_cut_to_its_tail(client, tmp_path, store):
    command = script(tmp_path, "import sys\nsys.stdout.write('x' * 5000 + 'END')\n")

    body = probe(client, kind="custom", cli_command=command)

    assert len(body["stdout_tail"]) == provider_probe.OUTPUT_TAIL_CHARS and body["stdout_tail"].endswith("END")


def test_command_runs_in_a_throwaway_scratch_with_the_flowgate_environment(client, tmp_path, store, storage_root,
                                                                        monkeypatch, no_default_temp):
    monkeypatch.setenv("FLOWGATE_TOKEN", "server-secret")
    command = script(tmp_path, (
        "import json, os\n"
        "print(json.dumps({'cwd': os.getcwd(), 'scratch': os.environ.get('FLOWGATE_SCRATCH'),\n"
        "                  'token': os.environ.get('FLOWGATE_TOKEN'), 'os': os.environ.get('FLOWGATE_OS'),\n"
        "                  'shell': os.environ.get('FLOWGATE_SHELL'), 'api': os.environ.get('FLOWGATE_API_BASE'),\n"
        "                  'ceiling': os.environ.get('GIT_CEILING_DIRECTORIES')}))\n"))

    body = probe(client, kind="custom", cli_command=command, api_base_url=" https://flowgate.example.test/api ")

    seen = json.loads(body["stdout_tail"])
    assert Path(seen["cwd"]).resolve() == Path(seen["scratch"]).resolve()
    scratch = Path(seen["scratch"])
    assert scratch.name.startswith("probe-") and not scratch.exists()
    assert scratch.parent.parent == storage_root / "runtime" / "server" and Path(seen["ceiling"]) == scratch.parent.parent
    assert seen["token"] != "server-secret"
    assert (seen["os"], seen["shell"]) == (body["os"], body["shell"])
    assert seen["api"] == "https://flowgate.example.test/api"


def test_a_probe_folder_that_cannot_be_made_is_a_failed_command(client, tmp_path, store, storage_root, no_default_temp):
    (storage_root / "runtime").write_text("a file in the way")
    marker = tmp_path / "started.txt"

    body = probe(client, kind="custom", cli_command=script(tmp_path, f"open(r'{marker}', 'w')\n"))

    assert (body["status"], body["reason"], body["launched"]) == ("command_failed", "command_failed", False)
    assert body["stderr_tail"] and not marker.exists()


@pytest.mark.parametrize("extra", ["", " --skip-git-repo-check"])
def test_codex_command_is_probed_as_a_run_would_spawn_it(client, tmp_path, store, extra):
    command = script(tmp_path, "import sys\nprint(' '.join(sys.argv[1:]))\n") + extra

    body = probe(client, kind="codex", cli_command=command, prompt="probe")

    assert body["status"] == "ok" and body["stdout_tail"].split().count("--skip-git-repo-check") == 1


def test_gemini_prompt_travels_as_a_json_user_event(client, tmp_path, store):
    command = script(tmp_path, (
        "import json, sys\n"
        "print(sys.stdin.read().strip())\n"
        "print(json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': 'fine'}}))\n"))

    body = probe(client, kind="gemini", cli_command=command, prompt="hello")

    assert body["status"] == "ok"
    assert json.loads(body["stdout_tail"].splitlines()[0]) == {"event": "user", "message": {"content": "hello"}}


def test_gemini_error_result_fails_the_probe_even_when_the_process_exits_zero(client, tmp_path, store):
    command = script(tmp_path, (
        "import json\n"
        "print(json.dumps({'event': 'result', 'result': {'status': 'ERROR', 'error': 'agy-boom'}}))\n"))

    body = probe(client, kind="gemini", cli_command=command)

    assert (body["status"], body["exit_code"]) == ("command_failed", 1)
    assert "agy-boom" in body["stderr_tail"]


@pytest.mark.parametrize("form, reason", [
    ({"exec_type": "api", "kind": "openai"}, "not_cli"),
    ({"exec_type": "api", "kind": "openai", "provider_id": "   "}, "not_cli"),
    ({"exec_type": "bogus"}, "not_cli"),
    ({"kind": "claude", "cli_command": "  "}, "required_for_cli"),
    ({"kind": "claude"}, "required_for_cli"),
    ({}, "required_for_cli"),
    ({"kind": "claude", "cli_command": "claude -p -", "exec_location": "remote"}, "remote_cli_unsupported"),
])
def test_form_that_cannot_be_tried_is_skipped_with_its_reason(client, store, form, reason):
    body = probe(client, **form)

    assert (body["status"], body["reason"]) == ("skipped", reason)
    assert body["message"] and (body["ok"], body["launched"], body["permission_skip"]) == (True, False, False)
    assert (body["exit_code"], body["duration_ms"], body["stdout_tail"], body["stderr_tail"]) == (None, None, "", "")


def test_remote_cli_form_is_refused_and_nothing_is_started_here(client, tmp_path, store):
    marker = tmp_path / "started.txt"
    command = script(tmp_path, f"import pathlib\npathlib.Path(r'{marker}').write_text('x')\n")

    body = probe(client, kind="custom", cli_command=command, exec_location="remote")

    assert (body["status"], body["reason"]) == ("skipped", "remote_cli_unsupported")
    assert not marker.exists()


@pytest.mark.parametrize("kind, words, skipping", [
    ("claude", "--dangerously-skip-permissions -p -", True),
    ("claude", "--model m -p -", False),
    ("claude", "--dangerously-skip-permissions-extra -p -", False),
    ("codex", "exec --ask-for-approval never -", True),
    ("codex", "exec --ask-for-approval on-request -", False),
    ("copilot", "--allow-all --no-ask-user", True),
    ("copilot", "--no-ask-user --model m", False),
    ("custom", "--dangerously-skip-permissions", False),
])
def test_probe_states_whether_the_command_skips_permission_confirmation(client, store, kind, words, skipping):
    body = probe(client, kind=kind, cli_command=f"{MISSING_PROGRAM} {words}")

    assert body["status"] == "command_failed" and body["permission_skip"] is skipping


def test_a_command_that_keeps_running_is_launched_and_names_its_permission_mode(tmp_path, store):
    """Five probes that run into the timeout together, so the file waits for it once."""
    base = script(tmp_path, HANG)
    cases = {
        "claude asks": ("claude", "", False, True),
        "claude skips": ("claude", " --dangerously-skip-permissions", True, False),
        "copilot asks": ("copilot", " --no-ask-user", False, True),
        "copilot skips": ("copilot", " --allow-all --no-ask-user", True, False),
        "custom has no flag": ("custom", "", False, False),
    }
    with ThreadPoolExecutor(max_workers=len(cases)) as pool:
        futures = {name: pool.submit(provider_probe.probe_provider, {"kind": kind, "cli_command": base + extra})
                   for name, (kind, extra, _skip, _note) in cases.items()}
        results = {name: future.result(timeout=60) for name, future in futures.items()}

    for name, (_kind, _extra, skipping, note) in cases.items():
        result = results[name]
        assert (result["status"], result["launched"], result["timed_out"], result["exit_code"]) == (
            "launched", True, True, None), name
        assert result["permission_skip"] is skipping, name
        assert "still running" in result["message"], name
        assert ("permission-skip" in result["message"]) is note, name
        assert result["duration_ms"] >= (provider_probe.PROBE_TIMEOUT_SEC - 1) * 1000, name


@pytest.mark.parametrize("who, status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_system_probe_needs_the_system_settings_permission(api_client, request, tmp_path, store, who, status):
    marker = tmp_path / "started.txt"
    command = script(tmp_path, f"import pathlib\npathlib.Path(r'{marker}').write_text('x')\n")
    caller = api_client() if who == "anonymous" else api_client(request.getfixturevalue(who))

    response = caller.post(PROBE, json={"kind": "custom", "cli_command": command})

    assert response.status_code == status
    assert not marker.exists()


def test_project_probe_is_retired_and_launches_nothing(client, project, tmp_path):
    marker = tmp_path / "started.txt"
    command = script(tmp_path, f"import pathlib\npathlib.Path(r'{marker}').write_text('x')\n")

    response = client.post(PROJECT_PROBE.format(project["project_id"]),
                           json={"kind": "custom", "cli_command": command})

    assert response.status_code == 409 and "project_owned_ai_retired" in json.dumps(response.json())
    assert not marker.exists()
