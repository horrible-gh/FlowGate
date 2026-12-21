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
import logging
import re
import threading
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from fastapi import HTTPException

# The log channel and the `_svc()` seam live in `runtime_seam`; the parameters and the
# per-run scratch directory moved to `runtime_params` and `run_scratch`. Every name is
# re-exported here so `runtime.<name>` and `from ...engine.runtime import <name>` keep working.
from flowgate.ai.invoke.engine.runtime_seam import _svc, logger  # noqa: F401
from flowgate.ai.invoke.engine.runtime_params import (  # noqa: F401
    RUN_TIMEOUT_BASE_SEC, RUN_TIMEOUT_CAP_SEC, FAST_FAIL_WINDOW_SEC, SCRATCH_RETENTION_DAYS,
    LAST_MESSAGE_MAX_BYTES, OUTPUT_TAIL_BYTES, SOURCE_DIRTY_FILES_LIMIT, API_MAX_TURNS_PER_DOC,
    API_CONFLICT_TURNS_PER_CHUNK, API_CONFLICT_MAX_TURNS, API_CONFLICT_SOURCE_CALLS_PER_TURN,
    API_CONFLICT_MAX_TOKENS, API_TOOL_RESULT_MAX_CHARS, API_STARTUP_TRANSPORT_MAX_RETRIES,
    API_STARTUP_TRANSPORT_BACKOFF_SEC, API_MAX_TOOL_NUDGES, _DEFAULT_ORACLE_SETTLE_SEC,
    _oracle_settle_sec, ORACLE_SETTLE_SEC, CONCURRENT_RUNS_PER_GROUP, POST_PROCESS_RECOVERY_SEC,
    HOP_TIMEOUT_SEC, STEP_TIMEOUT_MIN_SEC, STEP_TIMEOUT_MAX_SEC, NO_OUTPUT_MAX_ATTEMPTS,
    restart_max_attempts_choices, RESTART_MAX_ATTEMPTS_DEFAULT, RETRY_MIN_REMAINING_SEC,
    LAST_MESSAGE_EXCERPT_BYTES, RUN_LIST_LIMIT_DEFAULT, RUN_LIST_LIMIT_MAX, STALL_POLL_INTERVAL_SEC,
    STALL_WATCHDOG_JOIN_SEC, REVIEW_COUNT_DEFAULT, REVIEW_ROUNDS_NO_LIMIT, REVIEW_STALL_ROUNDS,
    REVIEW_REASON_MAX_FINDINGS, REVIEW_REASON_MAX_CHARS, REVIEW_VERDICTS, WORK_HOP_KIND,
    REVIEW_HOP_KIND, REWORK_HOP_KIND, CHAIN_MEMBER_HOP_KINDS, REVIEW_EXHAUSTED_STOP_CODE,
    REVIEW_CAP_REACHED_STOP_CODE, REVIEW_VERDICT_HOLD_STOP_CODE, REVIEW_STALLED_STOP_CODE,
    REVIEW_NO_VERDICT_STOP_CODE, REVIEW_REJECT_DENIED_STOP_CODE, REVIEW_REJECT_FAILED_STOP_CODE,
    QUESTION_ANSWER_UNVERIFIED_STOP_CODE, REVIEW_STOP_CODES, TEST_RUN_PENDING_STOP_CODE,
    TEST_GATE_BLOCKED_STOP_CODE, REWORKER_UNAVAILABLE_STOP_CODE, RESUMABLE_STOP_CODES,
    ENGINE_NOTIFY_STOP_CODES, INBOX_NOTIFY_STOP_CODES, NOTIFY_STOP_CODES, PARK_NOTIFY_STOP_CODES,
    HOP_HANDOFF_STOP_CODE, HOP_HANDOFF_GRACE_SEC, REVIEW_LOOP_SWEEP_GRACE_SEC,
    REVIEW_LOOP_ORPHAN_TTL_SEC, REVIEW_LOOP_SWEEP_EVERY_TICKS, HOP_HANDOFF_INTERRUPTED_STOP_CODE,
    HOP_HANDOFF_FAILED_STOP_CODE, PROVIDER_UNAVAILABLE_CODE, PROVIDER_UNAVAILABLE_MESSAGE,
    ANTHROPIC_VERSION, API_CALL_MAX_TIMEOUT_SEC, API_MAX_TOKENS, _CHAT_TOOL_NAME, _CHAT_TOOL_DESC,
    _CHAT_TOOL_SCHEMA, _SEQUENCE_EDIT_TOOL_NAME, _SEQUENCE_EDIT_TOOL_DESC,
    _SEQUENCE_EDIT_TOOL_SCHEMA, _REGISTER_TOOL_NAME, _REGISTER_TOOL_DESC, _REGISTER_TOOL_SCHEMA,
    _DECIDE_TOOL_NAME, _DECIDE_TOOL_DESC, _DECIDE_TOOL_SCHEMA, _RESOLVE_TOOL_NAME,
    _RESOLVE_TOOL_DESC, _RESOLVE_TOOL_SCHEMA,
)
from flowgate.ai.invoke.engine.run_scratch import (  # noqa: F401
    _sanitize_project_name, _project_scratch_root, SCRATCH_MANIFEST_NAME, SCRATCH_MANIFEST_SCHEMA,
    _RUN_ID_RE, _safe_scratch_log, _is_reparse_or_symlink, _atomic_write_manifest, _manifest_for,
    ScratchPathConflict, _create_scratch, _validate_scratch_manifest, _mark_scratch_completed,
    _delete_owned_scratch, _scratch_delete_failure, _scratch_path_key, _scratch_delete_record,
    _check_scratch_record_target, _remove_journaled_scratch, _MANIFEST_INTRODUCED_DATE, _aware_time,
    _terminal_scratch_run, _legacy_candidate, _delete_legacy_scratch, _recorded_scratch_eligible,
    _resume_pending_scratches, _cleanup_retained_scratches, _run_sweep_lock, _run_sweeping,
    _run_sweep_again, _claim_run_sweep, _run_claimed_sweep, _run_sweep_in_background,
    request_run_scratch_sweep, startup_sweep_run_scratches,
)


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
