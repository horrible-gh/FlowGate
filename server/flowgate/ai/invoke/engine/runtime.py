"""AI invoke shared state + parameters (`runtime.py`).

The bottom of the package's dependency graph: this module imports nothing else from
`ai_invoke/`, and every other module in the package may import it. It owns

  * the engine's parameters -- timeouts, retry budgets, stop codes, notification sets,
    the API tool schemas -- which used to be `ai_invoke_service.py`'s constants block;
  * the in-memory run registry (`_runs` / `_runs_lock` / the run-id counter /
    `_group_resume_locks` / `_auto_resume`) and the accessors that read it;
  * the per-run scratch directory (create / validate / mark complete / delete /
    retention sweep), which is run-scoped mutable state on disk;
  * the per-run bookkeeping of issued tokens and prompts, plus the text primitives
    (`excerpt`, `_redact_secrets`, `prompt_digest`) that bookkeeping is expressed in.

Deliberately NOT here: how a run is admitted, executed, judged, finalized
or continued. This module answers "what does this process currently hold?", nothing
about what to do with it.

Read the mutable registry through `_svc()._runs` at call time. Tests can replace
the entire registry on the service, which would leave a local alias stale.
"""

from __future__ import annotations

import hashlib
from contextlib import ExitStack
from contextvars import ContextVar
import json
import logging
import math
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable, Optional

from fastapi import HTTPException
from flowgate.ai.invoke.repository import ai_run_identity
from flowgate.ai.invoke.repository import ai_invoke_runs as db_ai_invoke_runs
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.account.settings.system import scratch_retention
from flowgate.infra.storage import filesystem as storage_fs
from flowgate.infra.storage import paths as storage_paths

# The engine's log channel keeps its historical name: `caplog`/handler
# configuration and every existing log line in this subsystem were written
# against `flowgate.ai.invoke.service`, and a package move
# is not a reason to renumber them. Every module in the package imports this
# one logger rather than making its own.
logger = logging.getLogger("flowgate.ai.invoke.service")


class _AppFileLogForwarder(logging.Handler):
    """Hand this channel's WARNING+ records to the app's file log.

    ``config.py`` gives ``logger.json`` to LogAssist, which attaches its timed file handler
    (``logs/default.log``) to ITS OWN logger, not to the root (route_logging.get_logger,
    attachments/errors.py). This channel propagated to the root only, so its warnings and
    exceptions -- the hand-off failure that stopped a chain among them -- reached the
    console and never the file. The file handlers are looked up per record, so the order in
    which this module and the LogAssist initialisation are imported does not matter, and
    only FILE handlers are used: the console keeps the one copy it already had through
    propagation (which also keeps pytest's ``caplog`` working).
    """

    def emit(self, record: logging.LogRecord) -> None:
        for handler in logging.getLogger("LogAssist.log").handlers:
            if isinstance(handler, logging.FileHandler) and record.levelno >= handler.level:
                try:
                    handler.handle(record)
                except Exception:  # noqa: BLE001 -- logging must never break the engine
                    self.handleError(record)


if not any(isinstance(handler, _AppFileLogForwarder) for handler in logger.handlers):
    logger.addHandler(_AppFileLogForwarder(level=logging.WARNING))

# Request-local identity used by the compatibility rollback if admission fails unexpectedly.
admission_run_id: ContextVar[str | None] = ContextVar("ai_admission_run_id", default=None)
admission_identity: ContextVar[dict | None] = ContextVar("ai_admission_identity", default=None)


# ── Parameters ─────────────────────────────────────────────────────
RUN_TIMEOUT_BASE_SEC = 3600      # per target document

RUN_TIMEOUT_CAP_SEC = 14400      # run total = min(BASE × docs_target, CAP)

FAST_FAIL_WINDOW_SEC = 15        # nonzero exit + 0 docs inside this window ⇒ startup failure

SCRATCH_RETENTION_DAYS = 7       # legacy manifest format only; GC reads system settings

LAST_MESSAGE_MAX_BYTES = 16384   # keep the tail, truncate the front

OUTPUT_TAIL_BYTES = 8192         # stdout/stderr auxiliary tails

# 2/3-3: how many spilled source paths a finished hop reports and stores. It
# was a bare `[:20]` inside _finalize_run; naming it is what lets the durable row, the
# finished payload and the rework handoff all provably use the SAME 20 rather than three
# independently-chosen limits.
SOURCE_DIRTY_FILES_LIMIT = 20

API_MAX_TURNS_PER_DOC = 4        # API agent loop cap = docs_target × 4

# a resolve_conflict API run reads its chunks through the read tools
# (the mention stops carrying their text past 4,000 chars) and submits file by file, so
# its budget follows the conflict instead of the flat 4 turns a one-shot submit needed:
# 4 + 2 per open chunk (read, then resolve) + 1 per open file (its submit), never above
# the cap below. 0594's real conflicts (6 files, 24 chunks) come to 58.
API_CONFLICT_TURNS_PER_CHUNK = 2
API_CONFLICT_MAX_TURNS = 60
# Read-tool calls a resolve_conflict run may make in total, per budgeted turn. A model
# can ask for several reads in one turn; past this the call is refused (not run).
API_CONFLICT_SOURCE_CALLS_PER_TURN = 3
# Output ceiling of one model reply in a resolve_conflict run (Anthropic max_tokens; the
# OpenAI-compatible call sends none). A `chunks` submission of 0594's largest file
# (finalize.py, 10 chunks) is up to ~22k chars when both sides are kept -- past 8,192
# tokens once JSON-escaped -- while the whole file would be 111,807 chars.
API_CONFLICT_MAX_TOKENS = 16384
# A read-tool result longer than this is refused with result_too_large in a
# resolve_conflict run instead of being cut mid-JSON (the same 16,000 every other tool
# result is truncated to).
API_TOOL_RESULT_MAX_CHARS = 16000

# A model API may hit a resolver/socket blip before its first usable response. Keep
# retries inside that provider invocation so they neither consume provider-fallback
# attempts nor alter pin/sequence selection. Two retries means three calls maximum.
API_STARTUP_TRANSPORT_MAX_RETRIES = 2
API_STARTUP_TRANSPORT_BACKOFF_SEC = 0.1

API_MAX_TOOL_NUDGES = 2          # retry when the model claims completion without using the tool

_DEFAULT_ORACLE_SETTLE_SEC = 3   # wait before judging (late-commit slack)


def _oracle_settle_sec(raw: Optional[str]) -> float:
    """``FLOWGATE_ORACLE_SETTLE_SEC`` (seconds, not negative) overrides the wait before judging -- the e2e
    server sets "0": its fake CLI registers the result before it exits. Unset, unreadable or not finite
    ("nan", "inf", "1e309" parse as floats but ``time.sleep`` refuses them): the default."""
    if raw is None or not raw.strip():
        return _DEFAULT_ORACLE_SETTLE_SEC
    try:
        value = float(raw)
    except ValueError:
        return _DEFAULT_ORACLE_SETTLE_SEC
    if not math.isfinite(value):
        return _DEFAULT_ORACLE_SETTLE_SEC
    return max(value, 0.0)


ORACLE_SETTLE_SEC = _oracle_settle_sec(os.environ.get("FLOWGATE_ORACLE_SETTLE_SEC"))


CONCURRENT_RUNS_PER_GROUP = 1

# ── no-output retry, hop budget, stop codes ───────────────────
# the hop loop only ever moved FORWARD ("a document was registered"); a hop that
# ran, produced nothing and exited 0 fell straight out of the loop with no retry, no record
# and no signal. These parameters bound the retry branch that closes that hole.
POST_PROCESS_RECOVERY_SEC = 120  # bounded terminal recovery after a provider has returned

HOP_TIMEOUT_SEC = 3600           # continuous hop budget — fixed, never scaled by slots left

# the duration section's fixed option list, as seconds —
# 30/45/60/90/120/180/240 minutes. A pick outside this range is rejected by the route (422).
# these two bounds are now shared by BOTH entry points — ContinuousWorkDialog
# (a continuous hop) and AiInvokeDialog (a single rejection rework) — and by the route's own
# validation, deliberately with no single-run-only pair beside them; a second pair would let
# the screen, the route and the engine disagree about where the edge is. With no pick at all
# the mode's own default still applies: HOP_TIMEOUT_SEC for a continuous hop, and
# min(RUN_TIMEOUT_BASE_SEC × max(1, docs_target), RUN_TIMEOUT_CAP_SEC) for a single run.
STEP_TIMEOUT_MIN_SEC = 1800

STEP_TIMEOUT_MAX_SEC = 14400

NO_OUTPUT_MAX_ATTEMPTS = 2       # per hop: the first attempt + exactly ONE no-output retry on the SAME provider

# The dialog selects a per-run restart count: -1 means unlimited; 0..N means
# restarts, not total attempts (total attempts = restarts + 1). The default
# is one restart, matching NO_OUTPUT_MAX_ATTEMPTS.
def restart_max_attempts_choices(user_id=None) -> tuple[int, ...]:
    """Return selectable restart counts from ai_execution_policy_service."""
    return ai_execution_policy_service.repeat_count_choices(allow_zero=True, user_id=user_id)

RESTART_MAX_ATTEMPTS_DEFAULT = 1

RETRY_MIN_REMAINING_SEC = 300    # with less budget than this left, do not open another attempt

LAST_MESSAGE_EXCERPT_BYTES = 512 # list/notification excerpt of the worker's last message

RUN_LIST_LIMIT_DEFAULT = 20      # GET /ai-invoke/runs default page size

RUN_LIST_LIMIT_MAX = 100         # GET /ai-invoke/runs clamp ceiling

# ── no-progress threshold vs. absolute ceiling ────────────────
# made the budget above choosable; the review then measured what it is actually
# spent on — hops still registering documents when the hour ran out, and workers that
# had been dead for fifty minutes when it did. One number cannot separate those two,
# so from here the budget `_resolve_timeout_sec` returns is read as the NO-PROGRESS
# threshold (how long a run may show nothing new — `_stall_remaining_sec`), and the
# run's hard ceiling is named separately (`_absolute_remaining_sec`). The formula, the
# 1800..14400 bounds and the 30/45/60/90/120/180/240 list are deliberately untouched:
# this T raises nobody's default, it only stops charging a working run for the time it
# spent working.
#
# RUN_TIMEOUT_CAP_SEC is already exactly four hours — and already the budget a
# `target_to_end` run gets — so the ceiling REUSES that constant (see
# `_absolute_cap_sec`) rather than adding a second 14400 literal that could drift away
# from it. The distinction lives in the helper names and their comments, not in the
# number: `_stall_remaining_sec` is the threshold, `_absolute_remaining_sec` the
# ceiling.
STALL_POLL_INTERVAL_SEC = 15                 # watchdog tick: short, finite, bounded

