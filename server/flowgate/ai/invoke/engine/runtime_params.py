"""AI invoke engine parameters: timeouts, retry budgets, stop codes, notification sets and the
API tool schemas.

Moved out of ``runtime`` unchanged; ``runtime`` re-exports every name, so
``runtime.<NAME>`` and ``from flowgate.ai.invoke.engine.runtime import <NAME>`` keep working.
"""

from __future__ import annotations

import math
import os
import re
from typing import Optional

from flowgate.ai.providers import execution_policy as ai_execution_policy_service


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

# A turn that got a new piece of a pasted text file (or a new search in one) does not use up the cap above: one answer
# holds 15,000 bytes, so reading a long text to its end takes more turns than that. At most this many such turns in a
# run, enough for the largest file (5MB / 15,000 bytes = 350); the same piece asked for again counts as any other turn.
API_TEXT_READ_MAX_TURNS = 400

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
        "commit_message": {
            "type": "string",
            "description": (
                "TR: English (ASCII) single line, at most 200 characters; recommended type(scope): summary. "
                "Required for a TR; ignored for other document types."
            ),
        },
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
