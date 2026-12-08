"""F130 remote API: the model call of a remote API connection runs as a Job on its Agent.

Real SQLite schema (full migration chain) and the real AgentJobService/AgentService. A pull
Agent is simulated in a thread with the public queue calls (claim/started/report); it plays
``curl -q -K -`` by reading the config the server put in the Job's stdin and answering with
the body and the HTTP status marker, so nothing here opens a socket.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("TESTING", "1")
os.environ.setdefault("FLOWGATE_AGENT_PEPPER", "test-only-pepper")
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from flowgate.infra.db import connection as db_connection  # noqa: E402
from flowgate.ai.agents import jobs  # noqa: E402
from flowgate.ai.agents.registry import digest  # noqa: E402
from flowgate.ai.invoke.engine import runtime as rt  # noqa: E402
from flowgate.ai.invoke.engine.providers import api as provider_api  # noqa: E402
from flowgate.ai.invoke.engine.providers import remote as provider_remote  # noqa: E402
from flowgate.ai.invoke.engine.providers import remote_api  # noqa: E402

KEY = "sk-test-remote-api-0130-secret"
BASE = "https://api.example.test/v1"
WORKDIR = "/tmp/flowgate/${AGENT_JOB_ID}"
MARK = re.compile(r"__FLOWGATE_HTTP_STATUS_([0-9a-f]+)__")


class Store:
    """Single SQLite connection; every call is serialized so threads can share it."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=5, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.lock = threading.RLock()

    @contextmanager
    def transaction(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def _execute(self, sql, params=None):
        with self.lock:
            return self.db.execute(sql, params or [])

    def _execute_affected(self, sql, params=None):
        with self.lock:
            return self.db.execute(sql, params or []).rowcount

    def _fetch_one(self, sql, params=None):
        with self.lock:
            cur = self.db.execute(sql, params or [])
            row = cur.fetchone()
            return dict(zip([c[0] for c in cur.description], row)) if row else None

    def _fetch_all(self, sql, params=None):
        with self.lock:
            cur = self.db.execute(sql, params or [])
            return [dict(zip([c[0] for c in cur.description], row)) for row in cur.fetchall()]

    def table_exists(self, table):
        with self.lock:
            return self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                   [table]).fetchone() is not None

    def column_exists(self, table, column):
        with self.lock:
            return any(row[1] == column for row in self.db.execute(f"PRAGMA table_info({table})"))


class Clock:
    def __init__(self):
        self.offset = timedelta()

    def __call__(self):
        return datetime.now(timezone.utc) + self.offset

    def jump(self, seconds):
        self.offset += timedelta(seconds=seconds)


def _stamp(delta=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=delta)).isoformat(timespec="seconds").replace("+00:00", "Z")