# `_git_status_paths` shells out with its own 30s timeout, so a tick already inside it
# needs more than one tick length to come back and be joined.
STALL_WATCHDOG_JOIN_SEC = 40

# ── the review gate's parameters and its seven stop codes ──────────────
# Nothing about a review round is STORED. Rounds used, "which stage is running", whether a
# rejection already happened — all of it is re-derived from document_reviews plus the
# document's revision_no/doc_review_status on every read, which is what makes a
# restart, a cold resume and an in-flight hop boundary all agree for free.
# retired the frozen REVIEW_COUNT_VALUES literal that stood
# here: resolve_review_count reads the same live SSOT the write path validates against
# (ai_execution_policy_service.repeat_count_choices), so there is no second ceiling to
# drift away from the setting.
REVIEW_COUNT_DEFAULT = 0                 # no selection = this step is not reviewed

# -1 ("until it passes") has NO ceiling: review and rework repeat until a `pass`
# verdict. No round count hands the chain to a human. What keeps it from spinning is
# the pair of loop breakers in _check_expected_progress — a rework that raised no new
# revision, and the same findings coming back twice.
REVIEW_ROUNDS_NO_LIMIT = -1              # resolve_round_limit's answer for count == -1

REVIEW_STALL_ROUNDS = 2                  # this many identical issues digests = no progress

REVIEW_REASON_MAX_FINDINGS = 20          # findings copied into the auto-rejection text

# Deliberately equal to pipeline_service.AI_RESPONSE_MAX_LEN: the rejection and the response
# to it sit side by side on the same screen, so one cap serves both.
REVIEW_REASON_MAX_CHARS = 4000

REVIEW_VERDICTS = frozenset({"pass", "issues", "hold"})

WORK_HOP_KIND = "work"

REVIEW_HOP_KIND = "review"

REWORK_HOP_KIND = "rework"

# A review/rework hop is mode="single" but it IS one of the chain's hops, so it takes the
# chain's per-hop budget instead of the single-run formula. Both resolve to 3600 when no
# pick was made, which is what a single run already got — no existing run moves.
CHAIN_MEMBER_HOP_KINDS = frozenset({REVIEW_HOP_KIND, REWORK_HOP_KIND})

# `review_hold` is deliberately NOT reused: that name already belongs to
# AI review mode's stop, and a reviewer's `hold` VERDICT is a different event.
# + the earlier implementation rejection: the gate no longer stops on a round COUNT at all.
# A finite budget cannot be "exhausted" (its last round is reworked and then the step
# advances), and -1 has no ceiling left to reach. BOTH codes stay because chains parked
# before those changes still carry them, and their cards must keep rendering the same
# sentence and notification. The cap code additionally became resumable (see
# RESUMABLE_STOP_CODES below): with the round-count branch gone from resolve_review_gate,
# resuming one just re-derives the gate like any fresh -1 chain.
REVIEW_EXHAUSTED_STOP_CODE = "review_exhausted"          # legacy rows only, never emitted now

REVIEW_CAP_REACHED_STOP_CODE = "review_cap_reached"      # legacy rows only, never emitted now

REVIEW_VERDICT_HOLD_STOP_CODE = "review_verdict_hold"    # the reviewer returned hold

REVIEW_STALLED_STOP_CODE = "review_stalled"              # no new revision, or repeated findings

REVIEW_NO_VERDICT_STOP_CODE = "review_no_verdict"        # the review hop left no review row

REVIEW_REJECT_DENIED_STOP_CODE = "review_reject_denied"  # issuer lacks document.reject

REVIEW_REJECT_FAILED_STOP_CODE = "review_reject_failed"  # the reject transition raised

# a document submitted while a question of its own was open, whose answer has landed
# since, but which no automatic review can check against that answer (the step is not reviewed,
# or its one answer-check round is spent). Held for a human like a reviewer's 'hold'.
QUESTION_ANSWER_UNVERIFIED_STOP_CODE = "question_answer_unverified"

REVIEW_STOP_CODES = frozenset({
    REVIEW_EXHAUSTED_STOP_CODE, REVIEW_CAP_REACHED_STOP_CODE, REVIEW_VERDICT_HOLD_STOP_CODE,
    REVIEW_STALLED_STOP_CODE, REVIEW_NO_VERDICT_STOP_CODE, REVIEW_REJECT_DENIED_STOP_CODE,
    REVIEW_REJECT_FAILED_STOP_CODE, QUESTION_ANSWER_UNVERIFIED_STOP_CODE,
})

# one criterion: can re-running this hop still do the work? Human-triage stops
# (head/approve/advance) and intended stops (cancel) are deliberately NOT resumable.
# a hop that handed an approved TS to the test gate (inbox action test_run) ends
# on TEST_RUN_PENDING. Like question_pending it waits on something outside the worker — here
# the test result — so it parks the ordinary durable system row, and a PASS resumes it
# through the ordinary resume_chain (test_run_service.continue_chain_after_test_gate).
# FAIL/BLOCKED/NOT_RUN relabel the row TEST_GATE_BLOCKED: still a resumable card, because
# the way forward after a failure-origin rework or a human check is exactly "resume".
TEST_RUN_PENDING_STOP_CODE = "test_run_pending"
TEST_GATE_BLOCKED_STOP_CODE = "test_gate_blocked"
# HOLD 2.2: the reworker Provider the user chose at Start was deleted, disabled or is no
# longer effective when the rework hop must launch. The chain parks here instead of silently
# handing the rework to another Provider; restoring the Provider and resuming continues it.
REWORKER_UNAVAILABLE_STOP_CODE = "reworker_unavailable"

RESUMABLE_STOP_CODES = frozenset({
    "no_output_exhausted", "providers_exhausted", "timeout", "user_paused",
    "question_pending", TEST_RUN_PENDING_STOP_CODE, TEST_GATE_BLOCKED_STOP_CODE,
    REWORKER_UNAVAILABLE_STOP_CODE,
    # of the seven review stops, only this one answers "would re-running
    # the hop have a chance?" with yes — the reviewer simply said nothing. Four of the
    # remaining five need a person: a verdict says hold, the loop is not making progress,
    # or a permission/transition is broken.
    REVIEW_NO_VERDICT_STOP_CODE,
    # rejection review: resolve_review_gate no longer has a round-count branch
    # at all, so a legacy review_cap_reached row answers "yes" too — resuming it re-derives
    # the gate from the current reviews/revision rows exactly like a fresh -1 chain, and
    # review+rework simply continues until a pass. REVIEW_EXHAUSTED_STOP_CODE stays out:
    # nothing here has verified its resume path the way the cap row's was verified below.
    REVIEW_CAP_REACHED_STOP_CODE,
})

# every stop code that must reach a human. The set is SPLIT by speaker: the
# engine fires the three below (the inbox never sees them — no request arrives), the inbox
# self-chain fires the rest (they also happen on a copy-mention chain with no engine run).
# Disjoint by construction ⇒ a double notification is impossible.
ENGINE_NOTIFY_STOP_CODES = frozenset({
    "no_output_exhausted", "providers_exhausted", "timeout",
    # HOLD 2.2: an unattended chain that cannot honour the chosen reworker must reach a human.
    REWORKER_UNAVAILABLE_STOP_CODE,
    # every review stop is spoken by the ENGINE — the inbox never sees
    # these branches (no request arrives). Putting them here and nowhere else keeps
    # INBOX_NOTIFY_STOP_CODES disjoint, so a double notification stays impossible.
    *REVIEW_STOP_CODES,
})

# "question_pending" (follow-up proposal 1/3) is deliberately NOT in this set: it means
# the hop stopped because it is waiting on a human answer, not because it failed, so it
# must not raise the "continuous work failed" notification the three codes above do.
INBOX_NOTIFY_STOP_CODES = frozenset({
    "head_slot_mismatch", "approve_denied", "approve_failed", "advance_blocked",
})

NOTIFY_STOP_CODES = ENGINE_NOTIFY_STOP_CODES | INBOX_NOTIFY_STOP_CODES

assert not (ENGINE_NOTIFY_STOP_CODES & INBOX_NOTIFY_STOP_CODES), (
    "L0007 §2.11: the engine and inbox notification sets must stay disjoint"
)

# × the earlier implementation (merge): a park corrects THREE surfaces -- the
# stored record, the finished event and, when the stop is one this speaker owns, the
# notification. The first two apply to every park; the third does not. All seven
# REVIEW_STOP_CODES are members of ENGINE_NOTIFY_STOP_CODES (L194-199), so announcing a park
# with the full NOTIFY_STOP_CODES would also raise a "continuous work failed" for
# `review_verdict_hold` -- a hop waiting on a human answer, not a failure, by the same
# reasoning that keeps `question_pending` out of the set entirely -- and for `review_stalled`
# / `review_reject_denied` / `review_reject_failed`, none of which the earlier implementation asked to speak here.
# `review_no_verdict` is the one review stop that must, because the reviewer left no row and
# nothing else reports that.
PARK_NOTIFY_STOP_CODES = (
    (NOTIFY_STOP_CODES - REVIEW_STOP_CODES) | {REVIEW_NO_VERDICT_STOP_CODE}
)

# ── Hop handoff durability (work item 4) ─────────────────────────
# The next hop's intent lived only in a process-memory dict (_auto_resume). A server
# restart wiped it wholesale; if the current hop was not exited the queue was popped
# and then discarded, and a _spawn_auto_resume exception ended as a single log line.
# FlowGate is a time machine: dropping the queue must not erase the intent. That intent
# is kept as a system stop row and deleted **only after the next hop actually starts**.
HOP_HANDOFF_STOP_CODE = "hop_handoff"

# A normal handoff completes within 0-3 seconds (measured in 0406). The durable row
# exists during that window too, so within this grace period it is NOT drawn as a stop
# card in the miniplayer: if "stopped" flickers on every successful handoff the badge
# means nothing. A row still there past the grace really did break, and must show.
HOP_HANDOFF_GRACE_SEC = 120

# Runtime orphan recovery: longer than every normal in-memory/durable hand-off.
REVIEW_LOOP_SWEEP_GRACE_SEC = 900
from flowgate.shared import fixed_tuning as _fixed_tuning  # noqa: E402 -- fixed in code
REVIEW_LOOP_ORPHAN_TTL_SEC = max(REVIEW_LOOP_SWEEP_GRACE_SEC, min(86400, int(
    _fixed_tuning.override("FLOWGATE_REVIEW_LOOP_ORPHAN_TTL_SEC") or "1800")))
