"""CLI command normalization: per-kind flags a run cannot work without, and the connection test that uses them.

The connection test of the AI settings screen launches the normalized command through the shell, so
``echo`` stands in for the CLI with an explicit probe prompt: its output is exactly the command line
the test would have run. The default challenge-response handshake is covered by test_provider_probe.
"""
import pytest

from flowgate.account.settings.ai import service as ai_settings_service
from flowgate.ai.roles import model_evidence

SKIP_GIT = "--skip-git-repo-check"
PROBE = "/api/v1/system/ai-settings/test-provider"
CODEX_STORED = (
    "codex --ask-for-approval never --sandbox workspace-write exec "
    "-c sandbox_workspace_write.network_access=true --json --model gpt-5.6-sol -"
)
GEMINI = (
    "agy --output-format stream-json --dangerously-skip-permissions "
    "--model gemini-3.8-flash-medium --print-timeout 30m"
)


def test_codex_command_gets_the_git_check_flag_at_the_end():
    normalized = ai_settings_service.normalize_cli_command("codex", CODEX_STORED)

    assert normalized == f"{CODEX_STORED} {SKIP_GIT}"


@pytest.mark.parametrize("stored", [
    f"codex exec {SKIP_GIT} --json -",
    f"codex exec --json - {SKIP_GIT}",
    f"  codex exec {SKIP_GIT}  ",
])
def test_codex_command_with_the_flag_is_not_changed(stored):
    assert ai_settings_service.normalize_cli_command("codex", stored) == stored.strip()


@pytest.mark.parametrize("kind", ["claude", "copilot", "custom", "", None])
def test_other_kinds_are_untouched(kind):
    assert ai_settings_service.normalize_cli_command(kind, "some-cli --flag -") == "some-cli --flag -"


@pytest.mark.parametrize("kind", ["codex", "claude", "gemini", None])
@pytest.mark.parametrize("blank", ["   ", "", None])
def test_blank_command_stays_blank(kind, blank):
    # The connection test reports "enter a command" for this; normalization must not invent one.
    assert ai_settings_service.normalize_cli_command(kind, blank) == ""


@pytest.mark.parametrize("stored, expected", [
    (GEMINI, GEMINI + " --input-format stream-json"),
    ("agy --model m", "agy --model m --input-format stream-json --output-format stream-json"),
    ("agy --input-format=stream-json", "agy --input-format=stream-json --output-format stream-json"),
    (GEMINI + " --input-format stream-json", GEMINI + " --input-format stream-json"),
])
def test_gemini_command_gets_the_missing_stream_flags_once(stored, expected):
    normalized = ai_settings_service.normalize_cli_command("gemini", stored)

    assert normalized == expected
    assert ai_settings_service.normalize_cli_command("gemini", normalized) == normalized


@pytest.mark.parametrize("host_os", ["posix", "nt"])
def test_catalog_examples_carry_the_required_flags(host_os):
    examples = ai_settings_service.get_catalog()["cli_examples"]

    assert SKIP_GIT in examples["codex"][host_os]
    assert "--model" in examples["claude"][host_os]
    # Permission confirmation stays on unless the operator opts out.
    assert "--dangerously-skip-permissions" not in examples["claude"][host_os]


def test_catalog_examples_are_already_normalized():
    # Otherwise a freshly pasted example would still be rewritten at spawn time.
    examples = ai_settings_service.get_catalog()["cli_examples"]

    for kind, per_os in examples.items():
        for example in per_os.values():
            assert ai_settings_service.normalize_cli_command(kind, example) == example


def test_gemini_permission_skip_toggles_in_place():
    assert ai_settings_service.has_permission_skip("gemini", GEMINI)

    safe = ai_settings_service.set_permission_skip("gemini", GEMINI, False)
    opted_in = ai_settings_service.set_permission_skip("gemini", safe, True)

    assert not ai_settings_service.has_permission_skip("gemini", safe)
    assert "--dangerously-skip-permissions" not in safe
    assert ai_settings_service.has_permission_skip("gemini", opted_in)


@pytest.mark.parametrize("shell_kind", ["posix_sh", "windows_cmd", "remote_agent"])
def test_gemini_command_names_its_requested_model(shell_kind):
    provider = {"kind": "gemini", "exec_type": "cli", "cli_command": GEMINI}

    requested = model_evidence.requested(provider, shell_kind=shell_kind)

    assert requested["value"] == "gemini-3.8-flash-medium"
    assert model_evidence.capability(provider, requested) == "cli_request_only"


def test_connection_test_runs_the_normalized_codex_command(client):
    response = client.post(PROBE, json={"exec_type": "cli", "kind": "codex",
                                        "cli_command": "echo codex exec --json --model gpt-5.6-sol -", "prompt": "probe"})

    body = response.json()
    assert response.status_code == 200 and body["status"] == "ok" and body["exit_code"] == 0
    assert body["stdout_tail"].strip() == f"codex exec --json --model gpt-5.6-sol - {SKIP_GIT}"


def test_connection_test_does_not_repeat_a_flag_the_command_has(client):
    response = client.post(PROBE, json={"exec_type": "cli", "kind": "codex",
                                        "cli_command": f"echo codex exec {SKIP_GIT} --json -", "prompt": "probe"})

    assert response.json()["status"] == "ok" and response.json()["stdout_tail"].count(SKIP_GIT) == 1


@pytest.mark.parametrize("kind", ["copilot", "claude", "custom", ""])
def test_connection_test_leaves_other_kinds_alone(client, kind):
    response = client.post(PROBE, json={"exec_type": "cli", "kind": kind, "cli_command": "echo some-cli -p -", "prompt": "probe"})

    body = response.json()
    assert body["status"] == "ok" and body["stdout_tail"].strip() == "some-cli -p -"


def test_connection_test_with_a_blank_command_asks_for_one(client):
    response = client.post(PROBE, json={"exec_type": "cli", "kind": "codex", "cli_command": "  "})

    body = response.json()
    assert response.status_code == 200
    assert (body["status"], body["reason"], body["launched"]) == ("skipped", "required_for_cli", False)


def test_connection_test_of_a_remote_cli_form_launches_nothing(client):
    response = client.post(PROBE, json={"exec_type": "cli", "kind": "claude", "cli_command": "echo secret-flag-0129",
                                        "exec_location": "remote"})

    body = response.json()
    assert (body["status"], body["reason"], body["launched"]) == ("skipped", "remote_cli_unsupported", False)
    assert body["stdout_tail"] == "" and "secret-flag-0129" not in str(body)
