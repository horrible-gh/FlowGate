"""The API wire of a connection probe, against a loopback endpoint: request shape, causes, timeout and cancel.

``probe_api_completion`` is what a connection test, the execution check and AI evaluation send one prompt
through. The endpoint is a local server of this file; the saved-row checks go through the settings route.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from flowgate.ai.evaluation.repository import ai_evaluation_runs
from flowgate.ai.invoke.engine import runtime as probe
from flowgate.ai.invoke.engine.providers import api as provider_api
from flowgate.ai.providers import connection_test
from testkit import wait
from testkit.seed import ai_providers as provider_seed

SECRET = "sk-loop-secret-xyz"
PROBE = "/api/v1/system/ai-settings/test-provider"
OK_BODY = {"choices": [{"message": {"content": "ok"}}]}


class Endpoint:
    """A loopback API recording every request; ``hold`` seconds delay the answer until ``close``."""

    def __init__(self, status=200, body=None, hold=0):
        self.requests = []
        self.entered = threading.Event()
        self.release = threading.Event()
        outer = self
        payload = body if isinstance(body, bytes) else json.dumps(OK_BODY if body is None else body).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()},
                                       "body": json.loads(self.rfile.read(length) or b"{}")})
                outer.entered.set()
                if hold:
                    outer.release.wait(hold)
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except OSError:
                    pass

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def endpoint():
    made = []

    def make(**kwargs):
        made.append(Endpoint(**kwargs))
        return made[-1]
    yield make
    for item in made:
        item.close()


def send(base, **over):
    args = dict(kind="openai", base_url=base, model="m", credential=SECRET, prompt="hello", timeout=5,
                handle=probe.ProbeHandle())
    args.update(over)
    return provider_api.probe_api_completion(**args)


def test_handle_fires_each_bound_abort_once_and_aborts_a_late_bind_at_once():
    handle, fired = probe.ProbeHandle(), []

    assert handle.bind(lambda: fired.append("a")) is True
    handle.cancel()
    handle.cancel()
    assert handle.cancelled and fired == ["a"]
    assert handle.bind(lambda: fired.append("late")) is False
    assert fired == ["a", "late"]


def test_handle_survives_a_failing_abort():
    handle, fired = probe.ProbeHandle(), []

    def broken():
        raise RuntimeError("boom")
    handle.bind(broken)
    handle.bind(lambda: fired.append("second"))
    handle.cancel()

    assert fired == ["second"]


@pytest.mark.parametrize("missing", ["base_url", "model", "credential"])
def test_missing_field_is_a_launch_failure_and_nothing_is_sent(missing):
    assert send("http://127.0.0.1:1", **{missing: None}).kind == probe.PROBE_LAUNCH_FAILED


@pytest.mark.parametrize("url", ["ftp://example.test/x", "not a url", "http:///nohost"])
def test_address_that_is_not_http_is_a_transport_failure(url):
    assert send(url).kind == probe.PROBE_TRANSPORT_FAILED


def test_openai_request_carries_the_key_only_in_the_authorization_header(endpoint):
    server = endpoint()

    outcome = send(server.base + "/v1")

    assert (outcome.kind, outcome.text) == (probe.PROBE_OK, "ok")
    request = server.requests[0]
    assert request["path"] == "/v1/chat/completions"
    assert request["headers"]["authorization"] == "Bearer " + SECRET
    assert request["body"] == {"model": "m", "messages": [{"role": "user", "content": "hello"}]}
    assert SECRET not in json.dumps(request["body"]) and SECRET not in repr(outcome)


def test_claude_request_uses_the_messages_endpoint_and_joins_the_text_parts(endpoint):
    server = endpoint(body={"content": [{"type": "text", "text": "hi"}, {"type": "tool_use"},
                                        {"type": "text", "text": "there"}]})

    outcome = send(server.base, kind="claude")

    assert (outcome.kind, outcome.text) == (probe.PROBE_OK, "hi\nthere")
    request = server.requests[0]
    assert request["path"] == "/v1/messages" and request["headers"]["x-api-key"] == SECRET
    assert request["headers"]["anthropic-version"] == provider_api.ANTHROPIC_VERSION
    assert request["body"]["max_tokens"] == 100 and request["body"]["model"] == "m"


@pytest.mark.parametrize("status, body, expected", [
    (401, {"error": {"message": "Incorrect API key provided"}}, probe.PROBE_AUTH_FAILED),
    (403, {"error": {"message": "forbidden"}}, probe.PROBE_AUTH_FAILED),
    (429, {"error": {"message": "slow down"}}, probe.PROBE_RATE_LIMITED),
    (404, {"error": {"code": "model_not_found", "message": "The model `x` does not exist"}},
     probe.PROBE_MODEL_NOT_FOUND),
    (404, {"type": "error", "error": {"type": "not_found_error", "message": "model: claude-x"}},
     probe.PROBE_MODEL_NOT_FOUND),
    (400, [{"error": {"code": 400, "message": "models/gemini-x is not found for API version v1beta"}}],
     probe.PROBE_MODEL_NOT_FOUND),
    (404, {"error": {"message": "Invalid URL (POST /v2/chat/completions)"}}, probe.PROBE_ENDPOINT_NOT_FOUND),
    (400, {"error": {"message": "bad request"}}, probe.PROBE_TRANSPORT_FAILED),
    (500, {"error": "sk-loop-secret-xyz leaked?"}, probe.PROBE_TRANSPORT_FAILED),
    (502, {"error": "upstream"}, probe.PROBE_TRANSPORT_FAILED),
])
def test_http_error_is_classified_by_its_cause_without_echoing_the_key(endpoint, status, body, expected):
    outcome = send(endpoint(status=status, body=body).base)

    assert outcome.kind == expected and SECRET not in repr(outcome)


@pytest.mark.parametrize("body", [b"<html>login</html>", b'"<html>login</html>"', b"[1, 2]"])
def test_answer_that_is_not_a_json_object_is_a_wrong_address(endpoint, body):
    assert send(endpoint(body=body).base).kind == probe.PROBE_ENDPOINT_NOT_FOUND


def test_unreachable_host_stays_a_network_failure():
    assert send("http://127.0.0.1:1").kind == probe.PROBE_TRANSPORT_FAILED


def test_slow_answer_ends_as_a_timeout_at_the_given_limit(endpoint):
    server = endpoint(hold=3)
    started = time.monotonic()

    assert send(server.base, timeout=0.5).kind == probe.PROBE_TIMEOUT
    assert time.monotonic() - started < 2.5


def test_handle_cancelled_before_the_call_never_touches_the_network(endpoint):
    server, handle = endpoint(), probe.ProbeHandle()
    handle.cancel()

    assert send(server.base, handle=handle).kind == probe.PROBE_CANCELLED
    assert server.requests == []


def test_cancel_in_flight_aborts_the_blocked_request(endpoint):
    server, handle, result = endpoint(hold=10), probe.ProbeHandle(), []
    worker = threading.Thread(target=lambda: result.append(send(server.base, handle=handle, timeout=30)))
    worker.start()
    try:
        wait.until(server.entered.is_set, timeout=5, message="the request never reached the endpoint")
        handle.cancel()
        worker.join(5)
        assert not worker.is_alive(), "cancel left the API request blocked"
        assert result[0].kind == probe.PROBE_CANCELLED
    finally:
        server.release.set()
        worker.join(5)


def test_saved_row_is_tried_over_the_wire_with_its_stored_key(client, endpoint):
    server = endpoint(body={"choices": [{"message": {"content": "Yes, I can answer."}}]})
    row = provider_seed.register_api_provider(name="Loopback row", api_key=SECRET, api_base_url=server.base + "/v1",
                                              api_model="zai-org/GLM-5.3-Flash")

    response = client.post(PROBE, json={"exec_type": "api", "kind": "openai", "provider_id": row["id"]})

    assert response.status_code == 200 and response.json()["status"] == "ok"
    request = server.requests[0]
    assert request["path"] == "/v1/chat/completions" and request["headers"]["authorization"] == "Bearer " + SECRET
    assert request["body"]["model"] == "zai-org/GLM-5.3-Flash"
    assert SECRET not in json.dumps(response.json())


def test_saved_claude_row_posts_to_the_messages_endpoint_under_its_address(client, endpoint):
    server = endpoint(body={"content": [{"type": "text", "text": "ok"}]})
    row = provider_seed.register_api_provider(name="Loopback claude", kind="claude", api_base_url=server.base + "/v1")

    response = client.post(PROBE, json={"exec_type": "api", "kind": "claude", "provider_id": row["id"]})

    assert response.json()["status"] == "ok" and server.requests[0]["path"] == "/v1/v1/messages"


@pytest.mark.parametrize("status, body, reason", [
    (401, {"error": {"message": "invalid api key"}}, "auth_failed"),
    (403, {"error": "forbidden"}, "auth_failed"),
    (404, {"error": {"code": "model_not_found", "message": "The model does not exist"}}, "model_not_found"),
    (404, {"detail": "Not Found"}, "endpoint_not_found"),
    (429, {"error": "slow down"}, "rate_limited"),
    (500, {"error": "boom"}, "transport_failed"),
    (200, {"choices": [{"message": {"content": "  "}}]}, "empty_response"),
])
def test_saved_row_failure_names_the_cause_the_endpoint_gave(client, endpoint, status, body, reason):
    server = endpoint(status=status, body=body)
    row = provider_seed.register_api_provider(name="Failing row", api_key=SECRET, api_base_url=server.base + "/v1")

    response = client.post(PROBE, json={"exec_type": "api", "kind": "openai", "provider_id": row["id"]})

    result = response.json()
    assert (result["status"], result["reason"]) == ("api_failed", reason)
    assert SECRET not in json.dumps(result)


THOUGHT = "private chain of thought"


@pytest.mark.parametrize("body, reason, diagnostic", [
    # a thinking model that used the whole output on reasoning (llama.cpp shape)
    ({"choices": [{"finish_reason": "length", "message": {"content": "", "reasoning_content": THOUGHT}}],
      "usage": {"prompt_tokens": 900, "completion_tokens": 4096}},
     "output_limit_reached", "finish_reason=length prompt_tokens=900 completion_tokens=4096 reasoning_chars=24"),
    # the limit was reached and the endpoint reports no reasoning at all
    ({"choices": [{"finish_reason": "length", "message": {"content": None}}]},
     "output_limit_reached", "finish_reason=length"),
    # reasoning only, under the other field name (vLLM shape), with a normal stop
    ({"choices": [{"finish_reason": "stop", "message": {"content": " ", "reasoning": THOUGHT}}]},
     "reasoning_only", "finish_reason=stop reasoning_chars=24"),
    # reasoning reported by token count only (OpenAI shape)
    ({"choices": [{"finish_reason": "stop", "message": {"content": ""}}],
      "usage": {"completion_tokens": 64, "completion_tokens_details": {"reasoning_tokens": 64}}},
     "reasoning_only", "finish_reason=stop completion_tokens=64 reasoning_tokens=64"),
    # nothing explains it: stays a plain empty response
    ({"choices": [{"finish_reason": "stop", "message": {"content": ""}}]}, "", "finish_reason=stop"),
    ({"choices": []}, "", "finish_reason=unknown"),
    # a finish reason that is not a plain code is never copied
    ({"choices": [{"finish_reason": "see " + SECRET, "message": {"content": ""}}]}, "", "finish_reason=unknown"),
])
def test_answer_without_text_says_why_and_never_copies_the_response(endpoint, body, reason, diagnostic):
    outcome = send(endpoint(body=body).base)

    assert (outcome.kind, outcome.text.strip()) == (probe.PROBE_OK, "")
    assert (outcome.empty_reason, outcome.diagnostic) == (reason, diagnostic)
    assert THOUGHT not in repr(outcome) and SECRET not in repr(outcome)


def test_claude_answer_cut_at_the_output_limit_while_thinking_says_so(endpoint):
    server = endpoint(body={"stop_reason": "max_tokens", "usage": {"input_tokens": 10, "output_tokens": 100},
                            "content": [{"type": "thinking", "thinking": THOUGHT}]})

    outcome = send(server.base, kind="claude")

    assert (outcome.kind, outcome.text, outcome.empty_reason) == (probe.PROBE_OK, "", "output_limit_reached")
    assert outcome.diagnostic == "finish_reason=max_tokens input_tokens=10 output_tokens=100 reasoning_chars=24"


def test_answer_with_text_that_was_cut_at_the_output_limit_is_marked_truncated(endpoint):
    server = endpoint(body={"choices": [{"finish_reason": "length",
                                         "message": {"content": "partial", "reasoning_content": THOUGHT}}],
                            "usage": {"prompt_tokens": 4177, "completion_tokens": 4015}})

    outcome = send(server.base)

    assert (outcome.kind, outcome.text, outcome.empty_reason) == (probe.PROBE_OK, "partial", "")
    assert outcome.truncated is True
    assert outcome.diagnostic == "finish_reason=length prompt_tokens=4177 completion_tokens=4015 reasoning_chars=24"
    assert THOUGHT not in repr(outcome)


def test_claude_answer_with_text_that_stopped_at_max_tokens_is_marked_truncated(endpoint):
    server = endpoint(body={"stop_reason": "max_tokens", "content": [{"type": "text", "text": "partial"}]})

    outcome = send(server.base, kind="claude")

    assert (outcome.text, outcome.truncated, outcome.diagnostic) == ("partial", True, "finish_reason=max_tokens")


def test_complete_answer_is_not_marked_truncated(endpoint):
    server = endpoint(body={"choices": [{"finish_reason": "stop", "message": {"content": "whole"}}]})

    outcome = send(server.base)

    assert (outcome.text, outcome.truncated, outcome.empty_reason, outcome.diagnostic) == ("whole", False, "", "")


def test_openai_answer_given_as_text_parts_is_joined(endpoint):
    server = endpoint(body={"choices": [{"message": {"content": [
        {"type": "text", "text": "hi"}, {"type": "image_url"}, {"type": "text", "text": "there"}]}}]})

    assert send(server.base).text == "hi\nthere"


def test_every_failure_cause_has_a_reason_that_a_connection_test_can_store():
    causes = (probe.PROBE_AUTH_FAILED, probe.PROBE_ENDPOINT_NOT_FOUND, probe.PROBE_MODEL_NOT_FOUND,
              probe.PROBE_RATE_LIMITED)

    assert {connection_test.FAILURE_REASON[kind] for kind in causes} == {
        "auth_failed", "endpoint_not_found", "model_not_found", "rate_limited"}
    assert set(connection_test.FAILURE_REASON.values()) <= ai_evaluation_runs.FAILED_REASONS
