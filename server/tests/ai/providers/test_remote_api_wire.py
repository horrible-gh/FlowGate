"""Remote API wire: the curl Job a model call becomes and the HTTP answer read back from its output."""
import json
import urllib.error
from types import SimpleNamespace

import pytest

from flowgate.ai.invoke.engine import runtime as rt
from flowgate.ai.invoke.engine.providers import api as provider_api, remote as provider_remote, remote_api
from flowgate.infra.db import dialect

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


def test_curl_config_can_carry_the_body_behind_its_last_line():
    body = {"model": "m", "messages": [{"role": "user", "content": 'say "hi"\nplease \ud55c\uad6d\uc5b4'}]}

    config = remote_api.curl_config(BASE, {"Authorization": f"Bearer {KEY}"}, body, 45, "abc123", body_behind=True)

    options, _, sent = config.partition('data-binary = "@-"\n')
    assert json.loads(sent) == body and "\n" not in sent and sent.isascii()
    assert options.endswith('write-out = "\\n__FLOWGATE_HTTP_STATUS_abc123__%{http_code}\\n"\n')
    assert f'header = "Authorization: Bearer {KEY}"\n' in options and "data-binary" not in options


def test_stored_size_is_the_length_the_mysql_driver_sends():
    converters = pytest.importorskip("pymysql.converters")
    text = "plain \0 \n \r \x1a \" ' \\ \ud55c\uad6d\uc5b4 \U00020bb7"

    assert remote_api.stored_size(text) == len(converters.escape_string(text).encode("utf-8"))


class Images:
    """Images of a request, each ``size`` characters long, dropped one by one."""

    def __init__(self, count, size=100_000):
        self.left, self.size = count, size

    def text(self):
        return "x" * (self.left * self.size)

    def drop_oldest(self):
        self.left -= 1
        return self.left >= 0


@pytest.mark.parametrize("limit, left", [(None, 3), (400_000, 3), (300_000, 2), (70_000, 0)])
def test_images_are_dropped_until_the_statement_fits_the_database(limit, left):
    images = Images(3)

    sent = remote_api.fitted_input(images.text, images, limit)

    assert images.left == left and len(sent) == left * images.size


def test_a_request_that_is_too_large_without_images_is_not_stored():
    with pytest.raises(remote_api.RemoteApiError, match="request_too_large: .* > 1000 bytes") as raised:
        remote_api.fitted_input(lambda: "words", Images(0), 1000)

    assert raised.value.code == provider_remote.JOB_REFUSED


def test_an_assumed_limit_leaves_images_out_but_refuses_no_text():
    images = Images(2)

    assert remote_api.fitted_input(lambda: "words" + images.text(), images, 1000, verified=False) == "words"


def limit_query(answer):
    """A MySQL store whose limit query returns ``answer``, or raises it."""
    def fetch_one(_statement):
        if isinstance(answer, Exception):
            raise answer
        return answer
    return SimpleNamespace(dialect=dialect.MYSQL, _fetch_one=fetch_one)


@pytest.mark.parametrize("store, expected", [
    (SimpleNamespace(dialect=dialect.SQLITE), (None, True)),
    (limit_query({"packet_bytes": "67108864"}), (67108864, True)),
    (limit_query(OSError("connection lost")), (remote_api.ASSUMED_STATEMENT_BYTES, False)),
    (limit_query(None), (remote_api.ASSUMED_STATEMENT_BYTES, False)),
], ids=["no_limit", "read", "query_failed", "no_answer"])
def test_a_limit_that_cannot_be_read_is_not_taken_for_no_limit(store, expected):
    assert remote_api.statement_limit(store) == expected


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