REVIEW_LOOP_SWEEP_EVERY_TICKS = max(1, min(240, int(
    _fixed_tuning.override("FLOWGATE_REVIEW_LOOP_SWEEP_EVERY_TICKS") or "4")))

# A handoff whose in-memory queue was lost to a restart. Switching to this code at
# startup skips the grace check so it becomes a [resume] card immediately.
HOP_HANDOFF_INTERRUPTED_STOP_CODE = "hop_handoff_interrupted"

# The queue was there but the follow-up hop could not be spawned (_spawn_auto_resume).
HOP_HANDOFF_FAILED_STOP_CODE = "hop_handoff_failed"

# SS2: the single literal a launch-time 422 and the active-all resume-state
# preview must agree on, so a paused card advance warning and its later toast are
# word-for-word the same sentence.
PROVIDER_UNAVAILABLE_CODE = "provider_unavailable"

PROVIDER_UNAVAILABLE_MESSAGE = "The selected AI provider is not enabled for this project."

ANTHROPIC_VERSION = "2023-06-01"

API_CALL_MAX_TIMEOUT_SEC = 600   # single model-call ceiling inside the run deadline

API_MAX_TOKENS = 8192

_CHAT_TOOL_NAME = "send_chat_reply"

_CHAT_TOOL_DESC = "Send the assistant reply for this chat conversation."

_CHAT_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "Optional short title for what this chat is about (names only this chat)."},
        "flow_title": {"type": "string", "description": "Optional short name for the whole task of the flow (names only the flow)."},
        "body": {"type": "string", "description": "Complete assistant reply text"},
        # the chat commit point.
        "commit_message": {
            "type": "string",
            "description": (
                "The commit message, in English, as type(scope): summary. Required whenever "
                "the flow's worktree holds uncommitted changes (for example after you changed "
                "source files): without it the reply is refused with 422 "
                "commit_message_required. FlowGate commits the worktree with it when this "
                "chat ends. Leave it out only when there is nothing to commit."
            ),
        },
    },
    "required": ["body"],
}

_SEQUENCE_EDIT_TOOL_NAME = "save_workflow_sequence"

_SEQUENCE_EDIT_TOOL_DESC = (
    "Save the complete editable workflow sequence for the bound document. Return all five "
    "provenance values (note, source_doc_id, source_revision_no, provider_id, "
    "provider_display_name) unchanged for untouched instruction/general rows; clear all five "
    "for new rows or rows whose type changed. Omit deleted rows and NR/TR/TSR rows."
)

_SEQUENCE_EDIT_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string"},
                    "label": {"type": "string"},
                    "note": {"type": ["string", "null"]},
                    "source_doc_id": {"type": ["string", "null"]},
                    "source_revision_no": {"type": ["integer", "null"]},
                    "provider_id": {"type": ["string", "null"]},
                    "provider_display_name": {"type": ["string", "null"]},
                },
                "required": ["type", "label"],
            },
        },
        "force_encoding_reason": {"type": ["string", "null"]},
        "expected_workflow_tag": {"type": ["string", "null"]},
        "expected_plan": {"type": ["object", "null"]},
    },
    "required": ["items"],
}

_REGISTER_TOOL_NAME = "register_document"

_REGISTER_TOOL_DESC = (
    "Register a completed document to FlowGate. Call this once per finished "
    "document with the full markdown body. The tool result tells you whether "
    "the chain continues (next instructions) or is complete."
)

_REGISTER_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "Document title"},
        "flow_title": {"type": "string", "description": "Optional short name for the whole task of the flow (names only the flow); separate from document title"},
        "content": {"type": "string", "description": "Full markdown content of the document"},
        "doc_type": {"type": "string", "description": "Document type code, e.g. NR, D, P, L, T, TR"},
    },
    "required": ["title", "content", "doc_type"],
}

_DECIDE_TOOL_NAME = "decide_workflow"

_DECIDE_TOOL_DESC = (
    "Save the workflow decision for the target requirement. Choose the document class "
    "and the ordered, non-empty sequence required by the workflow-decision instruction."
)

_DECIDE_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "doc_class": {"type": "string", "description": "Workflow document class"},
        "sequence": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "type": {"type": "string"},
                    "label": {"type": "string"},
                },
                "required": ["id", "type", "label"],
            },
            "minItems": 1,
        },
    },
    "required": ["doc_class", "sequence"],
}

_RESOLVE_TOOL_NAME = "resolve_git_conflict"

_RESOLVE_TOOL_DESC = (
    "Submit resolved files for the bound git merge conflict session: per file either its "
    "complete `content`, or `chunks` -- every conflict chunk of that file (numbered as in the "
    "conflict session) with the lines that replace its whole marker block. The server rebuilds "
    "and validates the file either way. Send some files with complete=false and the result "
    "lists remaining_conflicts; set complete=true when none remain. All conflict markers must "
    "be removed."
)

_RESOLVE_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "files": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    # instead of content: every chunk of the file, resolved.
                    "chunks": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "properties": {
                                "chunk": {"type": "integer", "minimum": 1},
                                "content": {"type": "string"},
                            },
                            "required": ["chunk", "content"],
                            "additionalProperties": False,
                        },
                    },
                    "companion_files": {
                        "type": "array",
                        "description": "Only verified companion_candidates for this conflict path. Submit full moved-file content preserving incoming changes; use supersede side=ours when retaining the target re-export.",
                        "items": {"type": "object", "properties": {
                            "path": {"type": "string"}, "content": {"type": "string"}},
                            "required": ["path", "content"], "additionalProperties": False},
                    },
                    # optional; the worker forwards `files` verbatim.
                    "supersede": {
                        "type": "object",
                        "description": (
                            "Only when the server rejected this file with conflict_side_dropped "
                            "AND the side you kept already contains every change of the other "
                            "side (kept verbatim or changed in place; or, when the kept side "
                            "restructured the code, every line the other side added is still "
                            "somewhere in the submitted file, moved or reworded), or the incoming chunk is "
                            "preserved verbatim in verified companion_files for a target-side move. Never use it to skip a "
                            "merge; a person reviews every declaration."
                        ),
                        "properties": {
                            "side": {"type": "string", "enum": ["ours", "theirs"]},
                            "reason": {"type": "string"},
                        },
                        "required": ["side", "reason"],
                    },
                },
                # content or chunks -- resolve_conflicts answers 422 unless exactly one is sent.
                "required": ["path"],
            },
        },
        "complete": {"type": "boolean"},
    },
    "required": ["files", "complete"],
}

_runs: dict[str, dict] = {}

_runs_lock = threading.Lock()

_run_counter = 0

# work item 7: which UTC date the counter above was last floored
# against the durable stores for. None until the first _next_run_id() call.
_run_counter_floor_date: Optional[str] = None

# Per-group resume serialization (step 1): the FIRST line of defense
# against double resume. The atomic paused-row delete (delete_and_return) is the second.
_group_resume_locks: dict[str, threading.Lock] = {}

_group_resume_locks_guard = threading.Lock()

# Per-hop worker RE-SPAWN for unmanned continuous chains.
# The reject cause was that an uninterrupted continuous chain spawns ONE worker (one
# provider process) that self-continues through every hop via next_token, so every
# document was written by hop-1's provider (all three "Anthropic Claude Sonnet 5"). The
# fix automates the existing resume re-spawn: at each step boundary the inbox self-chain
# withholds next_token and records the next hop here; when the finished hop's worker
# settles, the engine re-enters start_run for the next hop, which re-resolves THAT hop's
# provider (_resolve_continuation_hop_provider / the per-step override map). Session-
# scoped, in-memory, keyed by group_id, cleared at chain end — never persisted (o1).
_auto_resume: dict[str, dict] = {}

_auto_resume_lock = threading.Lock()


# ── edit_once handoff gate ─────────────────────────────────────────
# Every /ai-invoke/start run gets exactly one of these. The worker thread body must
# never touch the token/prompt admission handed it until the gate is OPEN (the earlier implementation
# "workers must not use the token/prompt before OPEN") -- concretely, the `ai_invoke_started`
# broadcast at the top of worker._worker must never fire before OPEN.
#
# Two shapes, chosen by admission solely from `issue.one_shot_claimed` (the earlier implementation
# "branch on claim presence only through issue.one_shot_claimed; do not create two worker implementations"):
#   claim-less run (the overwhelming majority -- non-chat, or chat read_only/edit):
#       PENDING -> OPEN directly. There is no one-shot commit to guard.
#   one-shot run (chat edit_once, this call won the claim):
#       PENDING -> SEALED -> [commit the claim] -> OPEN.
#
# Both sides can independently try to move the gate to ABORT (the worker's own
# PENDING/SEALED wait timing out, or admission hitting a commit failure) -- only the
# caller whose CAS actually lands runs cleanup (the earlier implementation "only the CAS winner runs cleanup
# (abort_handoff) instead of admission"); everyone else just sees the state already ABORT
# and stops without repeating it.
PENDING = "PENDING"
SEALED = "SEALED"
OPEN = "OPEN"
ABORT = "ABORT"

# limit.
HANDOFF_PENDING_WAIT_SEC = 30
HANDOFF_SEALED_WAIT_SEC = 120

_HANDOFF_ALLOWED_FROM = {
    PENDING: {SEALED, OPEN, ABORT},
    SEALED: {OPEN, ABORT},
}


class HandoffGate:
    """One run's PENDING/SEALED/OPEN/ABORT marker."""

    __slots__ = ("_lock", "_cond", "_state")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._state = PENDING

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def _cas(self, expected: str, target: str) -> bool:
        with self._lock:
            if self._state != expected or target not in _HANDOFF_ALLOWED_FROM.get(expected, ()):
                return False
            self._state = target
            self._cond.notify_all()
            return True

    def seal(self) -> bool:
        """PENDING -> SEALED, before the one-shot commit."""
        return self._cas(PENDING, SEALED)

    def open_direct(self) -> bool:
        """PENDING -> OPEN. Claim-less run: no seal/commit step to guard."""
        return self._cas(PENDING, OPEN)

    def open_after_seal(self) -> bool:
        """SEALED -> OPEN, after the one-shot commit succeeded."""
        return self._cas(SEALED, OPEN)

    def abort(self) -> bool:
        """PENDING|SEALED -> ABORT. True only for the caller whose CAS actually won
        -- that caller, and only that caller, runs abort_handoff."""
        with self._lock:
            if self._state not in (PENDING, SEALED):
                return False
            self._state = ABORT
            self._cond.notify_all()
            return True

    def wait_pending(self, timeout: float = HANDOFF_PENDING_WAIT_SEC) -> str:
        """Block until the state leaves PENDING or *timeout* elapses; return the state seen."""
        with self._lock:
            self._cond.wait_for(lambda: self._state != PENDING, timeout=timeout)
            return self._state

    def wait_sealed(self, timeout: float = HANDOFF_SEALED_WAIT_SEC) -> str:
        """Block until the state leaves SEALED or *timeout* elapses; return the state seen."""
        with self._lock:
            self._cond.wait_for(lambda: self._state != SEALED, timeout=timeout)
            return self._state


