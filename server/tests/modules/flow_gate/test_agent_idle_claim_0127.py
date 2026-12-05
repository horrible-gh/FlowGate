"""An idle claim poll is cheap, and stays exact where it matters.

An Agent with nothing to do polls ``/agent/jobs/claim`` several times a second. Each of
those polls used to rewrite ``agents.last_claim_poll_at`` and run the whole reclaim pass
(two reads and four UPDATE statements over ``agent_jobs``). Now:

- the reclaim pass is skipped while no Job is NEW / CLAIMED / STARTED (it is a no-op then),
  and runs exactly as before as soon as one is;
- the poll stamp is rewritten at most every ``CLAIM_POLL_STAMP_SECONDS`` -- except when a
  newer stamp changes the claim_wait_cause verdict (a refused claim, or an AI-run Job queued
  for this Agent since the stamp), in which case it is written at once.

Real SQLite schema (full migration chain) and the real AgentJobService.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

os.environ.setdefault("TESTING", "1")
os.environ.setdefault("FLOWGATE_AGENT_PEPPER", "test-only-pepper")
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from flowgate.ai.agents import jobs  # noqa: E402
from flowgate.ai.agents.registry import AgentError, digest  # noqa: E402

T0 = datetime(2026, 12, 4, 1, 0, 0, tzinfo=timezone.utc)
WAIT = jobs.AI_CLAIM_WAIT_SECONDS
STAMP = jobs.CLAIM_POLL_STAMP_SECONDS


class Store:
    """SQLite store (same shape as test_agent_jobs_0636.Store) that records every statement."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=5, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.lock = threading.RLock()
        self.seen = []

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

    def _run(self, sql, params):
        self.seen.append(" ".join(sql.split()))
        return self.db.execute(sql, params or [])

    def _execute(self, sql, params=None):
        return self._run(sql, params)

    def _execute_affected(self, sql, params=None):
        return self._run(sql, params).rowcount

    def _fetch_one(self, sql, params=None):
        cur = self._run(sql, params)
        row = cur.fetchone()
        return dict(zip([c[0] for c in cur.description], row)) if row else None

    def _fetch_all(self, sql, params=None):
        cur = self._run(sql, params)
        return [dict(zip([c[0] for c in cur.description], r)) for r in cur.fetchall()]


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t

    def at(self, seconds):
        self.t = T0 + timedelta(seconds=seconds)


def _iso(seconds):
    return (T0 + timedelta(seconds=seconds)).isoformat(timespec="seconds").replace("+00:00", "Z")


