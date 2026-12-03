"""F130 personal local API: a user's own API AI that this server calls.

It runs only for its owner, with its owner's key, and only toward public internet addresses:
saving refuses an internal address, every call resolves the host again and connects only to
the addresses it checked, and no redirect or environment proxy is followed.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

os.environ.setdefault("TESTING", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from flowgate.ai.invoke.engine import runtime as rt  # noqa: E402
from flowgate.ai.invoke.engine.providers import api as provider_api  # noqa: E402
from flowgate.ai.invoke.engine.providers import personal_api  # noqa: E402
from flowgate.ai.invoke.engine.providers import remote as provider_remote  # noqa: E402
from flowgate.ai.providers import endpoint_guard  # noqa: E402


def _resolves_to(monkeypatch, *addresses):
    def fake(host, port, *args, **kwargs):
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
                for a in addresses]
    monkeypatch.setattr(endpoint_guard.socket, "getaddrinfo", fake)


# ── the guard ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("host", [
    "localhost", "api.localhost", "127.0.0.1", "10.1.2.3", "172.16.0.9", "192.168.0.10",
    "169.254.169.254", "100.64.0.1", "0.0.0.0", "::1", "[::1]", "fe80::1", "fc00::1",
    "::ffff:127.0.0.1", "224.0.0.1", "",
])
def test_internal_hosts_are_refused_without_a_lookup(host):
    assert endpoint_guard.host_blocked(host)


@pytest.mark.parametrize("host", ["8.8.8.8", "api.openai.com", "2606:4700:4700::1111"])
def test_public_hosts_and_names_need_no_refusal_up_front(host):
    assert not endpoint_guard.host_blocked(host)


def test_a_name_is_refused_when_any_of_its_addresses_is_internal(monkeypatch):
    _resolves_to(monkeypatch, "93.184.216.34", "10.0.0.5")
    assert endpoint_guard.url_blocked("https://inside.example.test/v1")
    _resolves_to(monkeypatch, "93.184.216.34")
    assert not endpoint_guard.url_blocked("https://api.example.test/v1")


def test_a_name_that_cannot_be_looked_up_now_is_not_refused_on_save(monkeypatch):
    def fail(*args, **kwargs):
        raise socket.gaierror(socket.EAI_NONAME, "no such host")
    monkeypatch.setattr(endpoint_guard.socket, "getaddrinfo", fail)
    assert not endpoint_guard.url_blocked("https://not-yet.example.test/v1")
    assert endpoint_guard.url_blocked("http://127.0.0.1:11434/v1")
    assert endpoint_guard.url_blocked("http://x.test:99999")


def test_connect_time_check_refuses_a_name_that_now_resolves_inward(monkeypatch):
    _resolves_to(monkeypatch, "127.0.0.1")
    with pytest.raises(endpoint_guard.BlockedAddressError):
        endpoint_guard.create_connection(("rebind.example.test", 443), 5)


def test_public_wire_refuses_an_internal_address_before_sending(monkeypatch):
    _resolves_to(monkeypatch, "192.168.1.20")
    with pytest.raises(urllib.error.URLError) as caught:
        provider_api.public_http_post("https://lan.example.test/v1/chat/completions",
                                      {"Authorization": "Bearer k"}, {"m": 1}, 5)
    assert provider_api.is_blocked_address_error(caught.value)
    assert "Bearer" not in str(caught.value) and "192.168" not in str(caught.value)
    assert not provider_api._is_transient_startup_transport_error(caught.value)


def test_probe_names_a_refused_address(monkeypatch):
    _resolves_to(monkeypatch, "10.9.8.7")
    outcome = provider_api.probe_api_completion(
        kind="openai", base_url="https://lan.example.test/v1", model="m", credential="k",
        prompt="hi", timeout=5, handle=rt.ProbeHandle(), post=provider_api.public_http_post)
    assert outcome == rt.ProbeOutcome(rt.PROBE_LAUNCH_FAILED, detail=endpoint_guard.CODE_BLOCKED)


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.startswith("/bounce"):
            self.send_response(302)
            self.send_header("Location", "/v1/chat/completions")
            self.end_headers()
            return
        body = json.dumps({"choices": [{"message": {"content": "hello"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def local_server(monkeypatch):
    # The guard treats 127.0.0.1 as public only inside this fixture, so the real wire can be tried.
    monkeypatch.setattr(endpoint_guard, "_public_ip", lambda text: True)
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_public_wire_answers_like_the_local_one(local_server):
    data = provider_api.public_http_post(local_server + "/v1/chat/completions", {}, {"m": 1}, 5)
    assert data["choices"][0]["message"]["content"] == "hello"
    outcome = provider_api.probe_api_completion(
        kind="openai", base_url=local_server + "/v1", model="m", credential="k", prompt="hi",
        timeout=5, handle=rt.ProbeHandle(), post=provider_api.public_http_post)
    assert outcome.kind == rt.PROBE_OK and outcome.text == "hello"


def test_public_wire_never_follows_a_redirect(local_server):
    with pytest.raises(urllib.error.HTTPError) as caught:
        provider_api.public_http_post(local_server + "/bounce", {}, {"m": 1}, 5)
    assert caught.value.code == 302


# ── who may run it ───────────────────────────────────────────────────────────

def test_personal_local_api_is_runnable_and_personal_local_cli_still_is_not():
    from flowgate.account.settings.ai import service
    from flowgate.ai.roles import availability
    row = {"owner_scope": "user", "enabled": 1, "exec_type": "api", "exec_location": "local",
           "target_agent_id": None}
    assert service.is_personal_runnable(row) and availability._personal_runnable(row)
    assert service.is_personal_runnable({**row, "exec_location": None})
    assert not service.is_personal_runnable({**row, "enabled": 0})
    cli = {**row, "exec_type": "cli"}
    assert not service.is_personal_runnable(cli) and not availability._personal_runnable(cli)
    remote_cli = {**cli, "exec_location": "remote", "target_agent_id": "agt"}
    assert service.is_personal_runnable(remote_cli) and availability._personal_runnable(remote_cli)


def _bind(monkeypatch, owner):
    monkeypatch.setattr(provider_remote, "_binding",
                        lambda provider: {"target_agent_id": None, "requester": owner})


def _provider(**kw):
    return {"id": "prv_mine", "exec_type": "api", "exec_location": "local", "kind": "openai",
            "api_base_url": "https://api.example.test/v1", "api_model": "m", "owner_scope": "user", **kw}


def test_only_an_api_row_of_a_user_is_a_personal_local_api(monkeypatch):
    _bind(monkeypatch, "usr_owner")
    assert personal_api.is_personal_local_api(_provider())
    assert not personal_api.is_personal_local_api(_provider(exec_location="remote"))
    assert not personal_api.is_personal_local_api(_provider(exec_type="cli"))
    _bind(monkeypatch, None)
    assert not personal_api.is_personal_local_api(_provider())     # a system local API


def test_precheck_runs_it_only_for_its_owner_and_only_toward_a_public_address(monkeypatch):
    _bind(monkeypatch, "usr_owner")
    _resolves_to(monkeypatch, "93.184.216.34")
    assert personal_api.precheck(_provider(), {"run_id": "r", "issued_to": "usr_owner"}) is None
    assert personal_api.precheck(_provider(), {"run_id": "r", "issued_to": "usr_other"}) == (
        "spawn_failed", personal_api.REQUESTER_NOT_OWNER)
    blocked = personal_api.precheck(_provider(api_base_url="http://169.254.169.254/latest"),
                                    {"run_id": "r", "issued_to": "usr_owner"})
    assert blocked == ("spawn_failed", endpoint_guard.CODE_BLOCKED)


def test_key_is_read_as_its_owners_row(monkeypatch):
    from flowgate.account.settings.ai import service
    _bind(monkeypatch, "usr_owner")
    seen = []
    monkeypatch.setattr(service, "get_user_provider_secret",
                        lambda owner, pid: seen.append((owner, pid)) or "k-owner")
    monkeypatch.setattr(service, "get_provider_secret",
                        lambda *a: pytest.fail("a personal key is never read as a system row"))
    assert personal_api.provider_secret(_provider()) == "k-owner"
    assert seen == [("usr_owner", "prv_mine")]


def test_run_less_prompt_uses_the_guarded_wire(monkeypatch):
    from flowgate.account.settings.ai import service
    _bind(monkeypatch, "usr_owner")
    monkeypatch.setattr(service, "get_user_provider_secret", lambda owner, pid: "k-owner")
    calls = []

    def fake_probe(**kw):
        calls.append(kw)
        return rt.ProbeOutcome(rt.PROBE_OK, "fine")
    monkeypatch.setattr(provider_api, "probe_api_completion", fake_probe)
    outcome = personal_api.complete_prompt(_provider(), "hi", timeout=5, max_tokens=10)
    assert outcome.text == "fine"
    assert calls[0]["post"] is provider_api.public_http_post and calls[0]["credential"] == "k-owner"


# ── saving ───────────────────────────────────────────────────────────────────

def _check_save(existing, rows):
    from flowgate.account.settings.ai import service
    try:
        service._validate_personal_api_endpoints(existing, rows)
    except service.AiSettingsValidationError as exc:
        return exc.errors
    return []


def _row(base_url, **kw):
    return {"provider_id": "prv_1", "exec_type": "api", "exec_location": "local",
            "api_base_url": base_url, **kw}


def test_save_refuses_an_internal_address_for_my_local_api(monkeypatch):
    _resolves_to(monkeypatch, "93.184.216.34")
    assert _check_save({}, [_row("https://api.example.test/v1")]) == []
    assert _check_save({}, [_row("http://127.0.0.1:11434/v1")]) == [
        {"index": 0, "field": "api_base_url", "reason": endpoint_guard.REASON_PRIVATE}]
    assert _check_save({}, [_row("http://localhost:8000/v1")])[0]["reason"] == "private_address"
    # Remote API (its Agent calls it) and CLI rows are not checked here.
    assert _check_save({}, [_row("http://10.0.0.2/v1", exec_location="remote")]) == []
    assert _check_save({}, [_row(None, exec_type="cli")]) == []


def test_save_does_not_look_up_an_unchanged_row_again(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("unchanged row looked up")
    monkeypatch.setattr(endpoint_guard.socket, "getaddrinfo", fail)
    saved = {"prv_1": _row("https://api.example.test/v1")}
    assert _check_save(saved, [_row("https://api.example.test/v1")]) == []


def test_save_user_settings_runs_the_check(monkeypatch):
    from flowgate.account.settings.ai import service
    monkeypatch.setattr(service._ai_db, "list_user", lambda owner: [])
    monkeypatch.setattr(service, "_merge_rows",
                        lambda existing, providers, **kw: ([_row("http://192.168.0.3/v1")], {}))
    monkeypatch.setattr(service._ai_db, "replace_user_scope",
                        lambda *a: pytest.fail("an internal address must not be saved"))
    provider = {"name": "Mine", "exec_type": "api", "exec_location": "local", "kind": "custom",
                "api_model": "m", "api_base_url": "http://192.168.0.3/v1", "api_key": "k"}
    with pytest.raises(service.AiSettingsValidationError) as caught:
        service.save_user_settings("usr_owner", [provider])
    assert caught.value.errors[0]["reason"] == "private_address"


# ── 실행 확인 of my own API AI ─────────────────────────────────────────────────

def test_probe_of_my_ai_never_tries_another_users_or_a_system_ai(monkeypatch):
    from flowgate.account.settings.ai import service
    from flowgate.ai.providers import provider_probe
    monkeypatch.setattr(service, "selectable_provider", lambda project, pid, user: None)
    assert provider_probe.probe_user_api("usr_me", "prv_other")["reason"] == "provider_unavailable"
    monkeypatch.setattr(service, "selectable_provider",
                        lambda project, pid, user: {**_provider(), "owner_scope": "system"})
    assert provider_probe.probe_user_api("usr_me", "prv_sys")["reason"] == "provider_unavailable"


def test_probe_of_my_local_api_words_a_refused_address(monkeypatch):
    from flowgate.account.settings.ai import service
    from flowgate.ai.providers import provider_probe
    monkeypatch.setattr(service, "selectable_provider",
                        lambda project, pid, user: _provider(api_key_set=True))
    monkeypatch.setattr(personal_api, "complete_prompt", lambda *a, **kw: rt.ProbeOutcome(
        rt.PROBE_LAUNCH_FAILED, detail=endpoint_guard.CODE_BLOCKED))
    result = provider_probe.probe_user_api("usr_owner", "prv_mine")
    assert result["status"] == "api_failed" and result["reason"] == "api_base_url_blocked"
    assert result["exec_location"] == "local"
    monkeypatch.setattr(personal_api, "complete_prompt",
                        lambda *a, **kw: rt.ProbeOutcome(rt.PROBE_OK, "fine"))
    assert provider_probe.probe_user_api("usr_owner", "prv_mine")["status"] == "ok"
    monkeypatch.setattr(service, "selectable_provider",
                        lambda project, pid, user: _provider(api_key_set=False))
    assert provider_probe.probe_user_api("usr_owner", "prv_mine")["reason"] == "api_key_not_set"


# ── run-less prompts (chat title, question policy) ───────────────────────────

def test_chat_title_of_my_local_api_goes_through_the_personal_path(monkeypatch):
    from flowgate.account.settings.ai import service, title_provider
    from flowgate.interaction.chat.session import backends
    _bind(monkeypatch, "usr_owner")
    monkeypatch.setattr(title_provider, "selected", lambda executor, user_id=None: "prv_mine")
    monkeypatch.setattr(service, "selectable_provider", lambda project, pid, user: _provider())
    monkeypatch.setattr(personal_api, "complete_prompt",
                        lambda provider, prompt, **kw: rt.ProbeOutcome(rt.PROBE_OK, "제목"))
    monkeypatch.setattr(backends, "complete_prompt",
                        lambda *a, **kw: pytest.fail("the system connection-test path was used"))
    assert backends.complete_naming("p", "ex", "prompt", "usr_owner", timeout=5, max_tokens=10) == ("제목", None)
