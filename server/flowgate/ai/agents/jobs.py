"""Durable Remote CLI jobs for authenticated pull Agents.

Only this service enqueues work. Each mutation uses a conditional update so a stale
owner cannot change an attempt.

a Job created by an AI run carries
``ai_run_id``. Only those Jobs get the extra lifecycle rules -- one claim only (a lease
that expires after claim never returns the Job to NEW), cancel-vs-claim decided by one
conditional update, finite stage limits enforced by the server itself
(``advance_ai_jobs``), result-retrieval ownership and an idempotent body scrub. A Job
without ``ai_run_id`` keeps every rule it had before.
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
import secrets
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps

import sqlalchemy as sa

from flowgate.infra.db import dialect, tables
from flowgate.infra.db.connection import get_store, in_transaction, is_transient_failure
from flowgate.ai.agents.registry import AgentError, AgentService, held_job_predicate, held_job_cutoff
from flowgate.ai.agents.registry import _row as _agent_row
from flowgate.ai.agents.registry import detail as _agent_detail
from flowgate.ai.agents.registry import digest as _agent_digest

_log = logging.getLogger(__name__)

LEASE_TTL_SECONDS = 90
RENEW_AFTER_SECONDS = 30
OUTPUT_LIMIT_BYTES = 1024 * 1024
TERMINAL = frozenset({"DONE", "FAILED", "CANCELLED", "TIMED_OUT", "REJECTED"})
# How often one job operation may run when the database server ends its transaction, the first time included,
# and the random pause between two runs, so that the same rivals do not meet again at once.
JOB_TRANSACTION_ATTEMPTS = 5
JOB_TRANSACTION_PAUSE_SECONDS = (0.05, 0.2)

# AI-run Job stage limits (DEFERRED -> the earlier implementation). They are derived from the Agent
# heartbeat/online window (agent_registry: heartbeat 30s, online TTL 90s) and the lease
# above: an online Agent polls well inside AI_CLAIM_WAIT_SECONDS, a claimed Job must be
# STARTED inside one lease, and a cancel request is seen on the next renew.
AI_CLAIM_WAIT_SECONDS = 120
# A Job waiting for a free slot has its wait stamped again at most this often. It has to stay well below
# AI_CLAIM_WAIT_SECONDS: the rest is the time left to claim the Job once a slot is free.
CAPACITY_WAIT_STAMP_SECONDS = 30
AI_START_WAIT_SECONDS = LEASE_TTL_SECONDS
AI_RUN_GRACE_SECONDS = 60
AI_CANCEL_GRACE_SECONDS = LEASE_TTL_SECONDS
# How long the executor that owns retrieval has, after an Agent's terminal report, to
# read the output before the supervisor takes the retrieval over and scrubs.
AI_RETRIEVAL_GRACE_SECONDS = 300
# Result retrieval states of an AI-run Job.
RETRIEVAL_PENDING = "pending"
RETRIEVAL_COLLECTED = "collected"
RETRIEVAL_HANDED_OVER = "handed_over"
# Terminal causes recorded by the server for AI-run Jobs.
CAUSE_AGENT_REPORT = "agent_report"
CAUSE_SERVER_EXPIRED = "server_expired"
CAUSE_CLAIM_TIMEOUT = "claim_timeout"
CAUSE_SERVER_CANCELLED = "server_cancelled"

# why an AI-run Job ran out of claim wait (``claim_wait_cause``).
# Decided once, at claim_timeout, from what the server saw of the target Agent: its heartbeat
# (online), its last authenticated claim poll and its last refused claim (``agents`` columns
# written by claim()), and the Jobs it currently holds. Checked in this order:
CLAIM_WAIT_AGENT_MISSING = "agent_missing"          # the target Agent row is gone
CLAIM_WAIT_REFUSED = "claim_refused"                # its latest claim call was refused (403 ...)
CLAIM_WAIT_OFFLINE = "agent_offline"                # no heartbeat inside the online window
CLAIM_WAIT_POLLED = "polled_not_taken"              # it polled after the Job was queued, took others
CLAIM_WAIT_BUSY = "agent_busy"                      # online, no poll since queued, holds Jobs (slots full)
CLAIM_WAIT_NO_POLL = "claim_polling_stopped"        # online, no poll since queued, holds nothing

# An idle Agent polls claim several times a second. ``agents.last_claim_poll_at`` only feeds the
# verdict above, so claim() rewrites it at most this often -- except when a newer stamp could
# change that verdict (see ``_poll_stamp_due``), in which case it is written at once.
CLAIM_POLL_STAMP_SECONDS = 10

# Identity of THIS server process for retrieval ownership. A restart gets a new one, so
# an owner written by a previous process is recognisably orphaned.
PROCESS_OWNER_PREFIX = "proc_" + uuid.uuid4().hex

_j = tables.agent_jobs.c
_a = tables.agents.c
_c = tables.agent_credentials.c

_ACTIVE = ("NEW", "CLAIMED", "STARTED")
_CLAIMED = ("CLAIMED", "STARTED")
_AI_TERMINAL = ("DONE", "FAILED", "CANCELLED", "TIMED_OUT", "REJECTED")

# cancel_requested / timeout_unlimited / stdout_truncated / stderr_truncated are BOOLEAN on
# PostgreSQL (INTEGER on SQLite, TINYINT(1) on MySQL). They are written and compared only with
# True / False (TRUE / FALSE in SQL text), which all three engines accept. Comparing one with an
# integer literal (0 / 1) is a PostgreSQL parse error (boolean = integer) and failed every claim:
# claim() -> _reclaim() -> _advance_ai() runs it even on an empty queue.
_CANCEL_REQUESTED = _j.cancel_requested == True  # noqa: E712
_NOT_CANCEL_REQUESTED = _j.cancel_requested == False  # noqa: E712
_LIMITED_TIMEOUT = _j.timeout_unlimited == False  # noqa: E712


def retrieval_owner_for(run_id):
    return f"{PROCESS_OWNER_PREFIX}:{run_id}"


# Retrieval owners whose executor is waiting on its Job in this process right now. A run-less
# caller (a remote API probe: run check, AI Evaluation, title) has no ``_runs`` record, so the
# supervisor would otherwise treat its Job as orphaned and hand its result over mid-flight.
_held_owners: dict[str, int] = {}
_held_owners_lock = threading.Lock()


@contextmanager
def holding_retrieval(owner):
    """Mark ``owner`` live in this process from before enqueue until its result is released."""
    owner = str(owner or "")
    with _held_owners_lock:
        _held_owners[owner] = _held_owners.get(owner, 0) + 1
    try:
        yield owner
    finally:
        with _held_owners_lock:
            left = _held_owners.get(owner, 0) - 1
            if left > 0:
                _held_owners[owner] = left
            else:
                _held_owners.pop(owner, None)


def retrieval_held_in_process(owner):
    """True while an executor of this process holds ``owner`` (see ``holding_retrieval``)."""
    owner = str(owner or "")
    if not owner.startswith(PROCESS_OWNER_PREFIX + ":"):
        return False
    with _held_owners_lock:
        return _held_owners.get(owner, 0) > 0


def _now():
    return datetime.now(timezone.utc)


def _stamp(value):
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _hash(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


AUTH_HEADER_PREFIX = "Authorization: Bearer "
AUTH_HEADER_MAX_CHARS = 4096


def _valid_auth_header(value):
    """One printable `Authorization: Bearer <token>` line, as curl -H @file reads it."""
    return (isinstance(value, str) and value.startswith(AUTH_HEADER_PREFIX)
            and len(value) > len(AUTH_HEADER_PREFIX) and len(value) <= AUTH_HEADER_MAX_CHARS
            and value.isascii() and value.isprintable()
            and not any(ch.isspace() for ch in value[len(AUTH_HEADER_PREFIX):]))


def _conflict(code, message):
    raise AgentError(409, code, message)


def _run_again_when_lost(operation):
    """Run a job operation again from its start when the database server ended its transaction.

    Agents, the run that waits for a Job and the supervisor change the same rows at the same time, and the
    server may end one of them (a deadlock; on MySQL/MariaDB also a lock wait or "Record has changed since last
    read"). The whole operation runs again, because its decisions rest on rows read before. It may do nothing
    outside its transaction that must not happen twice. Inside a caller's transaction there is one attempt: that
    transaction is lost as a whole, so only its owner can run it again. SQLite has one attempt too. A refusal
    (``AgentError``) is an answer.
    """
    @wraps(operation)
    def run(self, *args, **kwargs):
        starts_over = self.s.dialect != dialect.SQLITE and not in_transaction()
        attempts = JOB_TRANSACTION_ATTEMPTS if starts_over else 1
        for attempt in range(1, attempts + 1):
            try:
                return operation(self, *args, **kwargs)
            except AgentError:
                raise
            except Exception as exc:
                if attempt == attempts or not is_transient_failure(exc):
                    raise
                _log.info("agent job %s runs again after a lost transaction (%d of %d)",
                          operation.__name__, attempt, attempts)
            time.sleep(random.uniform(*JOB_TRANSACTION_PAUSE_SECONDS))
    return run


class AgentJobService:
    def __init__(self, store=None):
        self.s = store or get_store()

    def _get(self, job_id, attempt_id):
        row = self.s._fetch_one(
            sa.select(tables.agent_jobs).where(_j.job_id == job_id, _j.attempt_id == attempt_id))
        if not row:
            raise AgentError(404, "job_not_found", "Agent Job not found")
        return row

    def _auth(self, credential, *, claim=False):
        identity = AgentService(self.s).authenticate(credential)
        row = self.s._fetch_one(
            sa.select(_a.enabled, _a.location, _a.connection_mode, _a.protocol_version,
                      _a.protocol_compatibility, _a.configured_ai_cli, _a.reported_ai_cli)
            .join(tables.agent_credentials, _c.agent_id == _a.agent_id)
            .where(_c.credential_id == identity["credential_id"], _c.revoked_at.is_(None),
                   _a.agent_id == identity["agent_id"]))
        if not row:
            raise AgentError(401, "unauthorized", "Invalid Agent credential")
        if not row["enabled"]:
            raise AgentError(403, "agent_disabled", "Agent is disabled")
        if (row["location"] != "remote" or row["connection_mode"] != "agent_pull"
                or row["protocol_compatibility"] != "compatible" or row["protocol_version"] != 1):
            raise AgentError(403, "agent_incompatible", "Agent is not a compatible Remote Agent")
        if claim and not row["reported_ai_cli"]:
            raise AgentError(403, "capability_required", "Effective ai_cli capability is required")
        return identity["agent_id"]

    @_run_again_when_lost
    def enqueue_remote_cli(
        self, *, command_line, stdin_text, cwd, timeout_seconds,
        job_id=None, attempt_id=None, target_agent_id=None,
        requested_by_user_id=None, project_id=None,
        ai_run_id=None, graph_exec_id=None, retrieval_owner=None,
        ai_group_id=None, ai_token_id=None, auth_header=None,
    ):
        if not isinstance(command_line, str) or not command_line.strip() or "\n" in command_line or "\r" in command_line:
            raise AgentError(422, "validation_failed", "command_line must be one nonempty line")
        if auth_header is not None and not _valid_auth_header(auth_header):
            raise AgentError(422, "validation_failed", "auth_header must be one Authorization header line")
        if not isinstance(stdin_text, str) or not isinstance(cwd, str) or not cwd:
            raise AgentError(422, "validation_failed", "stdin_text and cwd are required")
        if type(timeout_seconds) is not int or timeout_seconds < 0:
            raise AgentError(422, "validation_failed", "timeout_seconds must be a nonnegative integer")
        job_id = job_id or "job_" + secrets.token_urlsafe(20)
        attempt_id = attempt_id or "att_" + secrets.token_urlsafe(20)
        if (not isinstance(job_id, str) or not job_id or len(job_id) > 96
                or not isinstance(attempt_id, str) or not attempt_id or len(attempt_id) > 96
                or (target_agent_id is not None and (not isinstance(target_agent_id, str) or not target_agent_id))):
            raise AgentError(422, "validation_failed", "Invalid Job identity or target")
        if ai_run_id is not None:
            # An AI run never creates a Job "any Agent of the owner may take".
            if (not isinstance(ai_run_id, str) or not ai_run_id or not target_agent_id
                    or not isinstance(retrieval_owner, str) or not retrieval_owner):
                raise AgentError(422, "validation_failed", "An AI run Job needs a run, a target Agent and an owner")
        if requested_by_user_id is not None:
            if not isinstance(requested_by_user_id, str) or not requested_by_user_id:
                raise AgentError(422, "validation_failed", "A requester identity is required")
            if not self._requester_allowed(requested_by_user_id, project_id):
                raise AgentError(403, "agent_job_forbidden", "Requester cannot access this project")
        if target_agent_id:
            target = AgentService(self.s).get(target_agent_id)
            if target.get("owner_user_id") != requested_by_user_id:
                raise AgentError(403, "agent_job_forbidden", "Agent ownership does not match the requester")
        payload = {"execution_type": "remote_cli", "command_line": command_line,
                   "stdin_text": stdin_text, "cwd": cwd, "timeout_seconds": timeout_seconds,
                   "target_agent_id": target_agent_id}
        # Keep legacy system-job fingerprints stable across the migration.
        if requested_by_user_id is not None or project_id is not None:
            payload.update(requested_by_user_id=requested_by_user_id, project_id=project_id)
        if ai_run_id is not None:
            payload.update(ai_run_id=ai_run_id, graph_exec_id=graph_exec_id)
        if auth_header is not None:
            payload.update(auth_header=auth_header)
        fingerprint = _hash(payload)
        # Zero means no execution deadline on the Agent wire. Hash that logical value
        # above, then preserve the original database CHECK(timeout_seconds>0).
        timeout_unlimited = timeout_seconds == 0
        stored_timeout_seconds = 1 if timeout_unlimited else timeout_seconds
        ts = _stamp(_now())
        with self.s.transaction():
            existing = self.s._fetch_one(
                "SELECT payload_digest,status FROM agent_jobs WHERE job_id=? AND attempt_id=?",
                [job_id, attempt_id],
            )
            if existing:
                if existing["payload_digest"] != fingerprint:
                    _conflict("attempt_payload_conflict", "Attempt payload cannot be overwritten")
                return {"job_id": job_id, "attempt_id": attempt_id, "status": existing["status"], "created": False}
            active = self.s._fetch_one(
                "SELECT 1 AS present FROM agent_jobs WHERE job_id=? AND status IN ('NEW','CLAIMED','STARTED')",
                [job_id],
            )
            if active:
                _conflict("job_attempt_active", "A Job attempt is already active")
            if ai_run_id is None:
                inserted = self.s._execute_affected(
                    """INSERT INTO agent_jobs(job_id,attempt_id,execution_type,command_line,stdin_text,cwd,
                       timeout_seconds,timeout_unlimited,status,target_agent_id,payload_digest,cancel_requested,
                       stdout_truncated,stderr_truncated,created_at,updated_at,requested_by_user_id,project_id,
                       auth_header)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,FALSE,FALSE,FALSE,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                    [job_id, attempt_id, "remote_cli", command_line, stdin_text, cwd,
                     stored_timeout_seconds, timeout_unlimited, "NEW", target_agent_id, fingerprint,
                     ts, ts, requested_by_user_id, project_id, auth_header],
                )
            else:
                inserted = self.s._execute_affected(
                    """INSERT INTO agent_jobs(job_id,attempt_id,execution_type,command_line,stdin_text,cwd,
                       timeout_seconds,timeout_unlimited,status,target_agent_id,payload_digest,cancel_requested,
                       stdout_truncated,stderr_truncated,created_at,updated_at,requested_by_user_id,project_id,
                       ai_run_id,graph_exec_id,retrieval_state,retrieval_owner,ai_group_id,ai_token_id,
                       auth_header)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,FALSE,FALSE,FALSE,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                    [job_id, attempt_id, "remote_cli", command_line, stdin_text, cwd,
                     stored_timeout_seconds, timeout_unlimited, "NEW", target_agent_id, fingerprint,
                     ts, ts, requested_by_user_id, project_id,
                     ai_run_id, graph_exec_id, RETRIEVAL_PENDING, retrieval_owner, ai_group_id, ai_token_id,
                     auth_header],
                )
            if inserted != 1:
                existing = self.s._fetch_one(
                    "SELECT payload_digest,status FROM agent_jobs WHERE job_id=? AND attempt_id=?",
                    [job_id, attempt_id],
                )
                if existing:
                    if existing["payload_digest"] != fingerprint:
                        _conflict("attempt_payload_conflict", "Attempt payload cannot be overwritten")
                    return {"job_id": job_id, "attempt_id": attempt_id,
                            "status": existing["status"], "created": False}
                _conflict("job_attempt_active", "A Job attempt is already active")
        return {"job_id": job_id, "attempt_id": attempt_id, "status": "NEW", "created": True}

    def _requester_allowed(self, user_id, project_id):
        user = self.s._fetch_one(
            sa.select(tables.users.c.is_active, tables.users.c.is_admin).where(tables.users.c.user_id == user_id))
        if not user or not user["is_active"]:
            return False
        if project_id is None:
            return True
        project = self.s._fetch_one(
            sa.select(tables.projects.c.is_active).where(tables.projects.c.project_id == project_id))
        if not project or not project["is_active"]:
            return False
        from flowgate.account.identity.rbac.permission import has_permission
        return bool(user["is_admin"]) or has_permission(user_id, project_id, "project.document.read")

    def _job_allowed(self, row, agent_id):
        agent = self.s._fetch_one(sa.select(_a.owner_user_id).where(_a.agent_id == agent_id))
        if not agent or agent.get("owner_user_id") != row.get("requested_by_user_id"):
            return False
        owner = agent.get("owner_user_id")
        return owner is None or self._requester_allowed(owner, row.get("project_id"))

    def _reclaim(self, ts):
        # Every statement below (and in _advance_ai) only reads or changes NEW / CLAIMED /
        # STARTED Jobs, and a terminal Job never becomes active again. With no active Job
        # the whole pass is a no-op, so an idle claim poll pays one indexed read for it.
        if not self.s._fetch_one(
            sa.select(_j.status.label("present")).where(_j.status.in_(_ACTIVE)).limit(1),
        ):
            return
        # AI-run Jobs are settled first and never re-queued (one claim only).
        self._advance_ai(ts)
        self.s._execute_affected(
            sa.update(tables.agent_jobs)
            .where(_j.status == "CLAIMED", _j.lease_expires_at <= ts, _j.ai_run_id.is_(None))
            .values(status="NEW", lease_owner_agent_id=None, lease_token=None, lease_expires_at=None,
                    claimed_at=None, updated_at=ts))
        self.s._execute_affected(
            sa.update(tables.agent_jobs)
            .where(_j.status == "STARTED", _j.lease_expires_at <= ts, _j.ai_run_id.is_(None))
            .values(status="FAILED", end_reason="lease_expired", diagnostics="Started Agent Job lease expired",
                    finished_at=ts, updated_at=ts))

    # ── AI-run Job lifecycle ─────────────

    def _advance_ai(self, ts):
        """Server-driven stage limits for AI-run Jobs. Idempotent; call inside a transaction.

        NEW past the claim limit -> CANCELLED (input scrubbed). CLAIMED past the start limit
        or STARTED past its timeout + grace -> cancel requested. A claimed Job whose lease
        expired, or whose cancel grace ran out, -> FAILED "remote termination unconfirmed".
        """
        now = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        claim_cut = _stamp(now - timedelta(seconds=AI_CLAIM_WAIT_SECONDS))
        start_cut = _stamp(now - timedelta(seconds=AI_START_WAIT_SECONDS))
        cancel_cut = _stamp(now - timedelta(seconds=AI_CANCEL_GRACE_SECONDS))
        stamp_cut = _stamp(now - timedelta(seconds=CAPACITY_WAIT_STAMP_SECONDS))
        # One conditional update per Job so each carries its own claim_wait_cause; the
        # status='NEW' condition still lets exactly one of this, cancel and claim win.
        facts = {}
        # Every pass locks the waiting rows in the order claim() takes its candidates.
        for row in self.s._fetch_all(
            sa.select(_j.job_id, _j.attempt_id, _j.target_agent_id, _j.created_at, _j.capacity_wait_at)
            .where(_j.ai_run_id.is_not(None), _j.status == "NEW")
            .order_by(_j.created_at, _j.job_id, _j.attempt_id),
        ):
            aid = row.get("target_agent_id")
            agent = _agent_row(self.s, aid, at=now) if aid else None
            if agent:
                info = _agent_detail(agent, at=now)
                if info["online_status"] == "online" and info["running_jobs"] >= info["max_concurrent_jobs"]:
                    # Capacity is ordinary queueing, not a broken claim connection. Keep
                    # the creation order and grant a fresh claim window when slots free.
                    stamped = row.get("capacity_wait_at")
                    if not stamped or str(stamped) <= stamp_cut:
                        self.s._execute_affected(
                            sa.update(tables.agent_jobs)
                            .where(_j.job_id == row["job_id"], _j.attempt_id == row["attempt_id"], _j.status == "NEW",
                                   sa.or_(_j.capacity_wait_at.is_(None), _j.capacity_wait_at <= stamp_cut))
                            .values(capacity_wait_at=ts))
                    continue
            if str(row.get("capacity_wait_at") or row["created_at"]) > claim_cut:
                continue
            cause, note = self._claim_wait_cause(row, now, facts)
            self.s._execute_affected(
                sa.update(tables.agent_jobs)
                .where(_j.job_id == row["job_id"], _j.attempt_id == row["attempt_id"],
                       _j.ai_run_id.is_not(None), _j.status == "NEW")
                .values(status="CANCELLED", end_reason="not_claimed", terminal_cause=CAUSE_CLAIM_TIMEOUT,
                        claim_wait_cause=cause, diagnostics=note, stdin_text="", auth_header=None,
                        command_line="", retrieval_state=RETRIEVAL_HANDED_OVER, scrubbed_at=ts,
                        finished_at=ts, updated_at=ts))
        self.s._execute_affected(
            sa.update(tables.agent_jobs)
            .where(_j.ai_run_id.is_not(None), _j.status == "CLAIMED", _NOT_CANCEL_REQUESTED,
                   _j.claimed_at <= start_cut)
            .values(cancel_requested=True, cancel_requested_at=ts, updated_at=ts))
        for row in self.s._fetch_all(
            sa.select(_j.job_id, _j.attempt_id, _j.started_at, _j.timeout_seconds)
            .where(_j.ai_run_id.is_not(None), _j.status == "STARTED", _NOT_CANCEL_REQUESTED, _LIMITED_TIMEOUT)
            .order_by(_j.created_at, _j.job_id, _j.attempt_id),
        ):
            try:
                started = datetime.fromisoformat(str(row["started_at"]).replace("Z", "+00:00"))
            except ValueError:
                started = now
            limit = started + timedelta(seconds=int(row["timeout_seconds"]) + AI_RUN_GRACE_SECONDS)
            if limit <= now:
                self.s._execute_affected(
                    sa.update(tables.agent_jobs)
                    .where(_j.job_id == row["job_id"], _j.attempt_id == row["attempt_id"],
                           _j.status == "STARTED", _NOT_CANCEL_REQUESTED)
                    .values(cancel_requested=True, cancel_requested_at=ts, updated_at=ts))
        self.s._execute_affected(
            sa.update(tables.agent_jobs)
            .where(_j.ai_run_id.is_not(None), _j.status.in_(_CLAIMED),
                   sa.or_(_j.lease_expires_at.is_(None), _j.lease_expires_at <= ts,
                          sa.and_(_CANCEL_REQUESTED, _j.cancel_requested_at.is_not(None),
                                  _j.cancel_requested_at <= cancel_cut)))
            .values(status="FAILED", end_reason="remote_termination_unconfirmed",
                    terminal_cause=CAUSE_SERVER_EXPIRED,
                    diagnostics="AI Job ended without a terminal Agent report",
                    stdin_text="", auth_header=None, command_line="", stdout=None, stderr=None,
                    retrieval_state=RETRIEVAL_HANDED_OVER, scrubbed_at=ts, finished_at=ts, updated_at=ts))

    def _claim_facts(self, agent_id, now):
        """What the server saw of one Agent, for claim_wait_cause. None = no such Agent."""
        r = _agent_row(self.s, agent_id, at=now) if agent_id else None
        if not r:
            return None
        return {"online": _agent_detail(r, at=now)["online_status"] == "online",
                "heartbeat_at": r.get("current_heartbeat_at"),
                "poll_at": r.get("last_claim_poll_at"),
                "refusal_code": r.get("last_claim_refusal_code"),
                "refusal_at": r.get("last_claim_refusal_at"),
                "held": int(r.get("running_jobs") or 0)}

    def _claim_wait_cause(self, job, now, cache):
        """(claim_wait_cause, diagnostics) of a NEW AI-run Job whose claim wait ran out.

        Timestamps written by this service share one format, so they compare as text.
        """
        agent_id = job.get("target_agent_id")
        if agent_id not in cache:
            cache[agent_id] = self._claim_facts(agent_id, now)
        f = cache[agent_id]
        if f is None:
            return CLAIM_WAIT_AGENT_MISSING, "Target Agent not found"
        state = "online" if f["online"] else "offline"
        poll, refusal, queued = f["poll_at"], f["refusal_at"], str(job.get("created_at") or "")
        if refusal and (not poll or str(refusal) > str(poll)):
            return CLAIM_WAIT_REFUSED, (
                f"Agent's last claim was refused: {f['refusal_code']} at {refusal} "
                f"(a refused claim stops the Agent pulling Jobs until it restarts); Agent {state}")
        if not f["online"]:
            return CLAIM_WAIT_OFFLINE, f"Agent offline; last heartbeat {f['heartbeat_at'] or 'never'}"
        if poll and str(poll) >= queued:
            return CLAIM_WAIT_POLLED, (
                f"Agent polled at {poll} but did not take this Job; {f['held']} Job(s) held by the Agent")
        if f["held"]:
            return CLAIM_WAIT_BUSY, (
                f"Agent online but made no claim poll since this Job was queued; {f['held']} Job(s) "
                f"held by the Agent (all slots likely busy); last poll {poll or 'never'}")
        return CLAIM_WAIT_NO_POLL, (
            f"Agent online but made no claim poll since this Job was queued and holds no Job "
            f"(its Job pulling has stopped); last poll {poll or 'never'}")

    @_run_again_when_lost
    def advance_ai_jobs(self):
        """Apply the AI-run stage limits now, without waiting for an Agent request.

        Bodies of terminal Jobs whose retrieval is already settled (collected / handed
        over) are scrubbed in the same pass, so a late output never outlives one poll.
        """
        with self.s.transaction():
            ts = _stamp(_now())
            self._advance_ai(ts)
            self._scrub(ts)

    def get_ai_job(self, job_id, attempt_id):
        """Metadata of one AI-run Job; never the input or output bodies."""
        row = self.s._fetch_one(
            sa.select(_j.job_id, _j.attempt_id, _j.status, _j.target_agent_id, _j.lease_owner_agent_id,
                      _j.cancel_requested, _j.child_exit_code, _j.end_reason, _j.terminal_cause,
                      _j.retrieval_state, _j.ai_run_id, _j.graph_exec_id, _j.cwd, _j.created_at, _j.claimed_at,
                      _j.started_at, _j.finished_at, _j.scrubbed_at, _j.fenced_at, _j.ai_token_id,
                      _j.ai_group_id, _j.retrieval_deadline_at, _j.claim_wait_cause)
            .where(_j.job_id == job_id, _j.attempt_id == attempt_id, _j.ai_run_id.is_not(None)))
        if not row:
            raise AgentError(404, "job_not_found", "Agent Job not found")
        return row

    @_run_again_when_lost
    def cancel_ai_job(self, job_id, attempt_id):
        """Cancel an AI-run Job: a NEW Job ends at once; a claimed one is asked to stop.

        The NEW branch and claim() are both conditional on status='NEW' (claim also on
        cancel_requested=FALSE), so exactly one of them wins.
        """
        with self.s.transaction():
            ts = _stamp(_now())
            won = self.s._execute_affected(
                sa.update(tables.agent_jobs)
                .where(_j.job_id == job_id, _j.attempt_id == attempt_id, _j.ai_run_id.is_not(None),
                       _j.status == "NEW")
                .values(status="CANCELLED", end_reason="cancelled_before_claim",
                        terminal_cause=CAUSE_SERVER_CANCELLED, cancel_requested=True, cancel_requested_at=ts,
                        stdin_text="", auth_header=None, command_line="",
                        retrieval_state=RETRIEVAL_HANDED_OVER, scrubbed_at=ts, finished_at=ts, updated_at=ts))
            if won != 1:
                self.s._execute_affected(
                    sa.update(tables.agent_jobs)
                    .where(_j.job_id == job_id, _j.attempt_id == attempt_id, _j.ai_run_id.is_not(None),
                           _j.status.in_(_CLAIMED))
                    .values(cancel_requested=True,
                            cancel_requested_at=sa.func.coalesce(_j.cancel_requested_at, ts), updated_at=ts))
            row = self.s._fetch_one(
                sa.select(_j.status, _j.cancel_requested)
                .where(_j.job_id == job_id, _j.attempt_id == attempt_id))
            return {"status": row["status"] if row else None,
                    "cancel_requested": bool(row and row["cancel_requested"]), "cancelled_unclaimed": won == 1}

    @_run_again_when_lost
    def collect_ai_result(self, job_id, attempt_id, owner):
        """Read a terminal AI-run Job's output once, as its retrieval owner, then scrub it.

        Returns the Job metadata plus ``collected``. Output is returned only when this
        caller still owned retrieval; otherwise ``collected`` is False and the bodies are
        None, so an empty result is never mistaken for a real one.
        """
        with self.s.transaction():
            row = self._get(job_id, attempt_id)
            if not row.get("ai_run_id") or row["status"] not in TERMINAL:
                raise AgentError(409, "job_not_terminal", "AI Job is not terminal")
            ts = _stamp(_now())
            won = 0
            # ``== None`` would render as IS NULL and match a row without an owner.
            if (owner is not None and row.get("retrieval_state") == RETRIEVAL_PENDING
                    and row.get("retrieval_owner") == owner):
                won = self.s._execute_affected(
                    sa.update(tables.agent_jobs)
                    .where(_j.job_id == job_id, _j.attempt_id == attempt_id,
                           _j.retrieval_state == RETRIEVAL_PENDING, _j.retrieval_owner == owner)
                    .values(retrieval_state=RETRIEVAL_COLLECTED, stdout=None, stderr=None, stdin_text="",
                            auth_header=None, command_line="", scrubbed_at=ts, updated_at=ts))
            result = {key: row.get(key) for key in (
                "job_id", "attempt_id", "status", "target_agent_id", "lease_owner_agent_id",
                "child_exit_code", "end_reason", "terminal_cause", "duration_seconds",
                "claimed_at", "started_at", "finished_at", "diagnostics", "claim_wait_cause")}
            result["collected"] = won == 1
            result["stdout"] = row.get("stdout") if won == 1 else None
            result["stderr"] = row.get("stderr") if won == 1 else None
            result["stdout_truncated"] = bool(row.get("stdout_truncated"))
            result["stderr_truncated"] = bool(row.get("stderr_truncated"))
            return result

    @_run_again_when_lost
    def release_ai_retrieval(self, job_id, attempt_id, owner):
        """The executor's finally: give up retrieval (if still held) and scrub. Idempotent."""
        with self.s.transaction():
            ts = _stamp(_now())
            if owner is not None:  # as in collect_ai_result
                self.s._execute_affected(
                    sa.update(tables.agent_jobs)
                    .where(_j.job_id == job_id, _j.attempt_id == attempt_id, _j.ai_run_id.is_not(None),
                           _j.retrieval_state == RETRIEVAL_PENDING, _j.retrieval_owner == owner)
                    .values(retrieval_state=RETRIEVAL_HANDED_OVER, updated_at=ts))
            self._scrub(ts, job_id=job_id, attempt_id=attempt_id)

    def _scrub(self, ts, *, job_id=None, attempt_id=None):
        """Empty bodies of terminal AI-run Jobs whose retrieval is settled. Metadata stays."""
        where = [_j.ai_run_id.is_not(None), _j.status.in_(_AI_TERMINAL),
                 _j.retrieval_state.in_((RETRIEVAL_COLLECTED, RETRIEVAL_HANDED_OVER)), _j.scrubbed_at.is_(None)]
        if job_id is not None:
            where += [_j.job_id == job_id, _j.attempt_id == attempt_id]
        return self.s._execute_affected(
            sa.update(tables.agent_jobs).where(*where)
            .values(stdout=None, stderr=None, stdin_text="", auth_header=None, command_line="",
                    scrubbed_at=ts, updated_at=ts))

    @_run_again_when_lost
    def sweep_orphaned_ai_jobs(self, is_live_owner=None):
        """Settle AI-run Jobs whose retrieval owner is gone or out of time.

        ``is_live_owner(owner)`` says whether the executor named by ``owner`` still runs.
        It defaults to "written by this process" (startup: every earlier owner is gone);
        the periodic supervisor passes "this process AND that run is still live here",
        so a run that vanished inside this process is recognised too.

        For a gone owner: NEW Jobs are cancelled (input scrubbed), claimed ones are asked
        to stop and their retrieval is handed over (the stage limits then end them),
        terminal ones are handed over. A terminal Job whose retrieval deadline passed is
        handed over even while its owner lives. Every hand-over is conditional on the
        owner and state read here, so it never races a live owner's collect into losing
        a result it is entitled to. Settled bodies are scrubbed. Returns Jobs touched.
        """
        live = is_live_owner or (lambda owner: str(owner or "").startswith(PROCESS_OWNER_PREFIX + ":"))
        touched = 0
        with self.s.transaction():
            ts = _stamp(_now())
            self._advance_ai(ts)
            rows = self.s._fetch_all(
                sa.select(_j.job_id, _j.attempt_id, _j.status, _j.retrieval_owner, _j.retrieval_state,
                          _j.retrieval_deadline_at)
                .where(_j.ai_run_id.is_not(None),
                       sa.or_(_j.status.in_(_ACTIVE), _j.retrieval_state == RETRIEVAL_PENDING))
                .order_by(_j.created_at, _j.job_id, _j.attempt_id))
            for row in rows:
                owner = row.get("retrieval_owner")
                pending = row.get("retrieval_state") == RETRIEVAL_PENDING
                overdue = bool(pending and row["status"] in TERMINAL and row.get("retrieval_deadline_at")
                               and str(row["retrieval_deadline_at"]) <= ts)
                if not overdue and live(owner):
                    continue
                won = 0
                if row["status"] == "NEW":
                    won = self.s._execute_affected(
                        sa.update(tables.agent_jobs)
                        .where(_j.job_id == row["job_id"], _j.attempt_id == row["attempt_id"], _j.status == "NEW")
                        .values(status="CANCELLED", end_reason="cancelled_before_claim",
                                terminal_cause=CAUSE_SERVER_CANCELLED, cancel_requested=True,
                                cancel_requested_at=ts, stdin_text="", auth_header=None, command_line="",
                                retrieval_state=RETRIEVAL_HANDED_OVER, scrubbed_at=ts, finished_at=ts,
                                updated_at=ts))
                    touched += won
                if won:
                    continue
                if row["status"] in ("NEW", "CLAIMED", "STARTED"):
                    # A claim that won against the NEW cancel above lands here: the claimed
                    # Job is asked to stop instead (one of the two always holds).
                    touched += self.s._execute_affected(
                        sa.update(tables.agent_jobs)
                        .where(_j.job_id == row["job_id"], _j.attempt_id == row["attempt_id"],
                               _j.status.in_(_CLAIMED),
                               sa.func.coalesce(_j.retrieval_owner, "") == (owner or ""))
                        .values(cancel_requested=True,
                                cancel_requested_at=sa.func.coalesce(_j.cancel_requested_at, ts),
                                retrieval_state=RETRIEVAL_HANDED_OVER, updated_at=ts))
                elif pending:
                    touched += self.s._execute_affected(
                        sa.update(tables.agent_jobs)
                        .where(_j.job_id == row["job_id"], _j.attempt_id == row["attempt_id"],
                               _j.retrieval_state == RETRIEVAL_PENDING,
                               sa.func.coalesce(_j.retrieval_owner, "") == (owner or ""))
                        .values(retrieval_state=RETRIEVAL_HANDED_OVER, updated_at=ts))
            touched += self._scrub(ts)
        return touched

    # -- settlement ("settlement"): terminal AND, for an unconfirmed end, fenced --

    _UNSETTLED = sa.or_(_j.status.in_(_ACTIVE),
                        sa.and_(_j.terminal_cause == CAUSE_SERVER_EXPIRED, _j.fenced_at.is_(None)))

    def unsettled_ai_jobs(self, *, ai_run_id=None, graph_exec_ids=None, group_id=None):
        """AI-run Jobs not yet settled, for one run, a set of Graph executions or a group.

        Settled means terminal and -- when the server expired it without an Agent report
        -- its run token fenced (``fenced_at``). Metadata only, never bodies.
        """
        clauses = []
        if ai_run_id:
            clauses.append(_j.ai_run_id == str(ai_run_id))
        execs = [str(e) for e in (graph_exec_ids or ()) if e]
        if execs:
            clauses.append(_j.graph_exec_id.in_(execs))
        if group_id:
            clauses.append(sa.and_(_j.ai_group_id == str(group_id), _j.graph_exec_id.is_(None)))
        if not clauses:
            return []
        return self.s._fetch_all(
            sa.select(_j.job_id, _j.attempt_id, _j.status, _j.terminal_cause, _j.ai_run_id, _j.graph_exec_id,
                      _j.ai_group_id, _j.ai_token_id, _j.retrieval_owner, _j.fenced_at)
            .where(_j.ai_run_id.is_not(None), self._UNSETTLED, sa.or_(*clauses)))

    def unsettled_ai_run_ids(self):
        """Every AI run that still has an unsettled remote Job (restart recovery input)."""
        return self.s._fetch_all(
            sa.select(_j.ai_run_id, sa.func.min(_j.ai_group_id).label("ai_group_id"),
                      sa.func.min(_j.graph_exec_id).label("graph_exec_id"),
                      sa.func.min(_j.ai_token_id).label("ai_token_id"))
            .where(_j.ai_run_id.is_not(None), self._UNSETTLED).group_by(_j.ai_run_id))

    def unfenced_expired_ai_jobs(self):
        """Server-expired Jobs whose run token is not fenced yet (revocation retry input)."""
        return self.s._fetch_all(
            sa.select(_j.job_id, _j.attempt_id, _j.ai_run_id, _j.ai_token_id)
            .where(_j.ai_run_id.is_not(None), _j.terminal_cause == CAUSE_SERVER_EXPIRED, _j.fenced_at.is_(None)))

    @_run_again_when_lost
    def mark_fenced(self, *, ai_run_id=None, token_id=None, job_id=None, attempt_id=None):
        """Record that the run token of these Jobs is revoked (or never existed). Idempotent."""
        ts = _stamp(_now())
        if job_id is not None:
            return self.s._execute_affected(
                sa.update(tables.agent_jobs)
                .where(_j.job_id == job_id, _j.attempt_id == attempt_id, _j.ai_run_id.is_not(None))
                .values(fenced_at=sa.func.coalesce(_j.fenced_at, ts), updated_at=ts))
        clauses = []
        if ai_run_id:
            clauses.append(_j.ai_run_id == str(ai_run_id))
        if token_id:
            clauses.append(_j.ai_token_id == str(token_id))
        if not clauses:
            return 0
        return self.s._execute_affected(
            sa.update(tables.agent_jobs).where(_j.ai_run_id.is_not(None), sa.or_(*clauses))
            .values(fenced_at=sa.func.coalesce(_j.fenced_at, ts), updated_at=ts))

    def _note_claim_refusal(self, credential, exc):
        """Remember a refused claim on the Agent row. The claim's own transaction
        rolled back, so this is a separate one. Best effort: never masks the refusal."""
        if not 400 <= int(exc.status or 0) < 500:
            return
        if not isinstance(credential, str) or not credential.startswith("agc_"):
            return
        try:
            key = _agent_digest("agent_credential", credential)
            with self.s.transaction():
                ts = _stamp(_now())
                self.s._execute_affected(
                    sa.update(tables.agents)
                    .where(_a.agent_id == sa.select(_c.agent_id)
                           .where(_c.credential_digest == key, _c.revoked_at.is_(None)).scalar_subquery())
                    .values(last_claim_refusal_code=str(exc.code)[:64], last_claim_refusal_at=ts))
        except Exception:
            _log.warning("agent claim refusal %s could not be recorded", exc.code, exc_info=True)

    def claim(self, credential):
        try:
            return self._claim(credential)
        except AgentError as exc:
            self._note_claim_refusal(credential, exc)
            raise

    def _poll_stamp_due(self, agent_id, seen, ts):
        """Whether this authenticated poll must rewrite ``agents.last_claim_poll_at``.

        The stamp only feeds ``_claim_wait_cause``. It is rewritten when it is missing, older
        than CLAIM_POLL_STAMP_SECONDS (or ahead of this clock), not newer than the last refused
        claim, or older than a NEW AI-run Job waiting for this Agent -- the cases in which a
        newer stamp changes the verdict. Any other poll leaves the verdict as it is.
        """
        poll = (seen or {}).get("last_claim_poll_at")
        if not poll:
            return True
        poll = str(poll)
        now = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if not _stamp(now - timedelta(seconds=CLAIM_POLL_STAMP_SECONDS)) < poll <= ts:
            return True
        refusal = seen.get("last_claim_refusal_at")
        if refusal and str(refusal) >= poll:
            return True
        return bool(self.s._fetch_one(
            sa.select(_j.status.label("present"))
            .where(_j.status == "NEW", _j.target_agent_id == agent_id, _j.ai_run_id.is_not(None),
                   _j.created_at > poll)
            .limit(1)))

    @_run_again_when_lost
    def _claim(self, credential):
        with self.s.transaction():
            agent_id = self._auth(credential, claim=True)
            ts = _stamp(_now())
            lock = " FOR UPDATE" if self.s.dialect != dialect.SQLITE else ""
            # Lock this Agent first, whether or not the poll stamp is rewritten: claims of one
            # Agent stay serialized and every claim still takes the Agent row before any Job
            # row (_reclaim), as when the stamp was written on every poll.
            seen = self.s._fetch_one(
                "SELECT last_claim_poll_at,last_claim_refusal_at FROM agents WHERE agent_id=?" + lock, [agent_id])
            if self._poll_stamp_due(agent_id, seen, ts):
                # an authenticated poll, kept so a claim timeout can tell "the Agent
                # stopped polling" from "it polled and did not take the Job".
                self.s._execute_affected("UPDATE agents SET last_claim_poll_at=? WHERE agent_id=?", [ts, agent_id])
            elif not lock:
                # SQLite has no row lock: keep opening the write transaction here, before the
                # capacity read, as the unconditional stamp did. The value does not change.
                self.s._execute_affected(
                    "UPDATE agents SET last_claim_poll_at=last_claim_poll_at WHERE agent_id=?", [agent_id])
            self._reclaim(ts)
            # This Agent is locked until commit (see above). Current/locking reads
            # also avoid a stale MySQL REPEATABLE READ snapshot from authentication.
            capacity = self.s._fetch_one("SELECT max_concurrent_jobs FROM agents WHERE agent_id=?" + lock, [agent_id])
            held = self.s._fetch_all(
                "SELECT job_id,attempt_id FROM agent_jobs WHERE lease_owner_agent_id=? AND "
                + held_job_predicate() + lock, [agent_id, held_job_cutoff(_now())])
            if len(held) >= capacity["max_concurrent_jobs"]:
                return None
            candidates = self.s._fetch_all(
                """SELECT j.* FROM agent_jobs j JOIN agents a ON a.agent_id=?
                   WHERE j.status='NEW' AND (j.target_agent_id IS NULL OR j.target_agent_id=?)
                   AND ((a.owner_user_id IS NULL AND j.requested_by_user_id IS NULL)
                        OR a.owner_user_id=j.requested_by_user_id)
                   ORDER BY j.created_at,j.job_id,j.attempt_id""",
                [agent_id, agent_id],
            )
            for candidate in candidates:
                if not self._job_allowed(candidate, agent_id):
                    continue
                token = "lsh_" + secrets.token_urlsafe(32)
                expiry = _stamp(_now() + timedelta(seconds=LEASE_TTL_SECONDS))
                won = self.s._execute_affected(
                    """UPDATE agent_jobs SET status='CLAIMED',lease_owner_agent_id=?,lease_token=?,
                       lease_expires_at=?,claimed_at=?,updated_at=?
                       WHERE job_id=? AND attempt_id=? AND status='NEW'
                       AND (target_agent_id IS NULL OR target_agent_id=?)
                       AND (ai_run_id IS NULL OR cancel_requested=FALSE)""",
                    [agent_id, token, expiry, ts, ts, candidate["job_id"], candidate["attempt_id"], agent_id],
                )
                if won == 1:
                    row = self._get(candidate["job_id"], candidate["attempt_id"])
                    job = {"protocol_version": 1, "job_id": row["job_id"],
                           "attempt_id": row["attempt_id"], "execution_type": row["execution_type"],
                           "command_line": row["command_line"], "stdin_text": row["stdin_text"],
                           "cwd": row["cwd"],
                           "timeout_seconds": 0 if row["timeout_unlimited"] else row["timeout_seconds"],
                           "cancel_requested": bool(row["cancel_requested"]),
                           "lease_token": token, "lease_expires_at": expiry}
                    if row.get("auth_header"):
                        # The Agent writes this line to a private file in the Job's working
                        # directory; the prompt only names that file.
                        job["auth_header"] = row["auth_header"]
                    if row.get("ai_run_id") or row.get("auth_header"):
                        # Delivered exactly once (one claim only): the token-bearing input
                        # is not kept after this hand-off ("on receipt").
                        self.s._execute_affected(
                            """UPDATE agent_jobs SET stdin_text='',auth_header=NULL,command_line='',updated_at=?
                               WHERE job_id=? AND attempt_id=?""",
                            [ts, row["job_id"], row["attempt_id"]],
                        )
                    return {"job": job}
            return None

    def _owned(self, row, agent_id, lease_token):
        if not self._job_allowed(row, agent_id):
            raise AgentError(403, "agent_job_forbidden", "Agent cannot execute this user or project job")
        if row["lease_owner_agent_id"] != agent_id or not lease_token or not secrets.compare_digest(
            str(row["lease_token"] or ""), lease_token
        ):
            raise AgentError(403, "lease_owner_mismatch", "Job lease owner or token does not match")

    def _active(self, row, ts):
        if row["status"] not in ("CLAIMED", "STARTED") or not row["lease_expires_at"] or row["lease_expires_at"] <= ts:
            _conflict("lease_inactive", "Job lease is inactive")

    @_run_again_when_lost
    def renew(self, credential, job_id, attempt_id, lease_token):
        with self.s.transaction():
            agent_id = self._auth(credential)
            ts = _stamp(_now())
            self._reclaim(ts)
            row = self._get(job_id, attempt_id)
            self._owned(row, agent_id, lease_token)
            self._active(row, ts)
            expiry = _stamp(_now() + timedelta(seconds=LEASE_TTL_SECONDS))
            # Two clock reads can give the same stamp, so the Job may hold these values already: it is matched,
            # not counted.
            held = (_j.job_id == job_id, _j.attempt_id == attempt_id, _j.status.in_(_CLAIMED),
                    _j.lease_owner_agent_id == agent_id, _j.lease_token == lease_token, _j.lease_expires_at > ts)
            won = self.s._execute_matched(
                sa.update(tables.agent_jobs).where(*held).values(lease_expires_at=expiry, updated_at=ts),
                sa.select(_j.job_id).where(*held))
            if won != 1:
                _conflict("lease_inactive", "Job lease is inactive")
            return {"job_id": job_id, "attempt_id": attempt_id, "status": row["status"],
                    "lease_expires_at": expiry, "renew_after_seconds": RENEW_AFTER_SECONDS,
                    "cancel_requested": bool(row["cancel_requested"])}

    @_run_again_when_lost
    def started(self, credential, job_id, attempt_id, lease_token):
        with self.s.transaction():
            agent_id = self._auth(credential)
            ts = _stamp(_now())
            self._reclaim(ts)
            row = self._get(job_id, attempt_id)
            self._owned(row, agent_id, lease_token)
            self._active(row, ts)
            if row["status"] == "STARTED":
                return {"job_id": job_id, "attempt_id": attempt_id, "status": "STARTED",
                        "started_at": row["started_at"], "idempotent": True,
                        "cancel_requested": bool(row["cancel_requested"])}
            won = self.s._execute_affected(
                sa.update(tables.agent_jobs)
                .where(_j.job_id == job_id, _j.attempt_id == attempt_id, _j.status == "CLAIMED",
                       _j.lease_owner_agent_id == agent_id, _j.lease_token == lease_token,
                       _j.lease_expires_at > ts)
                .values(status="STARTED", started_at=ts, updated_at=ts))
            if won != 1:
                _conflict("job_state_conflict", "Job is no longer CLAIMED")
            return {"job_id": job_id, "attempt_id": attempt_id, "status": "STARTED",
                    "started_at": ts, "idempotent": False,
                    "cancel_requested": bool(row["cancel_requested"])}

    @_run_again_when_lost
    def request_cancel(self, job_id, attempt_id):
        with self.s.transaction():
            row = self._get(job_id, attempt_id)
            if row["status"] in TERMINAL:
                return {"status": row["status"], "cancel_requested": bool(row["cancel_requested"])}
            ts = _stamp(_now())
            self.s._execute_affected(
                sa.update(tables.agent_jobs)
                .where(_j.job_id == job_id, _j.attempt_id == attempt_id, _j.status.in_(_ACTIVE))
                .values(cancel_requested=True, cancel_requested_at=sa.func.coalesce(_j.cancel_requested_at, ts),
                        updated_at=ts))
            row = self._get(job_id, attempt_id)
            return {"status": row["status"], "cancel_requested": bool(row["cancel_requested"])}

    @_run_again_when_lost
    def report(self, credential, job_id, attempt_id, lease_token, result):
        state = result.get("status")
        if state not in TERMINAL:
            raise AgentError(422, "validation_failed", "Terminal status is required")
        # Fingerprint the original report: retries must match even when stored output
        # is clipped, and two reports with different discarded tails must conflict.
        fingerprint = _hash(result)
        result = dict(result)
        for key in ("stdout", "stderr"):
            encoded = result[key].encode("utf-8")
            if len(encoded) > OUTPUT_LIMIT_BYTES:
                result[key] = encoded[:OUTPUT_LIMIT_BYTES].decode("utf-8", errors="ignore")
                result[key + "_truncated"] = True
        exit_code = result["exit_code"]
        if state == "DONE" and exit_code != 0:
            raise AgentError(422, "validation_failed", "DONE requires exit_code 0")
        if state == "FAILED" and exit_code == 0:
            raise AgentError(422, "validation_failed", "FAILED cannot have exit_code 0")
        with self.s.transaction():
            agent_id = self._auth(credential)
            ts = _stamp(_now())
            self._reclaim(ts)
            row = self._get(job_id, attempt_id)
            self._owned(row, agent_id, lease_token)
            if row["status"] in TERMINAL:
                if row["result_digest"] == fingerprint:
                    return {"job_id": job_id, "attempt_id": attempt_id, "status": row["status"], "idempotent": True}
                _conflict("terminal_conflict", "Terminal result cannot be overwritten")
            self._active(row, ts)
            if row["status"] == "CLAIMED" and state not in ("REJECTED", "FAILED", "CANCELLED"):
                _conflict("job_state_conflict", "Status requires STARTED")
            if row["status"] == "CLAIMED" and state == "CANCELLED" and not row["cancel_requested"]:
                _conflict("job_state_conflict", "Cancellation was not requested")
            if row["status"] == "STARTED" and state == "REJECTED":
                _conflict("job_state_conflict", "REJECTED requires pre-start validation")
            won = self.s._execute_affected(
                sa.update(tables.agent_jobs)
                .where(_j.job_id == job_id, _j.attempt_id == attempt_id, _j.status == row["status"],
                       _j.lease_owner_agent_id == agent_id, _j.lease_token == lease_token,
                       _j.lease_expires_at > ts)
                .values(status=state, child_exit_code=exit_code, stdout=result["stdout"], stderr=result["stderr"],
                        stdout_truncated=result["stdout_truncated"], stderr_truncated=result["stderr_truncated"],
                        diagnostics=result["diagnostics"], end_reason=result["end_reason"],
                        duration_seconds=result["duration_seconds"], reported_at=result["reported_at"],
                        result_digest=fingerprint, finished_at=ts, updated_at=ts, lease_expires_at=None))
            if won != 1:
                _conflict("job_state_conflict", "Job state changed before terminal report")
            if row.get("ai_run_id"):
                deadline = _stamp(_now() + timedelta(seconds=AI_RETRIEVAL_GRACE_SECONDS))
                self.s._execute_affected(
                    sa.update(tables.agent_jobs).where(_j.job_id == job_id, _j.attempt_id == attempt_id)
                    .values(terminal_cause=CAUSE_AGENT_REPORT, retrieval_deadline_at=deadline))
                # Nobody collects a Job whose retrieval was already handed over (its
                # executor is gone): that output is not kept past this report.
                self._scrub(ts, job_id=job_id, attempt_id=attempt_id)
            return {"job_id": job_id, "attempt_id": attempt_id, "status": state, "idempotent": False}