# ── Run-less provider probe vocabulary (0014 AI Evaluation) ─────────────────
# A probe is one bounded prompt/response round trip against a Provider with no chain run
# behind it. `provider_api.probe_api_completion` and `provider_cli.probe_cli_completion`
# execute it on the same transports a run uses, so timeout, cancel, secret handling and
# process-tree cleanup live in one place; callers (AI Evaluation) own only their lifecycle.
PROBE_OK = "ok"
PROBE_TIMEOUT = "timeout"
PROBE_CANCELLED = "cancelled"
PROBE_TRANSPORT_FAILED = "transport_failed"
PROBE_LAUNCH_FAILED = "provider_launch_failed"
PROBE_EXECUTION_FAILED = "execution_failed"
# API-only failure causes: the endpoint answered, and its HTTP status says why.
PROBE_AUTH_FAILED = "auth_failed"
PROBE_ENDPOINT_NOT_FOUND = "endpoint_not_found"
PROBE_MODEL_NOT_FOUND = "model_not_found"
PROBE_RATE_LIMITED = "rate_limited"


class ProbeCancelled(Exception):
    """Raised inside a transport when its handle was cancelled before/while connecting."""


@dataclass(frozen=True)
class ProbeOutcome:
    kind: str
    text: str = ""
    # secret-free detail of a failure (a remote API Agent leg code); never the response body
    detail: str = ""
    # PROBE_OK without text: why the answer was empty ("output_limit_reached", "reasoning_only";
    # "" = unknown) and its finish reason / token counts. Never the response body.
    empty_reason: str = ""
    diagnostic: str = ""
    # PROBE_OK with text that stopped at the output limit (``diagnostic`` then says where).
    # Callers that take a short answer as it is ignore this; AI Evaluation does not.
    truncated: bool = False
    # a timed-out remote probe's Agent Job times ({claimed_at, started_at}); None otherwise
    agent_job: Optional[dict] = None


