"""Remote API wire: the curl Job a model call becomes and the HTTP answer read back from its output."""
import urllib.error

import pytest

from flowgate.ai.invoke.engine import runtime as rt
from flowgate.ai.invoke.engine.providers import api as provider_api, remote_api

KEY = "sk-test-remote-api-secret"
BASE = "https://api.example.test/v1"
NONCE = "nn"


def result(status, body="", exit_code=0, stderr="", job_status=None):
    """A finished curl Job as the queue hands it back."""
    mark = f"\n__FLOWGATE_HTTP_STATUS_{NONCE}__{status:03d}\n" if status is not None else ""
    return {"status": job_status or ("DONE" if exit_code == 0 else "FAILED"), "stdout": body + mark,
            "stderr": stderr, "child_exit_code": exit_code}


@pytest.mark.parametrize("agent_os, program", [
    ("Windows", "curl.exe"), ("windows_nt", "curl.exe"), (" WIN32 ", "curl.exe"),
    ("linux", "curl"), ("darwin", "curl"), ("", "curl"), (None, "curl"),
])
def test_curl_command_uses_curl_exe_on_windows_and_never_carries_the_key(agent_os, program):
    assert remote_api.curl_command(agent_os) == f"{program} -q -K -"


def test_curl_config_quotes_every_value_and_ends_with_the_status_marker():
    body = {"model": "m", "messages": [{"role": "user", "content": 'say "hi"\\ now\nplease \ud55c\uad6d\uc5b4'}]}

    config = remote_api.curl_config(BASE + "/chat/completions", {"Authorization": f"Bearer {KEY}"}, body, 45, "abc123")

    lines = config.splitlines()
    assert lines[0] == f'url = "{BASE}/chat/completions"'
    assert 'request = "POST"' in lines and "globoff" in lines and "max-time = 45" in lines
    # The connection is bounded by the same limit, never by a shorter fixed one.
    assert "connect-timeout = 45" in lines
    long_call = remote_api.curl_config(BASE, {}, {}, 7200, "n").splitlines()
    assert "max-time = 7200" in long_call and "connect-timeout = 7200" in long_call
    assert f'header = "Authorization: Bearer {KEY}"' in lines
    data = next(line for line in lines if line.startswith("data-binary = "))
    # JSON is ASCII-escaped, then config-escaped: quotes and backslashes doubled, no raw newline.
    assert data.startswith('data-binary = "{') and data.endswith('}"')
    assert '\\"model\\"' in data and "\\\\n" in data and "\\\\uc548" not in data
    assert all(ord(char) < 128 for char in config)
    assert lines[-1] == 'write-out = "\\n__FLOWGATE_HTTP_STATUS_abc123__%{http_code}\\n"'


@pytest.mark.parametrize("stdout, expected", [
    ("body with __FLOWGATE_HTTP_STATUS_n1__999 inside\n__FLOWGATE_HTTP_STATUS_n1__201\n",
     (201, "body with __FLOWGATE_HTTP_STATUS_n1__999 inside")),
    ("\n__FLOWGATE_HTTP_STATUS_n1__000\n", (None, "")),
    ("no marker", (None, "no marker")),
    ('{"a": 1}\r\n__FLOWGATE_HTTP_STATUS_n1__200\n', (200, '{"a": 1}')),
])
def test_parse_output_reads_the_last_marker_only(stdout, expected):
    assert remote_api.parse_output(stdout, "n1") == expected


def test_http_answer_of_a_2xx_json_body_is_the_parsed_body():
    assert remote_api.http_answer(BASE, result(200, '{"a": 1}'), NONCE) == {"a": 1}


def test_http_answer_of_a_2xx_page_that_is_not_json_is_a_value_error():
    with pytest.raises(ValueError):
        remote_api.http_answer(BASE, result(200, "<html>proxy</html>"), NONCE)


@pytest.mark.parametrize("status, body, cause", [
    (401, '{"error":"bad key"}', rt.PROBE_AUTH_FAILED),
    (404, '{"error":{"code":"model_not_found"}}', rt.PROBE_MODEL_NOT_FOUND),
    (404, "<html>nope</html>", rt.PROBE_ENDPOINT_NOT_FOUND),
    (429, "{}", rt.PROBE_RATE_LIMITED),
])
def test_http_error_status_keeps_the_connection_test_cause(status, body, cause):
    with pytest.raises(urllib.error.HTTPError) as raised:
        remote_api.http_answer(BASE, result(status, body), NONCE)

    assert raised.value.code == status
    assert provider_api.classify_http_error(raised.value) == cause


@pytest.mark.parametrize("answer", [
    result(None, exit_code=28),
    result(200, "{}", job_status="TIMED_OUT"),
])
def test_http_answer_of_a_curl_timeout_is_a_timeout(answer):
    with pytest.raises(TimeoutError):
        remote_api.http_answer(BASE, answer, NONCE)


@pytest.mark.parametrize("exit_code, stderr", [
    (127, "sh: curl: not found"),
    (9009, ""),
    (1, "'curl.exe' is not recognized as an internal or external command"),
])
def test_http_answer_without_curl_on_the_agent_is_a_curl_missing_error(exit_code, stderr):
    with pytest.raises(remote_api.RemoteApiError) as raised:
        remote_api.http_answer(BASE, result(None, exit_code=exit_code, stderr=stderr), NONCE)

    assert raised.value.code == remote_api.CURL_MISSING


def test_http_answer_without_a_response_hides_the_key_from_the_failure_text():
    answer = result(None, exit_code=6, stderr=f"curl: (6) Could not resolve host {KEY}")

    with pytest.raises(urllib.error.URLError) as raised:
        remote_api.http_answer(BASE, answer, NONCE, (KEY, f"Bearer {KEY}"))

    assert KEY not in str(raised.value) and "Could not resolve host" in str(raised.value)
