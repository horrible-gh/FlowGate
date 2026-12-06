"""F155-10: run-less one prompt on a remote CLI and on the requester's own AI."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("TESTING", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from flowgate.ai.agents import jobs  # noqa: E402
from flowgate.ai.invoke.engine import oracle, runtime as rt  # noqa: E402
from flowgate.ai.invoke.engine.providers import api as provider_api  # noqa: E402
from flowgate.ai.invoke.engine.providers import remote as provider_remote, remote_prompt  # noqa: E402
from flowgate.ai.providers import connection_test as ct  # noqa: E402

BIG = json.dumps({"verdict": "pass", "notes": "x" * 10000})
PROVIDER = {"id": "aip_r", "name": "R", "exec_type": "cli", "exec_location": "remote", "kind": "custom",
            "cli_command": "tool -p", "target_agent_id": "agt_a", "owner_scope": "user"}


def test_remote_last_message_full_keeps_a_10000_char_custom_json():
    run = {"title_only": True}
    provider_remote._recover_last_message(run, "custom", "log line\n\n" + BIG + "\n")
    assert json.loads(run["last_message_full"])["notes"] == "x" * 10000
    card = {}
    provider_remote._recover_last_message(card, "custom", BIG)
    assert "last_message_full" not in card


def _settle_env(monkeypatch):
    monkeypatch.setattr(provider_remote, "_svc", lambda: NS(FAST_FAIL_WINDOW_SEC=30))
    monkeypatch.setattr(oracle, "_work_landed", lambda run: False)
    run = {"run_id": "probe_x", "cancel_event": threading.Event(), "timed_out": False, "title_only": True,
           "remote_job": {"target_agent_id": "agt_a"}}
    return run, NS(cli_outcome=lambda *a, **k: None)


def test_settle_passes_truncation_and_marks_fast_fail(monkeypatch):
    run, inv = _settle_env(monkeypatch)
    result = {"status": "DONE", "lease_owner_agent_id": "agt_a", "collected": True, "started_at": "t",
              "stdout": BIG, "stderr": "", "child_exit_code": 0, "duration_seconds": 1,
              "stdout_truncated": True}
    assert provider_remote._settle(run, PROVIDER, "custom", result, 0.0, inv) == ("started_ok", None)
    assert run["stdout_truncated"] is True
    run, inv = _settle_env(monkeypatch)
    failed = dict(result, status="FAILED", stdout="", stderr="boom", child_exit_code=2, stdout_truncated=False)
    assert provider_remote._settle(run, PROVIDER, "custom", failed, 0.0, inv) == ("fast_fail", "boom")
    assert run["remote_final_failure"]["code"] == provider_remote.FAST_FAIL


def test_collect_ai_result_returns_the_truncation_flags(monkeypatch):
    class Store:
        def transaction(self):
            from contextlib import nullcontext
            return nullcontext()

        def _execute_affected(self, sql, params=None):
            return 1
    svc = jobs.AgentJobService.__new__(jobs.AgentJobService)
    svc.s = Store()
    row = {"ai_run_id": "probe_x", "status": "DONE", "retrieval_state": jobs.RETRIEVAL_PENDING,
           "retrieval_owner": "o", "stdout": "s", "stderr": "", "stdout_truncated": 1, "stderr_truncated": 0}
    monkeypatch.setattr(svc, "_get", lambda job_id, attempt_id: row)
    got = svc.collect_ai_result("j", "a", "o")
    assert (got["collected"], got["stdout_truncated"], got["stderr_truncated"]) == (True, True, False)


def _complete(monkeypatch, fake, handle=None):
    seen = {}

    def execute(provider, prompt, run):
        seen.update(run)
        return fake(run)
    monkeypatch.setattr(provider_remote, "execute", execute)
    outcome = remote_prompt.complete_prompt(PROVIDER, "p", owner_user_id="u1", timeout=30, handle=handle)
    assert seen["issued_to"] == "u1" and seen["title_only"] is True
    assert seen["run_id"] not in rt._runs
    return outcome


def test_complete_prompt_classifies_each_remote_result(monkeypatch):
    def ok(run, **extra):
        run.update(exit_code=0, last_message_full=BIG, **extra)
        return "started_ok", None
    assert _complete(monkeypatch, ok) == rt.ProbeOutcome(rt.PROBE_OK, BIG)
    got = _complete(monkeypatch, lambda run: ok(run, stdout_truncated=True))
    assert (got.kind, got.detail) == (rt.PROBE_EXECUTION_FAILED, "stdout_truncated")

    def fast_fail(run):
        provider_remote._final(run, PROVIDER, provider_remote.FAST_FAIL, "exit 2")
        return "fast_fail", "boom"
    got = _complete(monkeypatch, fast_fail)
    assert (got.kind, got.detail) == (rt.PROBE_EXECUTION_FAILED, provider_remote.FAST_FAIL)

    def slow_fail(run):
        run.update(exit_code=1)
        return "started_ok", None
    assert _complete(monkeypatch, slow_fail).kind == rt.PROBE_EXECUTION_FAILED
    for code in (provider_remote.OFFLINE, provider_remote.NOT_STARTED):
        got = _complete(monkeypatch, lambda run: provider_remote._final(run, PROVIDER, code, "r"))
        assert (got.kind, got.detail) == (rt.PROBE_LAUNCH_FAILED, code)

    def timed_out(run):
        run.update(timed_out=True)
        return "started_ok", None
    assert _complete(monkeypatch, timed_out).kind == rt.PROBE_TIMEOUT
    handle = rt.ProbeHandle()
    handle.cancel()

    def cancelled(run):
        assert run["cancel_event"].is_set()
        return provider_remote._final(run, PROVIDER, provider_remote.CANCELLED, "cancelled_before_job")
    assert _complete(monkeypatch, cancelled, handle).kind == rt.PROBE_CANCELLED


def _subject(**kw):
    base = dict(project_id=ct.EVALUATION_SCOPE, provider_id="aip_r", scope="user", name="R", exec_type="api",
                kind="openai", cli_command=None, api_base_url="https://api.example/v1", api_model="m",
                credential="k", fingerprint="", version=1, owner_user_id="u1")
    base.update(kw)
    return ct.ConnectionSubject(**base)


def test_execute_prompt_routes_remote_cli_and_personal_api(monkeypatch):
    calls = []
    monkeypatch.setattr(remote_prompt, "complete_prompt",
                        lambda provider, prompt, **kw: calls.append(("cli", provider, kw)) or rt.ProbeOutcome(rt.PROBE_OK, "c"))
    monkeypatch.setattr(provider_api, "probe_api_completion",
                        lambda **kw: calls.append(("api", kw)) or rt.ProbeOutcome(rt.PROBE_OK, "a"))
    handle = rt.ProbeHandle()
    remote_cli = _subject(exec_type="cli", kind="custom", exec_location="remote", target_agent_id="agt_a",
                          credential=None, provider=PROVIDER)
    assert ct.execute_prompt(remote_cli, "p", handle, 30).text == "c"
    assert calls[-1][1] is PROVIDER and calls[-1][2]["owner_user_id"] == "u1" and calls[-1][2]["handle"] is handle
    assert ct.execute_prompt(_subject(), "p", handle, 30).text == "a"
    assert calls[-1][1]["post"] is provider_api.public_http_post and calls[-1][1]["credential"] == "k"
    ct.execute_prompt(_subject(scope="system", owner_user_id=None), "p", handle, 30)
    assert calls[-1][1]["post"] is None


def test_resolve_subject_finds_only_the_requesters_own_ai(monkeypatch):
    svc = ct.ai_settings_service
    mine = {"aip_api": {"id": "aip_api", "name": "A", "exec_type": "api", "exec_location": "local", "kind": "openai",
                        "api_base_url": "https://api.example/v1/", "api_model": "m", "owner_scope": "user"},
            "aip_r": dict(PROVIDER),
            "aip_sys": {"id": "aip_sys", "name": "S", "exec_type": "api", "kind": "openai", "owner_scope": "system"}}
    monkeypatch.setattr(svc, "resolve_global", lambda: {"source": "system", "providers": []})
    monkeypatch.setattr(svc, "selectable_provider",
                        lambda project, pid, user: mine.get(pid) if user == "u1" else None)
    monkeypatch.setattr(svc, "get_user_provider_secret", lambda user, pid: "k-" + user)
    monkeypatch.setattr(svc, "normalize_cli_command", lambda kind, command: command)
    monkeypatch.setattr(ct.ai_providers, "get_row", lambda project, pid: None)
    resolve = lambda pid, user, **kw: ct.resolve_subject(ct.EVALUATION_SCOPE, pid, fingerprint=False,
                                                         requester_user_id=user, **kw)
    api = resolve("aip_api", "u1")
    assert (api.scope, api.credential, api.owner_user_id, api.exec_location) == ("user", "k-u1", "u1", "local")
    assert api.api_base_url == "https://api.example/v1"
    for pid, user in (("aip_api", "u2"), ("aip_sys", "u1")):
        with pytest.raises(ct.ConnectionTestError) as exc:
            resolve(pid, user)
        assert exc.value.code == "provider_not_found"
    with pytest.raises(ct.ConnectionTestError) as exc:
        resolve("aip_r", "u1")
    assert exc.value.code == "remote_cli_unsupported"
    cli = resolve("aip_r", "u1", allow_remote_cli=True)
    assert (cli.exec_location, cli.target_agent_id, cli.owner_user_id, cli.provider["id"]) == (
        "remote", "agt_a", "u1", "aip_r")
    assert ct.still_effective(cli)
    assert not ct.still_effective(_subject(owner_user_id="u2"))