class ProbeHandle:
    """Cancel token for one probe. Transports bind an abort callable (close the socket,
    kill the process tree); `cancel()` fires every bound abort once, and a bind that
    arrives after `cancel()` aborts immediately, so a cancel can never be lost between
    "handle created" and "transport/process exists"."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancelled = threading.Event()
        self._aborts: list[Callable[[], None]] = []

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def bind(self, abort: Callable[[], None]) -> bool:
        with self._lock:
            if not self._cancelled.is_set():
                self._aborts.append(abort)
                return True
        self._fire(abort)
        return False

    def cancel(self) -> None:
        with self._lock:
            self._cancelled.set()
            aborts, self._aborts = self._aborts, []
        for abort in aborts:
            self._fire(abort)

    @staticmethod
    def _fire(abort: Callable[[], None]) -> None:
        try:
            abort()
        except Exception:  # noqa: BLE001 - an abort must never break the canceller
            logger.warning("provider probe abort failed", exc_info=True)


def _http_error(status_code: int, code: str, message: str, **payload) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **payload})


def _next_run_id() -> str:
    """One committed allocator for ordinary, Graph, project and probe callers."""
    from flowgate.ai.invoke.repository.ai_run_identity import allocate
    return allocate()


# ── Scratch lifecycle ───────────────────────────────────────────

def _sanitize_project_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", name) or "_"


def _project_scratch_root(project_id: str) -> Path:
    project = db_projects.get_by_id(project_id)
    project_name = project["project_name"] if project else project_id
    return storage_paths.get_storage_root(project_id, create=True) / "scratch" / _sanitize_project_name(project_name)


SCRATCH_MANIFEST_NAME = ".flowgate-ai-scratch.json"

SCRATCH_MANIFEST_SCHEMA = 1

# v0.2 issues ``aiv2_``; ``aiv_`` (v0.1 / pre-0139 rows) stays recognisable.
_RUN_ID_RE = re.compile(r"\Aaiv2?_[0-9]{8}_[0-9]{6}\Z")


def _safe_scratch_log(project_id: str, run_id: str, scratch: Path, action: str, reason: str) -> None:
    """Emit one escaped event without prompts, commands, credentials, or raw paths."""
    try:
        root = _project_scratch_root(project_id).resolve(strict=False)
        relative = scratch.resolve(strict=False).relative_to(root).as_posix()
    except Exception:
        relative = "<outside-managed-root>"
    logger.info("ai-invoke scratch %s", json.dumps({
        "run_id": str(run_id) if _RUN_ID_RE.fullmatch(str(run_id)) else "<invalid>",
        "scratch": relative,
        "action": action,
        "reason": reason,
    }, ensure_ascii=True))


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        attrs = getattr(path.lstat(), "st_file_attributes", 0)
        reparse_flag = getattr(__import__("stat"), "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        return bool(attrs & reparse_flag)
    except OSError:
        return True


def _atomic_write_manifest(scratch: Path, manifest: dict) -> None:
    target = scratch / SCRATCH_MANIFEST_NAME
    temporary = scratch / (SCRATCH_MANIFEST_NAME + ".tmp")
    data = json.dumps(manifest, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    with temporary.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(data)
        handle.flush()
    temporary.replace(target)


def _manifest_for(project_id: str, run_id: str, scratch: Path, execution_nonce: str) -> dict:
    return {
        "schema": SCRATCH_MANIFEST_SCHEMA,
        "execution_nonce": execution_nonce,
        "owner": "flowgate.ai-invoke",
        "project_id": project_id,
        "run_id": run_id,
        "scratch_path": str(scratch.resolve(strict=True)),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "completed_at": None,
        "policy": {"retention_source": "system_settings", "delete_on_complete": True},
    }


class ScratchPathConflict(FileExistsError):
    """This run's scratch directory already exists.

    The exclusive ``mkdir`` refused a path some other execution created (a retained folder
    of a run that held the same id, or a concurrent creator). Nothing of that folder is
    touched, adopted or renamed; the start fails with this one domain code instead of an
    opaque internal error. It stays a ``FileExistsError`` so callers that already move on
    to a whole new id (the AI evaluation's bounded retry) keep working unchanged.

    The message carries no path: the original OS error is chained as ``__cause__`` for the
    server log, and only the run id, phase and errno/winerror are kept as attributes.
    """

    code = "scratch_path_conflict"
    phase = "scratch_create"

    def __init__(self, run_id: str, *, os_errno=None, os_winerror=None):
        super().__init__(17, self.code)  # errno.EEXIST; strerror is the code, never a path
        self.run_id = str(run_id) if _RUN_ID_RE.fullmatch(str(run_id)) else "<invalid>"
        self.os_errno = os_errno
        self.os_winerror = os_winerror


def _create_scratch(project_id: str, run_id: str, execution_nonce: str | None = None) -> Path:
    if not _RUN_ID_RE.fullmatch(str(run_id)):
        raise ValueError("invalid ai-invoke run id")
    if not ai_run_identity.scratch_owner(project_id, run_id, execution_nonce):
        raise ai_run_identity.RunIdentityConflict()
    root = _project_scratch_root(project_id)
    root.mkdir(parents=True, exist_ok=True)
    root_resolved = root.resolve(strict=True)
    scratch = root / run_id
    # Serialize creation with deletion across processes, including the journal gap.
    with storage_fs.journal_lock("ai-run", project_id, run_id):
        if storage_fs.journal_exists("ai-run", project_id, run_id):
            raise ValueError("ai-invoke scratch has a pending delete record")
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            scratch.mkdir(exist_ok=False)
        except FileExistsError as exc:
            # never exist_ok/reuse/rename/suffix. The existing folder belongs to
            # someone else; this run did not create it and must not register or clean it.
            conflict = ScratchPathConflict(run_id, os_errno=getattr(exc, "errno", None),
                                           os_winerror=getattr(exc, "winerror", None))
            logger.warning("ai-invoke scratch path conflict: run_id=%s phase=%s errno=%s winerror=%s",
                           conflict.run_id, conflict.phase, conflict.os_errno, conflict.os_winerror)
            _safe_scratch_log(project_id, run_id, scratch, "conflict", "path_exists")
            raise conflict from exc
        identity = None
        try:
            identity = storage_fs.path_identity(scratch)
            if _svc()._is_reparse_or_symlink(scratch) or scratch.resolve(strict=True).parent != root_resolved:
                raise ValueError("scratch is not a direct managed child")
            (scratch / "tmp").mkdir()
            (scratch / "cache").mkdir()
            _atomic_write_manifest(scratch, _manifest_for(project_id, run_id, scratch, execution_nonce))
        except Exception:
            try:
                if identity is None or not storage_fs.same_identity(scratch, identity):
                    raise storage_fs.DeleteJournalError("identity_mismatch")
                record = _scratch_delete_record(project_id, run_id, scratch,
                    kind="rollback", reason="create_rollback",
                    eligibility={"basis": "created_at", "at": created_at},
                    planned={"owner": "flowgate.ai-invoke", "id": run_id, "created_at": created_at,
                             "execution_nonce": execution_nonce},
                    target_identity=identity)
                _remove_journaled_scratch(project_id, run_id, record)
            except Exception as exc:
                _scratch_delete_failure(run_id, "rollback", exc)
            raise
    _safe_scratch_log(project_id, run_id, scratch, "created", "manifest_written")
    return scratch


def _validate_scratch_manifest(project_id: str, run_id: str, scratch: Path,
                               execution_nonce: str | None = None) -> tuple[Optional[dict], str]:
    if not _RUN_ID_RE.fullmatch(str(run_id)):
        return None, "invalid_run_id"
    try:
        root = _project_scratch_root(project_id).resolve(strict=True)
        if _svc()._is_reparse_or_symlink(scratch):
            return None, "reparse_or_symlink"
        resolved = scratch.resolve(strict=True)
        if resolved == root or resolved.parent != root or scratch.parent.resolve(strict=True) != root:
            return None, "outside_or_nested"
        if not resolved.is_dir() or resolved.name != run_id:
            return None, "path_identity_mismatch"
        manifest_path = resolved / SCRATCH_MANIFEST_NAME
        if _svc()._is_reparse_or_symlink(manifest_path) or not manifest_path.is_file():
            return None, "manifest_missing"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        valid_policies = (
            {"retention_days": SCRATCH_RETENTION_DAYS, "delete_on_complete": True},
            {"retention_source": "system_settings", "delete_on_complete": True},
        )
        if manifest.get("schema") != SCRATCH_MANIFEST_SCHEMA or manifest.get("owner") != "flowgate.ai-invoke":
            return None, "manifest_identity_invalid"
        if manifest.get("project_id") != project_id or manifest.get("run_id") != run_id:
            return None, "manifest_owner_mismatch"
        if manifest.get("scratch_path") != str(resolved) or manifest.get("policy") not in valid_policies:
            return None, "manifest_path_or_policy_mismatch"
        if execution_nonce is not None and (
                not execution_nonce or manifest.get("execution_nonce") != execution_nonce):
            return None, "execution_owner_mismatch"
        return manifest, "valid"
    except (OSError, RuntimeError, ValueError, TypeError, json.JSONDecodeError):
        return None, "manifest_unreadable"


def _mark_scratch_completed(project_id: str, run_id: str, scratch: Path, completed_at: str,
                            execution_nonce: str | None = None) -> bool:
    try:
        with storage_fs.journal_lock("ai-run", project_id, run_id):
            if storage_fs.journal_exists("ai-run", project_id, run_id):
                return False
            if not ai_run_identity.scratch_owner(project_id, run_id, execution_nonce):
                return False
            manifest, reason = _validate_scratch_manifest(project_id, run_id, scratch, execution_nonce)
            if manifest is None:
                _safe_scratch_log(project_id, run_id, scratch, "retained", reason)
                return False
            manifest["completed_at"] = completed_at
            target = scratch / SCRATCH_MANIFEST_NAME
            temporary = scratch / (SCRATCH_MANIFEST_NAME + ".update")
            temporary.write_text(json.dumps(manifest, ensure_ascii=True, sort_keys=True, separators=(",", ":")), encoding="utf-8")
            temporary.replace(target)
            return True
    except Exception as exc:
        _scratch_delete_failure(run_id, "mark_completed", exc)
        _safe_scratch_log(project_id, run_id, scratch, "retained", "manifest_update_failed")
        return False


def _delete_owned_scratch(project_id: str, run_id: str, scratch: Path,
                          execution_nonce: str | None = None) -> tuple[bool, str]:
    try:
        with storage_fs.journal_lock("ai-run", project_id, run_id):
            if not ai_run_identity.scratch_owner(project_id, run_id, execution_nonce):
                return False, "execution_owner_mismatch"
            manifest, reason = _validate_scratch_manifest(project_id, run_id, scratch, execution_nonce)
            if manifest is None:
                return False, reason
            # A previous failure is resumed only by the retained sweep's policy.
            if storage_fs.journal_exists("ai-run", project_id, run_id):
                return False, "delete_failed"
            record = _scratch_delete_record(project_id, run_id, scratch,
                manifest=manifest, reason="owned_delete",
                eligibility={"basis": "owned_manifest", "at": manifest.get("completed_at") or manifest.get("created_at")})
            _remove_journaled_scratch(project_id, run_id, record)
    except Exception as exc:
        _scratch_delete_failure(run_id, "owned_delete", exc)
        return False, "delete_failed"
    _safe_scratch_log(project_id, run_id, scratch, "deleted", "verified_absent")
    return True, "deleted"


def _scratch_delete_failure(run_id: str, stage: str, exc: BaseException) -> None:
    operation = "completion update" if stage == "mark_completed" else "delete"
    logger.warning("ai scratch %s failed: owner=ai-run id=%s stage=%s code=%s errno=%s winerror=%s path=%s",
        operation, run_id if _RUN_ID_RE.fullmatch(str(run_id)) else "<invalid>", stage,
        getattr(exc, "code", None) or type(exc).__name__, getattr(exc, "errno", None),
        getattr(exc, "winerror", None),
        str(run_id) if _RUN_ID_RE.fullmatch(str(run_id)) else "<outside-managed-root>")


def _scratch_path_key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _scratch_delete_record(project_id: str, run_id: str, scratch: Path, *,
                           kind="delete", manifest=None, planned=None, reason: str,
                           eligibility: dict, target_identity=None) -> dict:
    root = _project_scratch_root(project_id)
    eligibility = {**eligibility, "project_storage_root": os.path.abspath(root.parent.parent)}
    record = storage_fs.new_journal_record("ai-run", kind, project_id, run_id,
        managed_root=root, target=scratch, manifest=manifest, planned=planned,
        completed_at=manifest.get("completed_at") if manifest else eligibility.get("finished_at"),
        reason=reason, eligibility=eligibility, target_identity=target_identity)
    if not _check_scratch_record_target(project_id, run_id, record):
        raise storage_fs.DeleteJournalError("target_missing")
    return storage_fs.write_journal(record, extra_roots=(
        storage_paths.get_storage_root() / "src", root.parent.parent / "src"))


def _check_scratch_record_target(project_id: str, run_id: str, record: dict) -> bool:
    """Validate the recorded Sp-to-target chain before treating a target as absent."""
    root = _project_scratch_root(project_id)
    target, managed_root = Path(record["target"]), Path(record["managed_root"])
    if (not _RUN_ID_RE.fullmatch(run_id) or target.name != run_id
            or _scratch_path_key(target.parent) != _scratch_path_key(managed_root)
            or _scratch_path_key(managed_root) != _scratch_path_key(root)
            or record["eligibility"].get("project_storage_root") != os.path.abspath(root.parent.parent)):
        raise storage_fs.DeleteJournalError("record_target_mismatch")
    project_storage = Path(record["eligibility"]["project_storage_root"])
    for part in (project_storage, project_storage / "scratch", root, target):
        if not storage_fs.path_present(part):
            return False
        if _svc()._is_reparse_or_symlink(part) or not part.is_dir():
            raise storage_fs.DeleteJournalError("unsafe_path")
    if not (storage_fs.same_identity(managed_root, record["root_identity"])
            and storage_fs.same_identity(target, record["target_identity"])):
        raise storage_fs.DeleteJournalError("identity_mismatch")
    return True


def _remove_journaled_scratch(project_id: str, run_id: str, record: dict) -> None:
    if _check_scratch_record_target(project_id, run_id, record):
        manifest_path = Path(record["target"]) / SCRATCH_MANIFEST_NAME
        if storage_fs.path_present(manifest_path):
            current = json.loads(manifest_path.read_text(encoding="utf-8"))
            expected = record.get("manifest")
            if expected is None:
                expected_nonce = (record.get("planned") or {}).get("execution_nonce")
                if not expected_nonce or current.get("execution_nonce") != expected_nonce:
                    raise storage_fs.DeleteJournalError("manifest_conflict")
            elif current != expected:
                raise storage_fs.DeleteJournalError("manifest_conflict")
        storage_fs.remove_managed_tree(record["target"], record["managed_root"])
    if storage_fs.path_present(record["target"]):
        raise storage_fs.DeleteJournalError("delete_incomplete")
    storage_fs.remove_journal("ai-run", project_id, run_id)


# 503daac8 introduced manifests on 2026-08-28. The run ID has only a date,
# so same-day directories cannot be classified safely as pre-manifest.
_MANIFEST_INTRODUCED_DATE = datetime(2026, 8, 28, tzinfo=timezone.utc).date()


def _aware_time(value: object) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (TypeError, ValueError):
        return None


def _terminal_scratch_run(project_id: str, run_id: str, now: datetime) -> tuple[Optional[dict], str]:
    """Require a matching finished DB row and no in-memory or durable lease owner."""
    if _svc().is_run_live(run_id):
        return None, "live_run"
    try:
        if db_group_ai_leases.get_by_run_id(run_id) is not None:
            return None, "lease_present"
        row = db_ai_invoke_runs.get(run_id)
    except Exception:
        return None, "durable_state_unavailable"
    if row is None or row.get("project_id") != project_id or row.get("status") != "finished":
        return None, "terminal_record_missing"
    started = _aware_time(row.get("started_at"))
    finished = _aware_time(row.get("finished_at"))
    if started is None or finished is None or finished < started:
        return None, "terminal_time_invalid"
    if started.strftime("%Y%m%d") != run_id[4:12]:
        return None, "run_date_mismatch"
    if now - finished < scratch_retention.effective_retention():
        return None, "retention_active"
    return row, "terminal"


def _legacy_candidate(project_id: str, run_id: str, child: Path, now: datetime) -> tuple[bool, str]:
    """Classify only a pre-503daac8, manifest-absent direct managed child."""
    if not _RUN_ID_RE.fullmatch(run_id):
        return False, "invalid_run_id"
    try:
        run_date = datetime.strptime(run_id[4:12], "%Y%m%d").date()
        if run_date >= _MANIFEST_INTRODUCED_DATE:
            return False, "not_pre_manifest"
        root = _project_scratch_root(project_id)
        if (_svc()._is_reparse_or_symlink(root.parent)
                or _svc()._is_reparse_or_symlink(root)
                or _svc()._is_reparse_or_symlink(child)):
            return False, "reparse_or_symlink"
        root_resolved = root.resolve(strict=True)
        resolved = child.resolve(strict=True)
        if resolved.parent != root_resolved or child.parent.resolve(strict=True) != root_resolved:
            return False, "outside_or_nested"
        if not resolved.is_dir() or resolved.name != run_id:
            return False, "path_identity_mismatch"
        if any((resolved / name).exists() or (resolved / name).is_symlink() for name in (
            SCRATCH_MANIFEST_NAME, SCRATCH_MANIFEST_NAME + ".tmp",
            SCRATCH_MANIFEST_NAME + ".update",
        )):
            return False, "manifest_present_invalid"
        modified = datetime.fromtimestamp(child.stat().st_mtime, timezone.utc)
        if now - modified < scratch_retention.effective_retention():
            return False, "legacy_recently_modified"
    except (OSError, RuntimeError, ValueError):
        return False, "legacy_path_unverifiable"
    return True, "legacy_candidate"


def _delete_legacy_scratch(project_id: str, run_id: str, child: Path, now: datetime) -> tuple[bool, str]:
    """Recheck path, manifest absence, and durable state immediately before removal."""
    try:
        with storage_fs.journal_lock("ai-run", project_id, run_id):
            valid, reason = _legacy_candidate(project_id, run_id, child, now)
            if not valid:
                return False, reason
            row, reason = _terminal_scratch_run(project_id, run_id, now)
            if row is None:
                return False, reason
            if row.get("execution_nonce") or ai_run_identity.get_store()._fetch_one(
                    "SELECT run_id FROM ai_run_owners WHERE run_id = ?", [run_id]):
                return False, "legacy_owner_conflict"
            if storage_fs.journal_exists("ai-run", project_id, run_id):
                return False, "delete_failed"
            modified = datetime.fromtimestamp(child.stat().st_mtime, timezone.utc).isoformat()
            record = _scratch_delete_record(project_id, run_id, child, reason="legacy_terminal",
                eligibility={"basis": "legacy_mtime", "at": modified, "finished_at": row["finished_at"]})
            _remove_journaled_scratch(project_id, run_id, record)
    except Exception as exc:
        _scratch_delete_failure(run_id, "legacy_delete", exc)
        return False, "delete_failed"
    _safe_scratch_log(project_id, run_id, child, "deleted", "verified_legacy_terminal")
    return True, "deleted"


def _recorded_scratch_eligible(project_id: str, run_id: str, record: dict, now: datetime) -> bool:
    """Resume evidence only; never broaden the ordinary manifest/legacy validators."""
    if _svc().is_run_live(run_id) or db_group_ai_leases.get_by_run_id(run_id) is not None:
        return False
    row = db_ai_invoke_runs.get(run_id)
    if record["kind"] == "rollback":
        planned = record["planned"] or {}
        created = _aware_time(planned.get("created_at"))
        return (planned.get("owner") == "flowgate.ai-invoke" and planned.get("id") == run_id
                and ai_run_identity.scratch_owner(project_id, run_id, planned.get("execution_nonce"))
                and row is None and created is not None
                and now - created >= scratch_retention.effective_retention())
    manifest = record["manifest"]
    if manifest is not None and (not ai_run_identity.scratch_owner(
            project_id, run_id, manifest.get("execution_nonce"))
            or row is not None and row.get("execution_nonce") != manifest.get("execution_nonce")):
        return False
    if manifest is None:
        modified = _aware_time(record["eligibility"].get("at"))
        if (record["reason"] != "legacy_terminal" or record["eligibility"].get("basis") != "legacy_mtime"
                or datetime.strptime(run_id[4:12], "%Y%m%d").date() >= _MANIFEST_INTRODUCED_DATE
                or modified is None or now - modified < scratch_retention.effective_retention()):
            return False
        # The original mtime is authoritative after our own partial deletion.
        for name in (SCRATCH_MANIFEST_NAME, SCRATCH_MANIFEST_NAME + ".tmp", SCRATCH_MANIFEST_NAME + ".update"):
            if storage_fs.path_present(Path(record["target"]) / name):
                return False
        terminal, _ = _terminal_scratch_run(project_id, run_id, now)
        return (terminal is not None and not terminal.get("execution_nonce")
                and ai_run_identity.get_store()._fetch_one(
                    "SELECT run_id FROM ai_run_owners WHERE run_id = ?", [run_id]) is None)
    valid_policies = (
        {"retention_days": SCRATCH_RETENTION_DAYS, "delete_on_complete": True},
        {"retention_source": "system_settings", "delete_on_complete": True},
    )
    if (manifest.get("schema") != SCRATCH_MANIFEST_SCHEMA or manifest.get("owner") != "flowgate.ai-invoke"
            or manifest.get("project_id") != project_id or manifest.get("run_id") != run_id
            or manifest.get("scratch_path") != str(Path(record["target"]).resolve(strict=True))
            or manifest.get("policy") not in valid_policies
            or manifest.get("completed_at") != record["completed_at"]):
        return False
    completed = _aware_time(manifest.get("completed_at"))
    if completed is None:
        if manifest.get("completed_at") is not None:
            return False
        created = _aware_time(manifest.get("created_at"))
        terminal, _ = _terminal_scratch_run(project_id, run_id, now)
        finished = _aware_time(terminal.get("finished_at")) if terminal else None
        return created is not None and finished is not None and created <= finished
    # Completed manifests retain the existing sweep's authority without a DB row.
    # If a row exists, contradictory or active durable ownership blocks resumption.
    if row is not None:
        started, finished = _aware_time(row.get("started_at")), _aware_time(row.get("finished_at"))
        if (row.get("project_id") != project_id or row.get("status") != "finished"
                or started is None or finished is None or finished < started
                or started.strftime("%Y%m%d") != run_id[4:12]):
            return False
    return now - completed >= scratch_retention.effective_retention()


def _resume_pending_scratches(project_id: str, now: datetime) -> set[str]:
    entries = storage_fs.list_journals("ai-run", project_id)
    pending = {entry.record_id for entry in entries}
    for entry in entries:
        try:
            if entry.error:
                raise storage_fs.DeleteJournalError(entry.error)
            with storage_fs.journal_lock("ai-run", project_id, entry.record_id):
                record = storage_fs.read_journal("ai-run", project_id, entry.record_id)
                if not _check_scratch_record_target(project_id, entry.record_id, record):
                    storage_fs.remove_journal("ai-run", project_id, entry.record_id)
                    continue
                target = Path(record["target"])
                manifest_path = target / SCRATCH_MANIFEST_NAME
                if storage_fs.path_present(manifest_path):
                    if (_svc()._is_reparse_or_symlink(manifest_path) or not manifest_path.is_file()
                            or json.loads(manifest_path.read_text(encoding="utf-8")) != record["manifest"]):
                        raise storage_fs.DeleteJournalError("manifest_conflict")
                if _recorded_scratch_eligible(project_id, entry.record_id, record, now):
                    _remove_journaled_scratch(project_id, entry.record_id, record)
        except Exception as exc:
            _scratch_delete_failure(entry.record_id, "resume", exc)
    return pending


def _cleanup_retained_scratches(project_id: str) -> None:
    """Sweep proven retained, crash orphan, and pre-manifest run scratch."""
    try:
        root = _project_scratch_root(project_id)
        now = datetime.now(timezone.utc)
        pending = _resume_pending_scratches(project_id, now)
        if not root.is_dir() or _svc()._is_reparse_or_symlink(root):
            return
        for child in root.iterdir():
            run_id = child.name
            if run_id in pending:
                continue
            if not child.is_dir() or _svc()._is_reparse_or_symlink(child):
                _safe_scratch_log(project_id, run_id, child, "skipped", "not_owned_directory")
                continue
            manifest, reason = _validate_scratch_manifest(project_id, run_id, child)
            if manifest is None:
                if reason != "manifest_missing":
                    _safe_scratch_log(project_id, run_id, child, "skipped", reason)
                    continue
                valid, reason = _legacy_candidate(project_id, run_id, child, now)
                if valid:
                    row, reason = _terminal_scratch_run(project_id, run_id, now)
                    valid = row is not None
                if valid:
                    deleted, reason = _delete_legacy_scratch(project_id, run_id, child, now)
                    if deleted:
                        continue
                _safe_scratch_log(project_id, run_id, child, "skipped", reason)
                continue
            expected_nonce = manifest.get("execution_nonce")
            if not ai_run_identity.scratch_owner(project_id, run_id, expected_nonce):
                _safe_scratch_log(project_id, run_id, child, "retained", "execution_owner_mismatch")
                continue
            durable = db_ai_invoke_runs.get(run_id)
            if durable is not None and durable.get("execution_nonce") != expected_nonce:
                _safe_scratch_log(project_id, run_id, child, "retained", "record_owner_mismatch")
                continue
            completed = _aware_time(manifest.get("completed_at"))
            if completed is None:
                if manifest.get("completed_at") is not None:
                    _safe_scratch_log(project_id, run_id, child, "skipped", "completion_time_invalid")
                    continue
                created = _aware_time(manifest.get("created_at"))
                row, reason = _terminal_scratch_run(project_id, run_id, now)
                finished = _aware_time(row.get("finished_at")) if row else None
                if created is None or finished is None or created > finished:
                    reason = "orphan_evidence_mismatch" if row else reason
                    _safe_scratch_log(project_id, run_id, child, "skipped", reason)
                    continue
                # No manifest rewrite is needed: the durable terminal timestamp is
                # authoritative, and deletion still revalidates manifest identity.
            elif now - completed < scratch_retention.effective_retention():
                _safe_scratch_log(project_id, run_id, child, "retained", "retention_active")
                continue
            if _svc().is_run_live(run_id):
                _safe_scratch_log(project_id, run_id, child, "retained", "live_run")
                continue
            try:
                if db_group_ai_leases.get_by_run_id(run_id) is not None:
                    _safe_scratch_log(project_id, run_id, child, "retained", "lease_present")
                    continue
            except Exception:
                _safe_scratch_log(project_id, run_id, child, "retained", "durable_state_unavailable")
                continue
            deleted, delete_reason = _svc()._delete_owned_scratch(project_id, run_id, child, expected_nonce)
            if not deleted:
                _safe_scratch_log(project_id, run_id, child, "retained", delete_reason)
    except Exception as exc:
        _scratch_delete_failure("", "sweep", exc)


# one AI-run scratch sweep per project at a time, off
# the caller's thread. Since 0090 a retained backlog is really deleted, so a sweep awaited inside
# start_run kept the request -- and the bootstrap's Graph recovery replay -- open for minutes.
# A request that finds its project already sweeping only asks for one more pass after it.
_run_sweep_lock = threading.Lock()
_run_sweeping: set[str] = set()
_run_sweep_again: set[str] = set()


def _claim_run_sweep(project_id: str) -> bool:
    with _run_sweep_lock:
        if project_id in _run_sweeping:
            _run_sweep_again.add(project_id)
            return False
        _run_sweeping.add(project_id)
        return True


def _run_claimed_sweep(project_id: str, sweep: Callable[[str], None]) -> None:
    """Sweep under the project's claim, again while a pass was asked for; always release."""
    try:
        while True:
            sweep(project_id)
            with _run_sweep_lock:
                if project_id not in _run_sweep_again:
                    _run_sweeping.discard(project_id)
                    return
                _run_sweep_again.discard(project_id)
    except BaseException:
        with _run_sweep_lock:
            _run_sweeping.discard(project_id)
            _run_sweep_again.discard(project_id)
        raise


def _run_sweep_in_background(project_id: str, sweep: Callable[[str], None]) -> None:
    try:
        _run_claimed_sweep(project_id, sweep)
    except Exception:
        logger.warning("ai-run scratch sweep failed for project %s", project_id, exc_info=True)


def request_run_scratch_sweep(project_id: str) -> threading.Thread | None:
    """Start the project's retained-scratch sweep on a daemon thread and return at once.

    The delete rules, ownership/lease checks and records are _cleanup_retained_scratches'
    own, unchanged. A thread that cannot start is only logged: the next request or the
    next boot sweeps again, never a synchronous fallback ('s sweep_on_issue shape).
    """
    sweep = _svc()._cleanup_retained_scratches
    if not _claim_run_sweep(project_id):
        return None
    thread = threading.Thread(target=_run_sweep_in_background, args=(project_id, sweep),
                              name="ai-run-scratch-sweep", daemon=True)
    try:
        thread.start()
    except Exception:
        with _run_sweep_lock:
            _run_sweeping.discard(project_id)
            _run_sweep_again.discard(project_id)
        logger.warning("ai-run scratch sweep could not start for project %s", project_id, exc_info=True)
        return None
    return thread


def startup_sweep_run_scratches() -> int:
    """Sweep all known projects after startup lease recovery, including inactive ones.

    Runs on the bootstrap's scratch sweep thread under the same per-project claim, so a
    project a request is already sweeping gets one more pass there instead of a second sweep.
    """
    projects = db_projects.list_projects()
    for project in projects:
        if _claim_run_sweep(project["project_id"]):
            _run_claimed_sweep(project["project_id"], _cleanup_retained_scratches)
    return len(projects)



def prompt_digest(text: Optional[str]) -> tuple[int, Optional[str]]:
    """Keep only the length and sha256 — never the text itself.

    Deciding "did the user's text actually make it in?" does not need the text. Hashing
    the same string again and comparing is enough, and the length alone already settles
    an "an empty value went in" report. Keeping the text would itself leak information.
    """
    if not text:
        return 0, None
    encoded = text.encode("utf-8")
    return len(text), hashlib.sha256(encoded).hexdigest()


def excerpt(text: Optional[str], max_bytes: int = LAST_MESSAGE_EXCERPT_BYTES) -> Optional[str]:
    """One-line, byte-bounded digest of a worker's message.

    Strips list markers / backticks and collapses whitespace so a markdown report reads as a
    sentence in a notification row, then cuts on a UTF-8 CHARACTER boundary — Korean is three
    bytes per character, so a naive byte slice would emit a broken one.
    """
    if not text or not text.strip():
        return None
    cleaned = re.sub(r"(?m)^[\s>]*(?:[-*+]\s+|#{1,6}\s*)", "", text)
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    encoded = cleaned.encode("utf-8")
    if len(encoded) <= max_bytes:
        return cleaned
    return encoded[: max(0, max_bytes - 3)].decode("utf-8", errors="ignore") + "…"


_AUTH_HEADER_RE = re.compile(r"(?i)authorization\s*:\s*[^\s,;]+(?:\s+[^\s,;]+)?")

_BEARER_TOKEN_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{6,}")

# rev5: below this length, a shared prefix between the prompt and the raw output is too
# likely to be ordinary shared prose ("the ", "please ") rather than a genuine echo — the
# same floor `_BEARER_TOKEN_RE` uses for a bare token.
_PROMPT_ECHO_MIN_LEN = 40


def _redact_secrets(text: Optional[str], known_tokens: Optional[Iterable[str]] = None,
                    known_prompts: Optional[Iterable[str]] = None) -> Optional[str]:
    """`stderr_tail`/`stdout_tail` are the provider
    process's raw, unfiltered output — unlike `last_message`, nothing upstream of this
    scrubs them. A provider that echoes its own outgoing `Authorization: Bearer ...` call
    (or any bare `Bearer <token>` fragment) on failure must not have that value ride
    verbatim into `stop_last_message_excerpt`, which `active_all`/the miniplayer show to
    every user with chain visibility, not just whoever owns the credential.

    rev4 (review finding): the two regexes above only catch a token wearing an
    `Authorization:`/`Bearer ` label. The run's own raw task token never wears one — it
    reaches the provider process unlabeled, as the `FLOWGATE_TOKEN` env var — so a
    process that dumps its own environment or echoes that value bare on failure slips past
    both patterns untouched. `known_tokens` is the run's actual raw token(s) (this attempt's
    current one plus every earlier attempt's, from `_note_issued_raw_token`); each is erased
    by exact literal match, independent of any label.

    (review finding): none of the above touches the PROMPT itself — the earlier implementation bans
    that separately from a credential ("do not expose tokens, Authorization,
    full prompts, or unlimited stdout"). A CLI worker that rejects its own stdin ("invalid input, got: <prompt>"
    is the shape a parse error takes) echoes the exact text this run wrote to the child's
    stdin — `run["mention"]`, set at issue time and again on every reissued retry
    — into `last_message`/`stderr_tail`/`stdout_tail` untouched by either regex or
    `known_tokens`, and a SHORT prompt fits whole inside `LAST_MESSAGE_EXCERPT_BYTES`, so
    `excerpt()` alone never trims it away. `known_prompts` is every prompt text this run has
    written to a provider's stdin — the current attempt's and every earlier (possibly
    already-rotated) attempt's, from `_note_issued_prompt`, the same rotation problem
    `known_tokens` already solves. Each is erased like a known token when it appears whole.
    Stdin was written to the child exactly once, front to back, so a provider that only
    echoes back part of what it read (its own output got cut off first) still echoes a
    PREFIX of the prompt, never an arbitrary interior slice — the loop below binary-searches
    for the longest such prefix still present verbatim (each shorter prefix of a present
    prefix is also present, so "is prompt[:k] in text" is monotonic and halves correctly)
    and erases that instead.

    rev6 (review finding): the prompt search MUST run against the ORIGINAL text, before the
    header/token substitutions below ever touch it — an issued FlowGate prompt routinely
    embeds this run's own `Authorization: Bearer <token>`/raw-token material as task context,
    and a provider that echoes it back echoes it unmodified. Doing header/token redaction
    first (the rev5 order) rewrites that embedded credential in-place, so no prefix of the
    ORIGINAL prompt beyond the credential can still be found verbatim in the mutated string —
    the binary search then tops out at the substring before the credential, and the
    confidential suffix that followed `Bearer <token>` in the prompt survives untouched. Doing
    the prompt search/removal FIRST sidesteps this entirely: the match is against the
    unmutated text, so whatever prefix truly echoed — credential and all — is found and
    erased as one block, before there is anything left for the header/token regexes to
    rewrite out from under it. Header/token redaction still runs afterward, unchanged, to
    catch credential material that appears outside of what got echoed as prompt.

    rev7 (review finding): `known_prompts` is a SET, and retry/reissue tracking (see
    `_note_issued_prompt`) deliberately keeps every earlier attempt's prompt around alongside
    the current one — so two retained prompts can legitimately overlap, one a literal prefix
    of the other (a reissued retry commonly reuses the whole prior prompt text and appends
    more). Iterating a set in whatever order Python happens to hash it into is not a security
    boundary. If the SHORTER prompt P is processed before the longer P+S and the provider
    echoed the full P+S, the binary search against P finds all of P present and
    `redacted.replace(prompt[:match_len], ...)` erases exactly that P-length span — leaving
    the confidential suffix S sitting right after it in the output. Worse, P+S's own turn
    then finds nothing: the P-prefix of P+S it binary-searches for no longer exists verbatim
    in `redacted` (that span was just replaced), so its match tops out at 0 and it erases
    nothing. Processing LONGEST prompts first closes this: a longer retained prompt is
    searched and erased as one whole block before any shorter prompt that happens to be one
    of its prefixes gets a turn, so the shorter prompt's own search — now run against text
    that already has that whole span replaced — correctly finds nothing left to do instead of
    carving out a partial, suffix-leaking match.
    """
    if not text:
        return text
    redacted = text
    for prompt in sorted((p for p in known_prompts or () if p), key=len, reverse=True):
        if len(prompt) < _PROMPT_ECHO_MIN_LEN:
            continue
        lo, hi, match_len = _PROMPT_ECHO_MIN_LEN, len(prompt), 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if prompt[:mid] in redacted:
                match_len = mid
                lo = mid + 1
            else:
                hi = mid - 1
        if match_len >= _PROMPT_ECHO_MIN_LEN:
            redacted = redacted.replace(prompt[:match_len], "[redacted prompt]")
    redacted = _AUTH_HEADER_RE.sub("Authorization: [redacted]", redacted)
    redacted = _BEARER_TOKEN_RE.sub("Bearer [redacted]", redacted)
    for token in known_tokens or ():
        if token and len(token) >= 6:
            redacted = redacted.replace(token, "[redacted]")
    return redacted


def _note_issued_raw_token(run: dict, token: Optional[str]) -> None:
    """Remember every raw task token this run has handed a provider process, so a later `_redact_secrets` call can scrub an unlabeled echo of it.

    Deliberately NOT one of the explicit fields `_persist_run_record`/`finished_payload`
    copy out of `run` — both build their own whitelisted dicts rather than serializing
    `run` wholesale, so this stays process-memory-only and is never persisted or broadcast.
    """
    if not token:
        return
    run.setdefault("_issued_raw_tokens", set()).add(token)


def _known_run_raw_tokens(run: dict) -> set[str]:
    return {t for t in run.get("_issued_raw_tokens") or () if t}


def _note_issued_prompt(run: dict, mention: Optional[str]) -> None:
    """Remember every prompt text this run has handed a provider process's stdin — the
    initial one and each reissued retry's, mirroring
    `_note_issued_raw_token`. A rotated-out EARLIER attempt's own prompt can still be the
    thing echoed into ITS archived `fallback_history` detail, so redacting only the
    CURRENT `run["mention"]` (which a reissue overwrites in place) would miss it —
    same rotation problem the raw-token set already solves. Process-memory-only, same as
    the token set: never one of `_persist_run_record`/`finished_payload`'s explicit fields.
    """
    if not mention:
        return
    run.setdefault("_issued_prompts", set()).add(mention)


def _known_run_prompts(run: dict) -> set[str]:
    return {p for p in run.get("_issued_prompts") or () if p}


def _actual_work_executor_provider_id(run: dict) -> Optional[str]:
    """The provider that ACTUALLY ran THIS run's hop — the caller decides whose run it is.

    `run["continuation_selected_provider_id"]` is the chain HEAD picked
    before this attempt ran and is never updated afterward. When startup fell back past
    that head, `_execute_provider_chain` moved `run["provider_id"]` to whichever provider
    actually started (worker.py) — that is the one whose output this run's hop produced,
    so it must win here, with the original head as the only fallback (a run whose hop
    never reached `_execute_provider_chain` at all, e.g. one still being admitted).

    A review/rework hop's OWN run answers this with ITS OWN provider, not the work hop's —
    callers that must not let a reviewer's pick leak into the captured work executor (e.g.
    `chain._handoff_bundle`/`_maybe_auto_resume_hop`) rely on the handoff bundle already
    holding a captured value and never call this against that later run for that purpose.
    """
    return run.get("provider_id") or run.get("continuation_selected_provider_id")


def _svc():
    """The `ai_invoke_service` compatibility shim, resolved at CALL time.

    The package's one compatibility seam, defined here and imported by every module
    that needs it, so there is a single place that explains it.

    WHY a lookup and not an import: every `monkeypatch.setattr(<any alias of
    ai_invoke_service>, "<name>", fake)` in the existing suite replaces the attribute on
    THAT module object, so a seam has to be read from it at the moment of use, not bound
    once at import time. Roughly thirty tests reset the run registry the same way, with
    a whole-object `svc._runs = {...}` reassignment a bound name would never see.

    WHY at call time and not a module-level `import ai_invoke_service as svc`: that
    import would put the shim back into this package's own graph and make the direction
    cyclic -- `ai_invoke_service` -> `facade` -> every module here -> `ai_invoke_service`
    -- which breaks the moment a fresh interpreter enters at `facade`. Deferring it keeps
    the package's imports strictly one-way while leaving the seam
    working byte for byte. It is the pattern the pre-package `ai_invoke_runtime.py`
    already used for exactly this reason.
    """
    from flowgate.ai.invoke import service as ai_invoke_service
    return ai_invoke_service


def _absolute_cap_sec() -> int:
    """The run's hard ceiling, in seconds.

    Admission, finalization, and the CLI watchdog share the same ceiling.
    Resolve it at call time so a test can shorten the timeout for a single run.
    """
    return _svc().RUN_TIMEOUT_CAP_SEC


def _absolute_remaining_sec(run: dict) -> float:
    """Seconds left before the run's hard ceiling.

    Measured from `started_mono` — the HOP's start, not the attempt's — so a no-output
    retry inherits what is left of the four hours instead of being handed a fresh four.
    """
    cap = run.get("chat_timeout_sec") if run.get("chat_timeout_policy") else _absolute_cap_sec()
    return float("inf") if cap is None else cap - (_svc()._now_mono() - run["started_mono"])


def group_resume_lock(group_id: str) -> threading.Lock:
    svc = _svc()
    with svc._group_resume_locks_guard:
        lock = svc._group_resume_locks.get(group_id)
        if lock is None:
            lock = svc._group_resume_locks[group_id] = threading.Lock()
        return lock


def active_run_for_group(group_id: str) -> Optional[dict]:
    svc = _svc()
    with svc._runs_lock:
        for run in svc._runs.values():
            if run["group_id"] == group_id and run["status"] != "finished":
                return run
    return None


def get_run_record(run_id: str) -> Optional[dict]:
    svc = _svc()
    with svc._runs_lock:
        return svc._runs.get(run_id)


def record_run_write_plan(run_id: str, write_plan: dict) -> bool:
    """Attach a write plan to the run it belongs to (the earlier change the earlier implementation
    item 1 / the earlier implementation): the worker-token submission endpoint's ONLY write
    into the ai-invoke run record. A run is normally still live when its own
    write-plan turn submits this (the run has not exited yet), so the ordinary
    path mutates the SAME dict `_runs` holds, under its lock -- the next
    `finalize._persist_run_record` upsert then carries `write_plan` into the
    durable row exactly like every other in-memory field. The already-finished
    fallback (a race between the submission call and this process's own
    finalize) goes straight to the durable row via `db.ai_invoke_runs.set_write_plan`
    instead, so neither path can silently no-op and leave a submitted plan
    unreachable from `GET /ai-invoke/{run_id}`. Returns whether either path found
    a matching run/row."""
    svc = _svc()
    with svc._runs_lock:
        run = svc._runs.get(run_id)
        if run is not None:
            run["write_plan"] = write_plan
            return True
    from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

    return db_runs.set_write_plan(run_id, write_plan)


def record_review_submission_rejection(run_id: Optional[str], rejection: Optional[dict]) -> bool:
    """Note on the live run that the server turned its review submission away (or clear it).

    A reviewer that DID submit a verdict the inbox refused (``review_receipt_rejected`` and
    the like) leaves no review row, exactly like a reviewer that never submitted. Without
    this note both read as "no verdict" and the stop names the wrong cause. The inbox review
    route writes it for every refused submission of a run-bound token and clears it when a
    verdict is stored; the stop texts read it back through
    ``review_submission_rejection_label``. Only a live run is touched: once the run has
    finished its stop has already been decided, so there is nothing left to tell."""
    if not run_id:
        return False
    svc = _svc()
    with svc._runs_lock:
        run = svc._runs.get(run_id)
        if run is None:
            return False
        if rejection is None:
            run.pop("review_submission_rejection", None)
        else:
            run["review_submission_rejection"] = dict(rejection)
        return True


def review_submission_rejection_label(run: Optional[dict]) -> Optional[str]:
    """``code: reason (HTTP n)`` of the run's last refused review submission, or None."""
    rejection = (run or {}).get("review_submission_rejection")
    if not isinstance(rejection, dict):
        return None
    code = rejection.get("code") or "rejected"
    reason = rejection.get("reason")
    label = f"{code}: {reason}" if reason else str(code)
    if rejection.get("http_status"):
        label += f" (HTTP {rejection['http_status']})"
    return label


# The progress signal name a test_run hop's own evidence upload / result record shows up
# under in `last_progress_signal` and `stall_basis`.
TEST_RECORD_SIGNAL = "test_record"


def progress_window_lock():
    """The one lock that orders a no-progress verdict against a progress record.

    ``note_test_record_progress`` moves ``stall_anchor_mono`` from a request thread, not
    from the watchdog that judges it. Both the CLI watchdog's kill claim and the remote
    watch's no-progress verdict re-read the anchor (``no_progress_due``) and mark
    ``watchdog_kill`` while holding this lock, and the record checks ``watchdog_kill``
    under it too. So a record either lands first and is seen by the verdict, or lands
    after a verdict already made and credits nothing. It is ``_runs_lock`` itself (a
    plain Lock): never call a verdict while already holding it.
    """
    return _svc()._runs_lock


def no_progress_due(run: dict, now: float) -> bool:
    """Has *run*'s current no-progress window run out at *now*? Reads the LATEST anchor.

    A verdict taken from an anchor read earlier is stale the moment a progress record
    lands; callers that turn this answer into a stop hold ``progress_window_lock()``
    across this check and the claim.
    """
    timeout = run.get("timeout_sec")
    if timeout is None:
        return False
    anchor = run.get("stall_anchor_mono")
    if anchor is None:
        anchor = run.get("started_mono")
    if anchor is None:
        return False
    return now - anchor >= float(timeout)


def note_test_record_progress(token: Optional[dict], ts_id: str, kind: str) -> bool:
    """Credit a SUCCESSFUL evidence upload / result record as progress of its test_run run.

    Neither request moves a signal the no-progress watchdog watches: evidence is a file
    row on the TS (no new document seq), and a result record or overall comment updates
    the TS/TSR records in place (no worktree path changes). A card AI busy recording its
    results was therefore ended as ``no_progress``. The caller only gets here after the
    request succeeded -- a refused or failed (4xx/5xx) request is never credited.

    Bound exactly: a worker token (never a user session, never a chat) with action scope
    ``test_run`` on *ts_id*, and the live run whose token it is, still on that same
    test_run hop of that TS. Anything else is ignored. Only the no-progress window moves
    -- the same ``stall_anchor_mono`` both the CLI watchdog and the remote watch compare
    against; the threshold, the absolute ceiling and every other run stay as they were.
    Returns whether a run was credited.
    """
    if not token or token.get("_is_user_jwt") or token.get("action_scope") != "test_run":
        return False
    token_id = token.get("token_id")
    if not token_id or not ts_id or token.get("doc_ref") != ts_id:
        return False
    from flowgate.infra.db.connection import now_iso
    svc = _svc()
    # The same lock a no-progress verdict holds while it re-reads the anchor and claims
    # the stop (``progress_window_lock``): a record never slips in between the two.
    with progress_window_lock():
        for run in svc._runs.values():
            if run.get("status") == "finished" or run.get("chat_timeout_policy"):
                continue
            if token_id not in (run.get("current_token_id"), run.get("token_id")):
                continue
            hop = run.get("register_context") or {}
            if (hop.get("action", run.get("action_scope")) != "test_run"
                    or hop.get("doc", run.get("doc_ref")) != ts_id):
                return False
            if run.get("watchdog_kill") is not None:
                # This attempt's stop was already decided (no_progress / absolute_cap)
                # before this record landed: moving the anchor now would only make the
                # diagnostics contradict the verdict.
                return False
            now, at = svc._now_mono(), now_iso()
            run["last_test_record_progress"] = {"at": at, "kind": TEST_RECORD_SIGNAL, "record": kind}
            run["stall_anchor_mono"] = now
            run["last_progress_mono"] = now
            run["last_progress_at"] = at
            run["last_progress_signal"] = TEST_RECORD_SIGNAL
            run["stall_basis"] = TEST_RECORD_SIGNAL
            run["progress_observations"] = int(run.get("progress_observations") or 0) + 1
            run["last_activity_at"] = at
            run["last_activity_signal"] = TEST_RECORD_SIGNAL
            run["activity_observations"] = int(run.get("activity_observations") or 0) + 1
            return True
    return False


def is_run_live(run_id: str) -> bool:
    """Is *run_id* an admission this process still tracks and has not finished?

    The one definition of "alive" shared by the lease-owner mutation gate
    (``mutation_policy._locked``), the manual lease-release guard, and the
    ``GET /ai-invoke/leases`` route — a duplicated check here is exactly how the
    screen and the server told two different stories before.
    """
    run = get_run_record(run_id)
    return run is not None and run.get("status") != "finished"


def list_live_runs(*, group_id: Optional[str] = None, project_id: Optional[str] = None) -> list[dict]:
    """In-memory runs still going, scoped to exactly one of group/project (caller's
    choice) — the "live" half of GET /ai-invoke/runs."""
    svc = _svc()
    with svc._runs_lock:
        snapshot = list(svc._runs.values())
    items = []
    for run in snapshot:
        if run["status"] == "finished":
            continue
        if group_id is not None and run["group_id"] != group_id:
            continue
        if project_id is not None and run["project_id"] != project_id:
            continue
        items.append(run_list_item_live(run))
    return items


def run_list_item_live(run: dict) -> dict:
    status = run["status"]
    if status == "running" and run.get("pause_requested"):
        status = "pause_requested"
    provider = run.get("provider") or {}
    return {
        "run_id": run["run_id"],
        "group_id": run["group_id"],
        "project_id": run["project_id"],
        "doc_ref": run["doc_ref"],
        "mode": run["mode"],
        "status": status,
        "provider_id": provider.get("id") or run.get("provider_id"),
        "provider_name": provider.get("name"),
        "docs_target": run.get("docs_target"),
        "attempts_used": int(run.get("attempts_used") or 0),
        "hop_item_seq": run.get("hop_item_seq"),
        "started_at": run.get("started_at"),
        # the finish-only columns stay null on a live row — present, not
        # omitted, so a client can render every item through the same column set.
        "outcome": None,
        "docs_reached": None,
        "end_reason": None,
        "stop_code": None,
        "resumable": None,
        "finished_at": None,
        "duration_ms": None,
        "last_message_excerpt": None,
    }