def add_agent(store, aid, *, api=True, cli=True, online=True, owner=None, os_name="linux", workdir=WORKDIR):
    ts = "2026-01-01T00:00:00Z"
    store._execute(
        """INSERT INTO agents(agent_id,name,enabled,location,connection_mode,
           configured_ai_cli,configured_ai_api,reported_ai_cli,reported_ai_api,reported_storage,
           protocol_version,protocol_compatibility,created_at,updated_at,owner_user_id,remote_workdir,os)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [aid, aid, True, "remote", "agent_pull", cli, api, cli, api, 0, 1, "compatible", ts, ts, owner,
         workdir, os_name],
    )
    credential = "agc_" + aid
    store._execute(
        """INSERT INTO agent_credentials(credential_id,agent_id,credential_digest,pepper_id,issued_at,last_heartbeat_at)
           VALUES(?,?,?,?,?,?)""",
        ["cred_" + aid, aid, digest("agent_credential", credential), "test", ts,
         _stamp() if online else "2026-01-01T00:00:00Z"],
    )
    return credential


@pytest.fixture
def env(migrated_sqlite_db, monkeypatch):
    store = Store(str(migrated_sqlite_db("remote_api_0130.sqlite")))
    clock = Clock()
    monkeypatch.setattr(jobs, "_now", clock)
    monkeypatch.setattr(jobs, "get_store", lambda: store)
    monkeypatch.setattr(db_connection, "get_store", lambda: store)
    monkeypatch.setattr(remote_api, "POLL_SEC", 0.02)
    env = NS(store=store, clock=clock, svc=jobs.AgentJobService(store), agents=[], creds={})
    store._execute(
        "INSERT INTO users(user_id,username,email,password,is_active,is_admin,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        ["usr_owner", "owner0130", "owner0130@example.test", "x", 1, 0, "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"])
    for aid, kw in (("agt_api", {}), ("agt_win", {"os_name": "Windows"}), ("agt_noapi", {"api": False}),
                    ("agt_off", {"online": False}), ("agt_mine", {"owner": "usr_owner"})):
        env.creds[aid] = add_agent(store, aid, **kw)
    yield env
    for agent in env.agents:
        agent.stop_event.set()
        agent.join(5)
    store.db.close()


class CurlAgent(threading.Thread):
    """A pull Agent that answers a curl Job: ``answer(job, config) -> (status, exit, body)``."""

    def __init__(self, env, aid, answer, *, deadline=20.0):
        super().__init__(daemon=True)
        self.env, self.aid, self.answer = env, aid, answer
        self.received, self.stop_event = [], threading.Event()
        self.deadline = time.monotonic() + deadline
        env.agents.append(self)
        self.start()

    def run(self):
        svc, cred = self.env.svc, self.env.creds[self.aid]
        while not self.stop_event.is_set() and time.monotonic() < self.deadline:
            got = svc.claim(cred)
            if not got:
                time.sleep(0.01)
                continue
            job = got["job"]
            self.received.append(job)
            svc.started(cred, job["job_id"], job["attempt_id"], job["lease_token"])
            nonce = MARK.search(job["stdin_text"]).group(1)
            status, exit_code, body = self.answer(job, job["stdin_text"])
            stdout = body + ("\n__FLOWGATE_HTTP_STATUS_%s__%03d\n" % (nonce, status) if status is not None else "")
            svc.report(cred, job["job_id"], job["attempt_id"], job["lease_token"], {
                "status": "DONE" if exit_code == 0 else "FAILED", "exit_code": exit_code,
                "stdout": stdout, "stderr": "" if exit_code == 0 else "curl: (6) Could not resolve host",
                "stdout_truncated": False, "stderr_truncated": False, "diagnostics": None,
                "end_reason": None, "duration_seconds": 0.1, "reported_at": "2026-01-01T00:00:01Z"})


def ok_chat(text="remote hello"):
    return lambda job, config: (200, 0, json.dumps({"choices": [{"message": {"content": text}}]}))


def transport(target="agt_api", requester=None, **kw):
    return remote_api.AgentTransport(target_agent_id=target, requester=requester,
                                     ai_run_id="run_0130_" + os.urandom(4).hex(), **kw)


def rows(env):
    return env.store._fetch_all("SELECT * FROM agent_jobs ORDER BY created_at")


# ── the curl wire ────────────────────────────────────────────────────────────

def test_curl_command_uses_curl_exe_on_windows_and_never_carries_the_key():
    assert remote_api.curl_command("Windows") == "curl.exe -q -K -"
    assert remote_api.curl_command("windows_nt") == "curl.exe -q -K -"
    assert remote_api.curl_command("linux") == "curl -q -K -"
    assert remote_api.curl_command(None) == "curl -q -K -"


def test_curl_config_quotes_every_value_and_ends_with_the_status_marker():
    body = {"model": "m", "messages": [{"role": "user", "content": 'say "hi"\\ now\nplease 한국어'}]}
    config = remote_api.curl_config(BASE + "/chat/completions", {"Authorization": f"Bearer {KEY}"}, body, 45, "abc123")
    lines = config.splitlines()
    assert lines[0] == f'url = "{BASE}/chat/completions"'
    assert 'request = "POST"' in lines and "globoff" in lines and "max-time = 45" in lines
    # The connection is bounded by the same limit, never by a shorter fixed one (F155).
    assert "connect-timeout = 45" in lines
    long_call = remote_api.curl_config(BASE, {}, {}, 7200, "n").splitlines()
    assert "max-time = 7200" in long_call and "connect-timeout = 7200" in long_call
    assert f'header = "Authorization: Bearer {KEY}"' in lines
    data = next(line for line in lines if line.startswith("data-binary = "))
    # JSON is ASCII-escaped, then config-escaped: quotes and backslashes doubled, no raw newline
    assert data.startswith('data-binary = "{') and data.endswith('}"')
    assert '\\"model\\"' in data and "\\\\n" in data and "\\\\uc548" not in data
    assert all(ord(ch) < 128 for ch in config)
    assert lines[-1] == 'write-out = "\\n__FLOWGATE_HTTP_STATUS_abc123__%{http_code}\\n"'


def test_parse_output_reads_the_last_marker_only():
    out = 'body with __FLOWGATE_HTTP_STATUS_n1__999 inside\n__FLOWGATE_HTTP_STATUS_n1__201\n'
    assert remote_api.parse_output(out, "n1") == (201, "body with __FLOWGATE_HTTP_STATUS_n1__999 inside")
    assert remote_api.parse_output("\n__FLOWGATE_HTTP_STATUS_n1__000\n", "n1") == (None, "")
    assert remote_api.parse_output("no marker", "n1") == (None, "no marker")


def _result(status, body="", exit_code=0, stderr=""):
    stdout = body + ("\n__FLOWGATE_HTTP_STATUS_nn__%03d\n" % status if status is not None else "")
    return {"status": "DONE" if exit_code == 0 else "FAILED", "stdout": stdout, "stderr": stderr,
            "child_exit_code": exit_code}


def test_http_answer_matches_the_local_transport():
    assert remote_api.http_answer(BASE, _result(200, '{"a": 1}'), "nn") == {"a": 1}
    with pytest.raises(ValueError):
        remote_api.http_answer(BASE, _result(200, "<html>proxy</html>"), "nn")
    for status, body, cause in ((401, '{"error":"bad key"}', rt.PROBE_AUTH_FAILED),
                                (404, '{"error":{"code":"model_not_found"}}', rt.PROBE_MODEL_NOT_FOUND),
                                (404, "<html>nope</html>", rt.PROBE_ENDPOINT_NOT_FOUND),
                                (429, "{}", rt.PROBE_RATE_LIMITED)):
        with pytest.raises(urllib.error.HTTPError) as exc:
            remote_api.http_answer(BASE, _result(status, body), "nn")
        assert exc.value.code == status
        assert provider_api.classify_http_error(exc.value) == cause
    with pytest.raises(TimeoutError):
        remote_api.http_answer(BASE, _result(None, exit_code=28), "nn")
    with pytest.raises(remote_api.RemoteApiError) as missing:
        remote_api.http_answer(BASE, _result(None, exit_code=127, stderr="sh: curl: not found"), "nn")
    assert missing.value.code == remote_api.CURL_MISSING
    with pytest.raises(urllib.error.URLError) as dns:
        remote_api.http_answer(BASE, _result(None, exit_code=6, stderr=f"curl: (6) Could not resolve host {KEY}"), "nn",
                               remote_api._header_secrets({"Authorization": f"Bearer {KEY}"}))
    assert KEY not in str(dns.value) and provider_api._is_transient_startup_transport_error(dns.value) is False


# ── one POST as one Agent Job ────────────────────────────────────────────────

def test_model_call_runs_on_the_agent_and_leaves_no_secret_behind(env):
    agent = CurlAgent(env, "agt_api", ok_chat("from the agent"))
    reply = provider_api._call_openai(BASE, "glm", KEY, [{"role": "user", "content": "hi"}], 30,
                                      "reply", "d", {"type": "object"}, False, post=transport())
    assert reply[0] == "from the agent"
    job = agent.received[0]
    assert job["command_line"] == "curl -q -K -" and KEY not in job["command_line"]
    assert f"Bearer {KEY}" in job["stdin_text"] and f'url = "{BASE}/chat/completions"' in job["stdin_text"]
    assert job["cwd"].startswith("/tmp/flowgate/job_")
    row = rows(env)[0]
    assert row["status"] == "DONE" and row["stdin_text"] == "" and row["command_line"] == ""
    assert row["stdout"] is None and row["retrieval_state"] == "collected" and row["scrubbed_at"]


def test_a_long_limit_reaches_the_agent_curl_unshortened(env):
    """F155: an evaluation target limit of 60 minutes travels the path AI Evaluation uses
    (connection_test.execute_prompt -> probe_transport -> the real queue) to the Agent's curl;
    no curl timer (max-time or connect-timeout) is shorter than it."""
    from flowgate.ai.providers import connection_test
    agent = CurlAgent(env, "agt_api", ok_chat("long call"))
    subject = NS(exec_type="api", exec_location="remote", target_agent_id="agt_api", owner_user_id=None,
                 scope="system", kind="openai", api_base_url=BASE, api_model="glm", credential=KEY)
    outcome = connection_test.execute_prompt(subject, "hi", rt.ProbeHandle(), 3600)
    assert (outcome.kind, outcome.text) == (rt.PROBE_OK, "long call")
    job = agent.received[0]
    lines = job["stdin_text"].splitlines()
    assert "max-time = 3600" in lines and "connect-timeout = 3600" in lines
    timers = [int(line.split("=")[1]) for line in lines if line.split(" = ")[0] in ("max-time", "connect-timeout")]
    assert min(timers) == 3600
    assert job["timeout_seconds"] == 3600 + remote_api.AGENT_MARGIN_SEC


def test_windows_agent_gets_curl_exe(env):
    agent = CurlAgent(env, "agt_win", ok_chat())
    transport(target="agt_win")(BASE + "/chat/completions", {"Authorization": "Bearer x"}, {"m": 1}, 10)
    assert agent.received[0]["command_line"] == "curl.exe -q -K -"


def test_http_errors_from_the_agent_keep_the_connection_test_causes(env):
    CurlAgent(env, "agt_api", lambda job, config: (401, 0, '{"error":"invalid key"}'))
    outcome = provider_api.probe_api_completion(
        kind="openai", base_url=BASE, model="glm", credential=KEY, prompt="hi", timeout=10,
        handle=rt.ProbeHandle(), post=transport())
    assert outcome.kind == rt.PROBE_AUTH_FAILED


def test_anthropic_call_goes_to_messages_with_the_key_header(env):
    answer = json.dumps({"content": [{"type": "text", "text": "claude via agent"}]})
    agent = CurlAgent(env, "agt_api", lambda job, config: (200, 0, answer))
    outcome = provider_api.probe_api_completion(
        kind="claude", base_url="https://api.anthropic.com", model="claude-sonnet-5-5", credential=KEY,
        prompt="hi", timeout=10, handle=rt.ProbeHandle(), post=transport())
    assert (outcome.kind, outcome.text) == (rt.PROBE_OK, "claude via agent")
    config = agent.received[0]["stdin_text"]
    assert 'url = "https://api.anthropic.com/v1/messages"' in config and f'header = "x-api-key: {KEY}"' in config


def test_curl_failure_on_the_agent_is_a_transport_failure(env):
    CurlAgent(env, "agt_api", lambda job, config: (None, 6, ""))
    outcome = provider_api.probe_api_completion(
        kind="openai", base_url=BASE, model="glm", credential=KEY, prompt="hi", timeout=10,
        handle=rt.ProbeHandle(), post=transport())
    assert outcome.kind == rt.PROBE_TRANSPORT_FAILED


@pytest.mark.parametrize("target,code,reason", [
    ("agt_noapi", provider_remote.UNAVAILABLE, remote_api.CAPABILITY_MISSING),
    ("agt_off", provider_remote.OFFLINE, "agent_offline"),
    (None, provider_remote.UNASSIGNED, "no_target_agent"),
    ("agt_mine", provider_remote.UNAVAILABLE, "agent_not_found"),   # another owner's Agent
])
def test_unusable_agent_fails_before_any_job(env, target, code, reason):
    with pytest.raises(remote_api.RemoteApiError) as exc:
        transport(target=target)(BASE, {}, {}, 10)
    assert (exc.value.code, exc.value.reason) == (code, reason)
    assert rows(env) == []
    outcome = provider_api.probe_api_completion(
        kind="openai", base_url=BASE, model="m", credential=KEY, prompt="hi", timeout=10,
        handle=rt.ProbeHandle(), post=transport(target=target))
    assert outcome.kind == rt.PROBE_LAUNCH_FAILED and outcome.detail.startswith(code)


def test_cancel_while_queued_cancels_the_job(env):
    cancel = threading.Event()
    with pytest.raises(rt.ProbeCancelled):
        transport(cancelled=cancel.is_set, on_job=lambda info: cancel.set())(BASE, {}, {}, 10)
    row = rows(env)[0]
    assert row["status"] == "CANCELLED" and row["stdin_text"] == ""


def test_job_nobody_claims_ends_as_no_claim(env):
    def jump(info):
        env.clock.jump(jobs.AI_CLAIM_WAIT_SECONDS + 5)
    with pytest.raises(remote_api.RemoteApiError) as exc:
        transport(on_job=jump)(BASE, {}, {}, 10)
    assert exc.value.code == provider_remote.NO_CLAIM and exc.value.reason == "not_claimed"


# ── run binding ──────────────────────────────────────────────────────────────

def _run(**kw):
    run = {"run_id": "run_0130_" + os.urandom(4).hex(), "project_id": None, "graph_exec_id": None,
           "group_id": None, "token_id": None, "cancel_event": threading.Event(),
           "started_mono": time.monotonic(), "timed_out": False, "issued_to": None}
    run.update(kw)
    return run


def _provider(target="agt_api", **kw):
    return {"id": "aip_remote_api", "name": "Remote API", "exec_type": "api", "kind": "openai",
            "exec_location": "remote", "target_agent_id": target, "api_base_url": BASE, "api_model": "glm", **kw}


def test_precheck_refuses_an_agent_without_ai_api_as_a_remote_final_failure(env):
    run = _run()
    assert remote_api.precheck(_provider(), run) is None
    refused = remote_api.precheck(_provider("agt_noapi"), run)
    assert refused == ("spawn_failed", f"{provider_remote.UNAVAILABLE}: {remote_api.CAPABILITY_MISSING}")
    final = run["remote_final_failure"]
    assert final["code"] == provider_remote.UNAVAILABLE and final["target_agent_id"] == "agt_noapi"


def test_personal_remote_api_runs_only_for_its_owner(env, monkeypatch):
    monkeypatch.setattr(provider_remote, "_binding",
                        lambda provider: {"target_agent_id": "agt_mine", "requester": "usr_owner"})
    assert remote_api.precheck(_provider("agt_mine"), _run(issued_to="usr_owner")) is None
    refused = remote_api.precheck(_provider("agt_mine"), _run(issued_to="usr_other"))
    assert refused == ("spawn_failed", f"{provider_remote.UNAVAILABLE}: requester_not_owner")


def test_run_transport_records_the_job_and_a_failure(env):
    run = _run()
    CurlAgent(env, "agt_api", ok_chat())
    post = remote_api.run_transport(_provider(), run)
    post(BASE + "/chat/completions", {"Authorization": "Bearer x"}, {"m": 1}, 10)
    assert run["remote_job"]["status"] == "DONE" and run["remote_job"]["claimed_agent_id"] == "agt_api"
    assert run["remote_api_jobs"] == 1 and "remote_final_failure" not in run
    run["cancel_event"].set()
    with pytest.raises(rt.ProbeCancelled):
        post(BASE, {}, {}, 10)


def test_run_transport_failure_marks_the_chain_stop(env):
    run = _run()
    post = remote_api.run_transport(_provider("agt_off"), run)
    with pytest.raises(remote_api.RemoteApiError):
        post(BASE, {}, {}, 10)
    assert run["remote_final_failure"]["code"] == provider_remote.OFFLINE


def test_remote_probe_reason_words_the_agent_leg():
    from flowgate.ai.providers import provider_probe
    assert provider_probe._remote_probe_reason("remote_agent_offline: agent_offline") == "remote_agent_offline"
    assert provider_probe._remote_probe_reason(
        "remote_agent_unavailable: ai_api_capability_missing") == "ai_api_capability_missing"
    assert provider_probe._remote_probe_reason("remote_api_curl_missing: curl_not_found_on_agent") == "remote_api_curl_missing"
    assert provider_probe._remote_probe_reason("remote_job_refused: agent_job_forbidden") == "remote_agent_failed"


# ── who may run it ───────────────────────────────────────────────────────────

def test_personal_remote_api_is_runnable_only_with_its_agent():
    from flowgate.account.settings.ai import service
    from flowgate.ai.roles import availability
    row = {"owner_scope": "user", "enabled": 1, "exec_type": "api", "exec_location": "remote",
           "target_agent_id": "agt_mine"}
    assert service.is_personal_runnable(row) and availability._personal_runnable(row)
    assert not service.is_personal_runnable({**row, "target_agent_id": None})
    assert not availability._personal_runnable({**row, "target_agent_id": None})
    # A personal local API is runnable too since F130's later change (test_personal_local_api_0130).


def test_save_needs_an_agent_that_reports_ai_api(env, monkeypatch):
    from flowgate.account.settings.ai import service
    from flowgate.ai.providers.repository import ai_providers
    monkeypatch.setattr(ai_providers, "get_store", lambda: env.store)

    def check(target, existing=None, exec_type="api"):
        incoming = {"id": "p1", "target_agent_id": target}
        rows_ = [{"exec_type": exec_type, "exec_location": "remote"}]
        try:
            service._validate_target_agents(existing or {}, [incoming], rows_, None)
        except service.AiSettingsValidationError as exc:
            return [e["reason"] for e in exc.errors]
        return rows_[0]["target_agent_id"]

    assert check("agt_api") == "agt_api"
    assert check(None) == ["required_for_remote_api"]
    assert check("agt_noapi") == ["target_agent_no_api"]
    assert check("agt_noapi", exec_type="cli") == "agt_noapi"       # remote CLI keeps its old rule
    saved = {"p1": {"exec_type": "api", "exec_location": "remote", "target_agent_id": "agt_noapi"}}
    assert check("agt_noapi", existing=saved) == "agt_noapi"        # unchanged assignment is kept


# ── run-less calls (실행 확인 / AI Evaluation / title) and the periodic supervisor ──

def test_probe_call_survives_a_supervisor_tick_while_the_agent_works(env):
    """A probe id has no run record. The supervisor used to take its Job for an orphan
    mid-flight (cancel requested + retrieval handed over), so every AI Evaluation on a
    remote API connection ended as remote_result_unavailable."""
    from flowgate.ai.invoke.engine.providers import remote_supervisor
    seen = {}

    def answer(job, config):
        remote_supervisor.tick()            # one 15 s tick lands while the Agent runs curl
        row = env.store._fetch_one("SELECT cancel_requested, retrieval_state, retrieval_owner FROM agent_jobs "
                                   "WHERE job_id=?", [job["job_id"]])
        seen.update(row, live=remote_supervisor._live_owner(row["retrieval_owner"]))
        return ok_chat("survived the tick")(job, config)

    CurlAgent(env, "agt_api", answer)
    outcome = provider_api.probe_api_completion(
        kind="openai", base_url=BASE, model="m", credential=KEY, prompt="hi", timeout=10,
        handle=rt.ProbeHandle(), post=remote_api.probe_transport("agt_api", None, None))
    assert seen["live"] is True and not seen["cancel_requested"] and seen["retrieval_state"] == "pending"
    assert outcome.kind == rt.PROBE_OK and outcome.text == "survived the tick"
    row = rows(env)[0]
    assert row["retrieval_state"] == "collected" and row["stdout"] is None
    # Released with the result: the owner is no longer held, so a later orphan is still swept.
    assert jobs.retrieval_held_in_process(row["retrieval_owner"]) is False
    assert remote_supervisor._live_owner(row["retrieval_owner"]) is False


def test_retrieval_hold_is_per_process_and_counted():
    owner = jobs.retrieval_owner_for("probe_hold_0130")
    assert jobs.retrieval_held_in_process(owner) is False
    with jobs.holding_retrieval(owner):
        with jobs.holding_retrieval(owner):
            assert jobs.retrieval_held_in_process(owner) is True
        assert jobs.retrieval_held_in_process(owner) is True
    assert jobs.retrieval_held_in_process(owner) is False
    with pytest.raises(RuntimeError):
        with jobs.holding_retrieval(owner):
            raise RuntimeError("watch failed")
    assert jobs.retrieval_held_in_process(owner) is False
    # An owner written by another process is never "held here".
    assert jobs.retrieval_held_in_process("proc_previous:probe_hold_0130") is False
