"""An API provider that registers a document for real: only the model and its key are stand-ins.

    run = api_author.register(registration, {"doc_type": "TR", ...})   # the model calls register_document with this
    api_author.offered[0]                                              # the register_document tool it was offered
    api_author.told                                                    # what each call was answered

The tool loop, the tools it offers, their input check, the request over HTTP and the inbox behind it are the server's.
Each further input is the call of the next turn, for a model that corrects itself after a refusal.
"""
from __future__ import annotations

import time

import pytest

from testkit.fakes.ai_api_loop import PROVIDERS, CancelSignal, FlowGateHttp, call


class ApiAuthor:
    def __init__(self, base_url: str):
        self._base_url = base_url
        self._calls: list[dict] = []
        self._conversation: list[dict] = []
        self.offered: list[dict] = []

    @property
    def told(self) -> list[str]:
        return [message["content"] for message in self._conversation if message.get("role") == "tool"]

    def register(self, registration, *inputs: dict) -> dict:
        """Run the loop on a new-document token of ``registration`` until the inputs are used up; the run's record."""
        from flowgate.ai.invoke.engine import worker_api

        issued = registration.token()
        flow = registration.flow
        self._calls = [call("register_document", data, f"c{number}") for number, data in enumerate(inputs, start=1)]
        run = {
            "run_id": "run-author", "project_id": flow["project_id"], "group_id": registration.group_id,
            "doc_ref": registration.root["doc_id"], "module": flow.get("module") or "none", "action_scope": "new",
            "mode": "single", "docs_target": 1, "locale": "en", "issued_to": registration.owner["user_id"],
            "raw_token": issued["raw_token"], "token_id": issued["token_id"], "provider": {"name": "Author AI"},
            "continuation_instruction_mode": None, "cancel_event": CancelSignal(), "started_mono": time.monotonic(),
            "timeout_sec": 1000, "api_base_url": self._base_url, "_transport_api_base_resolved": self._base_url}
        result = worker_api._api_execute(dict(PROVIDERS["openai"]), "Do the bound work.", run)
        assert result == ("started_ok", None) and self._calls == [], (result, self._calls, self.told)
        return run

    def answer(self, _base_url, model, _key, conversation, _timeout, tools, *_rest, **_extra):
        from flowgate.ai.roles.invocations import ModelResponse

        self._conversation = conversation
        self.offered.append(next(tool for tool in tools if tool["name"] == "register_document"))
        asked = self._calls.pop(0)
        return ModelResponse(None, [asked], {"role": "assistant", "content": None, "calls": [asked["id"]]},
                             {"model": model})


@pytest.fixture
def api_author(monkeypatch, api_client):
    from flowgate.account.settings.ai import service as ai_settings
    from flowgate.ai.invoke.engine import runtime

    def forward(request: dict) -> tuple[int, dict]:
        client = api_client(token=request["token"])
        response = client.request(request["method"], "/api/v1" + request["path"], json=request["body"])
        return response.status_code, response.json()

    http = FlowGateHttp(forward)
    author = ApiAuthor(http.url)
    monkeypatch.setattr(runtime._svc(), "_call_openai", author.answer)
    monkeypatch.setattr(ai_settings, "get_provider_secret", lambda _scope, _provider_id: "secret-key")
    yield author
    http.close()
