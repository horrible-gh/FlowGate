"""F130: API connection-test causes are stored, and a saved system API row can be tested from the
AI list (POST /system/ai-settings/test-provider with provider_id)."""
from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

os.environ["TESTING"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
SERVER = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SERVER))

from flowgate.ai.evaluation.repository import ai_evaluation_runs as repo  # noqa: E402
from flowgate.ai.providers import connection_test as ct  # noqa: E402
from flowgate.ai.providers import provider_probe  # noqa: E402

SECRET = "sk-test-0130-never-returned"


def test_every_connection_test_failure_reason_can_be_stored():
    assert set(ct.FAILURE_REASON.values()) <= repo.FAILED_REASONS
    for code in ("auth_failed", "endpoint_not_found", "model_not_found", "rate_limited"):
        assert code in repo.FAILED_REASONS


class _Api:
    def __init__(self, status, body):
        self.requests: list[dict] = []
        outer = self
        payload = json.dumps(body).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.requests.append({"path": self.path,
                                       "auth": self.headers.get("Authorization"),
                                       "body": json.loads(self.rfile.read(length) or b"{}")})
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _subject(url, kind="openai"):
    return ct.ConnectionSubject("_ai_evaluation", "prv_api", "system", "DeepInfra", "api", kind,
                                None, url, "zai-org/GLM-5.3-Flash", SECRET, "", 1)


@pytest.fixture
def api(monkeypatch):
    servers = []

    def make(status, body, kind="openai"):
        server = _Api(status, body)
        servers.append(server)
        calls = []

        def resolve(project_id, provider_id, **kwargs):
            calls.append((project_id, provider_id, kwargs))
            return _subject(server.url, kind)
        monkeypatch.setattr(ct, "resolve_subject", resolve)
        server.calls = calls
        return server
    yield make
    for server in servers:
        server.close()


def _probe(provider_id="prv_api"):
    return provider_probe.probe_provider({"exec_type": "api", "kind": "openai", "provider_id": provider_id})


def test_saved_api_row_answers_ok(api):
    server = api(200, {"choices": [{"message": {"content": "Yes, I can answer."}}]})
    result = _probe()
    assert result["status"] == "ok"
    assert server.calls == [("_ai_evaluation", "prv_api", {"fingerprint": False})]
    assert server.requests[0]["path"] == "/v1/chat/completions"
    assert server.requests[0]["auth"] == "Bearer " + SECRET
    assert server.requests[0]["body"]["model"] == "zai-org/GLM-5.3-Flash"
    assert SECRET not in json.dumps(result)


@pytest.mark.parametrize("status, body, reason", [
    (401, {"error": {"message": "invalid api key"}}, "auth_failed"),
    (403, {"error": "forbidden"}, "auth_failed"),
    (404, {"error": {"code": "model_not_found", "message": "The model does not exist"}}, "model_not_found"),
    (404, {"detail": "Not Found"}, "endpoint_not_found"),
    (429, {"error": "slow down"}, "rate_limited"),
    (500, {"error": "boom"}, "transport_failed"),
    (200, {"choices": [{"message": {"content": "  "}}]}, "empty_response"),
])
def test_saved_api_row_failure_names_the_cause(api, status, body, reason):
    api(status, body)
    result = _probe()
    assert (result["status"], result["reason"]) == ("api_failed", reason)
    assert SECRET not in json.dumps(result)


def test_claude_row_uses_the_messages_endpoint(api):
    server = api(200, {"content": [{"type": "text", "text": "ok"}]}, kind="claude")
    assert _probe()["status"] == "ok"
    assert server.requests[0]["path"] == "/v1/v1/messages"


def test_unresolvable_api_row_is_skipped_not_raised(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise ct.ConnectionTestError("provider_disabled", 409)
    monkeypatch.setattr(ct, "resolve_subject", refuse)
    result = _probe()
    assert (result["status"], result["reason"]) == ("skipped", "provider_disabled")


def test_api_form_without_provider_id_keeps_the_old_skip():
    result = provider_probe.probe_provider({"exec_type": "api", "kind": "openai"})
    assert (result["status"], result["reason"]) == ("skipped", "not_cli")
