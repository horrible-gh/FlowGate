"""Automatic confirm uses the normal, versioned decision intake once per gate attempt.

The request event is durable; a lost post-commit callback may be replayed using the same
idempotency key. Refusals are terminal for automatic execution and leave manual recovery open.
"""
from __future__ import annotations

import json

import sqlalchemy as sa

from flowgate.delivery.gate.decisions import engine_access as legacy, repository
from flowgate.delivery.gate.decisions.intake import service as intake
from flowgate.flow.card.settings import repository as settings
from flowgate.flow.graph.run import run_state as engine
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.shared import locale as request_locale

_ev = tables.graph_run_events.c

REQUESTED = "gate_auto_confirm_requested"
FAILED = "gate_auto_confirm_failed"
MEMOS = {"ko": "자동 승인", "en": "Automatic approval", "ja": "自動承認"}


def latest(run_id, key, attempt):
    # A missing value matches no row; ``== None`` would match the events without a node.
    of_node = sa.null() if key is None else _ev.node_key == key
    row = get_store()._fetch_one(
        sa.select(_ev.cause, _ev.reason, _ev.payload_json)
        .where(_ev.run_id == run_id, of_node, _ev.cause.in_([REQUESTED, FAILED]))
        .order_by(_ev.event_seq.desc()).limit(1))
    if not row:
        return None
    payload = json.loads(row["payload_json"] or "{}")
    return {**dict(row), **payload} if payload.get("auto_attempt_id") == attempt else None


def failure(run_id, key):
    attempt = legacy.run_store.active_attempt_id(run_id, key)
    row = latest(run_id, key, attempt) if attempt else None
    return row.get("reason") if row and row["cause"] == FAILED else None


def schedule(ctx):
    if ctx.run.get("status") not in ("running", "idle") or ctx.run.get("idle_reason") == "stopped":
        return
    if not legacy.gate_rule_decided(ctx.run_id):
        return
    keys = settings.keys_with(ctx.flow_id, "auto_approve", True)
    if not keys:
        return
    try:
        queued = ctx._auto_confirm_queued
    except AttributeError:
        queued = set()
    ctx._auto_confirm_queued = queued
    for node in legacy.run_store.node_runs(ctx.run_id):
        key = node["node_key"]
        if key not in keys or key in queued or node["status"] != "open":
            continue
        if (ctx.node_rows.get(key) or {}).get("node_type") != "gate":
            continue
        if repository.reservation(ctx.run_id, key):
            continue
        attempt = legacy.run_store.active_attempt_id(ctx.run_id, key)
        if not attempt:
            continue
        old = latest(ctx.run_id, key, attempt)
        if old and old["cause"] == FAILED:
            continue
        version = old["auto_settings_version"] if old else settings.settings_version(ctx.flow_id, key)
        actor = ctx.run.get("started_by")
        if not actor:
            continue
        # The memo is part of what the request key is bound to, so a replay keeps the language of the first request.
        language = request_locale.normalize(old.get("auto_locale")) if old else request_locale.current_locale()
        if not old:
            engine.emit_node_state(ctx, key, "open", "open", REQUESTED, None,
                note={"actor_user_id": actor, "payload": {"auto_attempt_id": attempt,
                      "auto_settings_version": version, "auto_locale": language}})
        queued.add(key)
        ctx.jobs.append(lambda key=key, attempt=attempt, version=version, actor=actor, language=language:
                        execute(ctx.flow_id, ctx.run_id, key, attempt, version, actor, language))


def execute(flow_id, run_id, key, attempt, version, actor, language="ko"):
    try:
        group = legacy.load_flow(flow_id)
        legacy.authorize(actor, group, "write")
        intake.decide(group, run_id, key, "confirm", MEMOS[language], actor,
                      {"request_id": "auto-confirm:" + attempt, "expected_attempt_id": attempt,
                       "expected_settings_version": version, "automatic": True})
    except Exception as exc:
        try:
            code = exc.code or "auto_confirm_failed"
        except AttributeError:
            code = "auto_confirm_failed"
        def record(run, jobs):
            if legacy.run_store.active_attempt_id(run_id, key) != attempt:
                return {}
            ctx = legacy.load_context(run, None, actor, jobs)
            engine.emit_node_state(ctx, key, "open", "open", FAILED, None,
                note={"actor_user_id": actor, "reason": code,
                      "payload": {"auto_attempt_id": attempt, "auto_settings_version": version,
                                  "auto_approval_error": code}})
            return {}
        legacy.guarded_run(run_id, record)