def add_agent(store, aid):
    ts = "2026-01-01T00:00:00Z"
    store._execute(
        """INSERT INTO agents(agent_id,name,enabled,location,connection_mode,
           configured_ai_cli,reported_ai_cli,reported_ai_api,reported_storage,
           protocol_version,protocol_compatibility,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [aid, aid, True, "remote", "agent_pull", True, True, False, False, 1, "compatible", ts, ts],
    )
    credential = "agc_" + aid
    store._execute(
        """INSERT INTO agent_credentials(credential_id,agent_id,credential_digest,pepper_id,issued_at)
           VALUES(?,?,?,?,?)""",
        ["cred_" + aid, aid, digest("agent_credential", credential), "test", ts],
    )
    return credential


def heartbeat(store, aid, seconds):
    store._execute("UPDATE agent_credentials SET last_heartbeat_at=? WHERE agent_id=?", [_iso(seconds), aid])


@pytest.fixture
def env(migrated_sqlite_db, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(jobs, "_now", clock)
    store = Store(str(migrated_sqlite_db("agent_idle_claim_0127.sqlite")))
    cred = add_agent(store, "agt_a")
    yield store, jobs.AgentJobService(store), cred, clock
    store.db.close()


def ai_job(svc, job_id, target="agt_a"):
    return svc.enqueue_remote_cli(command_line="claude -p", stdin_text="prompt", cwd="/tmp/" + job_id,
                                  timeout_seconds=600, job_id=job_id, attempt_id="1",
                                  target_agent_id=target, ai_run_id="run_" + job_id,
                                  retrieval_owner=jobs.retrieval_owner_for("run_" + job_id))


def plain_job(svc, job_id, target="agt_a"):
    return svc.enqueue_remote_cli(command_line="echo hi", stdin_text="", cwd="/tmp/" + job_id,
                                  timeout_seconds=600, job_id=job_id, attempt_id="1", target_agent_id=target)


def poll_at(store, aid="agt_a"):
    return store._fetch_one("SELECT last_claim_poll_at FROM agents WHERE agent_id=?", [aid])["last_claim_poll_at"]


def job(store, job_id):
    return store._fetch_one("SELECT * FROM agent_jobs WHERE job_id=?", [job_id])


def stamp(seconds):
    return jobs._stamp(T0 + timedelta(seconds=seconds))


# -- the reclaim pass -----------------------------------------------------------

def test_idle_claim_runs_no_job_update_and_no_stage_scan(env):
    store, svc, cred, clock = env
    assert svc.claim(cred) is None
    clock.at(1)
    store.seen.clear()
    assert svc.claim(cred) is None
    job_writes = [sql for sql in store.seen if sql.startswith("UPDATE agent_jobs")]
    assert job_writes == []
    assert not any("ai_run_id IS NOT NULL" in sql and sql.startswith("SELECT job_id") for sql in store.seen)
    # the one probe that stands in for the pass
    assert sum("status IN ('NEW','CLAIMED','STARTED') LIMIT 1" in sql for sql in store.seen) == 1


def test_idle_claim_with_only_terminal_jobs_is_still_idle(env):
    store, svc, cred, clock = env
    plain_job(svc, "job_done")
    held = svc.claim(cred)["job"]
    svc.started(cred, "job_done", "1", held["lease_token"])
    svc.report(cred, "job_done", "1", held["lease_token"],
               {"status": "DONE", "exit_code": 0, "stdout": "", "stderr": "", "stdout_truncated": False,
                "stderr_truncated": False, "diagnostics": None, "end_reason": None,
                "duration_seconds": 0.1, "reported_at": stamp(0)})
    clock.at(500)
    store.seen.clear()
    assert svc.claim(cred) is None
    assert [sql for sql in store.seen if sql.startswith("UPDATE agent_jobs")] == []


def test_expired_legacy_lease_is_still_requeued_by_the_next_claim(env):
    store, svc, cred, clock = env
    cred_b = add_agent(store, "agt_b")
    plain_job(svc, "job_l", target=None)
    assert svc.claim(cred)["job"]["job_id"] == "job_l"
    clock.at(jobs.LEASE_TTL_SECONDS + 1)
    again = svc.claim(cred_b)                          # CLAIMED lease expired -> NEW -> handed out again
    assert again["job"]["job_id"] == "job_l"
    assert job(store, "job_l")["lease_owner_agent_id"] == "agt_b"


def test_started_legacy_job_with_an_expired_lease_still_fails_on_the_next_claim(env):
    store, svc, cred, clock = env
    plain_job(svc, "job_s")
    held = svc.claim(cred)["job"]
    svc.started(cred, "job_s", "1", held["lease_token"])
    clock.at(jobs.LEASE_TTL_SECONDS + 1)
    assert svc.claim(cred) is None
    row = job(store, "job_s")
    assert (row["status"], row["end_reason"]) == ("FAILED", "lease_expired")


def test_ai_job_past_the_claim_limit_is_still_cancelled_by_any_agents_claim(env):
    store, svc, cred, clock = env
    add_agent(store, "agt_b")
    ai_job(svc, "job_t", target="agt_b")               # agt_b never polls
    clock.at(WAIT + 1)
    assert svc.claim(cred) is None                     # agt_a's poll drives the stage limit
    row = job(store, "job_t")
    assert (row["status"], row["end_reason"], row["terminal_cause"]) == ("CANCELLED", "not_claimed", "claim_timeout")


# -- the poll stamp ---------------------------------------------------------------

def test_poll_stamp_is_rewritten_only_after_the_interval(env):
    store, svc, cred, clock = env
    assert svc.claim(cred) is None
    assert poll_at(store) == stamp(0)
    for seconds in (0.25, 3, STAMP - 0.5):
        clock.at(seconds)
        assert svc.claim(cred) is None
        assert poll_at(store) == stamp(0)
    clock.at(STAMP)
    assert svc.claim(cred) is None
    assert poll_at(store) == stamp(STAMP)


def test_fresh_stamp_never_changes_the_stored_value(env):
    store, svc, cred, clock = env
    assert svc.claim(cred) is None
    clock.at(1)
    store.seen.clear()
    assert svc.claim(cred) is None
    stamps = [sql for sql in store.seen if sql.startswith("UPDATE agents")]
    assert stamps == ["UPDATE agents SET last_claim_poll_at=last_claim_poll_at WHERE agent_id=?"]
    assert poll_at(store) == stamp(0)


def test_stamp_ahead_of_the_clock_is_rewritten(env):
    store, svc, cred, clock = env
    store._execute("UPDATE agents SET last_claim_poll_at=? WHERE agent_id='agt_a'", [stamp(3600)])
    clock.at(1)
    assert svc.claim(cred) is None
    assert poll_at(store) == stamp(1)


def test_good_poll_right_after_a_refusal_is_stamped_at_once(env):
    store, svc, cred, clock = env
    assert svc.claim(cred) is None                     # stamp at T0
    store._execute("UPDATE agents SET reported_ai_cli=FALSE WHERE agent_id='agt_a'")
    clock.at(2)
    with pytest.raises(AgentError):
        svc.claim(cred)
    store._execute("UPDATE agents SET reported_ai_cli=TRUE WHERE agent_id='agt_a'")
    clock.at(3)
    assert svc.claim(cred) is None                     # inside the interval, but newer than the refusal
    assert poll_at(store) == stamp(3)
    clock.at(4)
    ai_job(svc, "job_r")
    heartbeat(store, "agt_a", WAIT)
    clock.at(WAIT + 5)
    svc.advance_ai_jobs()
    assert job(store, "job_r")["claim_wait_cause"] == jobs.CLAIM_WAIT_NO_POLL   # not claim_refused


def test_poll_after_an_ai_job_was_queued_is_stamped_inside_the_interval(env):
    store, svc, cred, clock = env
    assert svc.claim(cred) is None                     # stamp at T0
    clock.at(1)
    plain_job(svc, "job_older")
    clock.at(2)
    ai_job(svc, "job_p")
    clock.at(3)
    assert svc.claim(cred)["job"]["job_id"] == "job_older"   # oldest first; the only slot is now busy
    assert poll_at(store) == stamp(3)
    heartbeat(store, "agt_a", WAIT)
    clock.at(WAIT + 3)
    svc.advance_ai_jobs()
    row = job(store, "job_p")
    assert row["claim_wait_cause"] == jobs.CLAIM_WAIT_POLLED   # the poll at +3 was seen
    assert stamp(3) in row["diagnostics"]


def test_agent_that_really_stopped_polling_is_still_reported_as_stopped(env):
    store, svc, cred, clock = env
    for seconds in (0, 1, 2, 3):
        clock.at(seconds)
        assert svc.claim(cred) is None
    clock.at(4)
    ai_job(svc, "job_n")                               # queued after the last poll; the Agent never polls again
    heartbeat(store, "agt_a", WAIT)
    clock.at(WAIT + 5)
    svc.advance_ai_jobs()
    assert job(store, "job_n")["claim_wait_cause"] == jobs.CLAIM_WAIT_NO_POLL
