"""whose turn an unanswered AI-asked question is.

A card AI's question is part of the run. It is either

- the AI's turn (``ai_turn``): no responder claimed it yet, a responder answers it now (``dispatched``), or an AI-side
  failure that is tried again with another candidate AI (``retry_due``, rule 2); or
- a person's turn (``human_turn``): the responder handed it to a person under the question policy (rule 3,
  ``user_decision``), there is no AI other than the asker (``no_independent_responder`` and the other set-up codes of
  ``PERSON_CODES``, rule 2's only exception), or a person pressed Stop while an AI answered it (``STOPPED_BY_USER``,
  4.3.2). Nothing else makes a question a person's: spent AI retries never do.

Rule 2 retry: a failed responder (its start or its answer) whose code is not a person's is put to the next responder
again, the provider that failed last moved to the end of the candidates (``rotate``) so another AI goes first; with one
candidate the same AI tries again. Fast retries: up to ``RESPONDER_ATTEMPTS_MAX`` responder runs claimed for the item (the
durable ``responder_attempts``) and ``RETRY_DISPATCH_MAX`` retry dispatches per item in this process (an admission
refusal claims nothing), each on the next event of the Flow (a run's end, an answer, the run read's reconcile) — right
after the failed responder's own end. Once that bound is spent (``spent``) the question is still the AI's: it waits
``RETRY_BACKOFF_SEC`` (``retry_waiting``) and is tried again (``retry_due``), one try per interval, for as long as it
is unanswered — a timer (``schedule_retry``) runs the Flow's reconcile when the interval is over, and keeps
running (``_retry_fire``: every ``RETRY_RECHECK_SEC``) while that reconcile put nothing out — the Flow busy, a paused run,
a failed read — so a missed try never ends the retries. It never becomes a person's by failing (0001-R 4.3.1 rule 2: "retry after exhausting candidates rather than handing off to a person"), so it keeps
blocking its card's successors and the run's completion (rule 4).

Rule 4 (``blocking_nodes``): the nodes of a run whose question is still the AI's turn — the run neither opens their
successors nor completes while one is left (``settle``). A person's-turn question never blocks: it is what 4.3.1 rule 4
lets remain.

Reads only, except ``stop_ai_turns`` (one CAS write on each item) and the in-process retry bookkeeping.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

from flowgate.shared import locale as request_locale
from flowgate.shared import stored_messages

_log = logging.getLogger(__name__)

AI, HUMAN = "ai", "human"
# the card [Q] state the screen shows (``run_service.node_run_wire`` ``question_state``)
STATE_AI_ANSWERING = "ai_answering"             # "AI answering"
STATE_AWAITING_HUMAN = "awaiting_human"         # "Waiting for human answer"

RUN_IN_PROGRESS = "run_in_progress"
NO_INDEPENDENT_RESPONDER = "no_independent_responder"
USER_DECISION_REQUIRED = "user_decision_required"
STOPPED_BY_USER = "stopped_by_user"
# failure codes that are a person's turn: no AI other than the asker / the card's set-up cannot tell one (rule 2's
# exception, "Configuration or infrastructure issue"), and the hand-offs above. Every other failure code is an AI-side failure (rule 2) —
# ``responder_retry_exhausted`` too, which an earlier build of this card wrote on spent retries: it is tried again.
PERSON_CODES = frozenset({
    NO_INDEPENDENT_RESPONDER, "asker_unknown", "card_settings_unreadable", "designated_is_asker",
    "designated_not_enabled", USER_DECISION_REQUIRED, STOPPED_BY_USER,
})
RESPONDER_ATTEMPTS_MAX = 6                      # fast retries: responder runs claimed for one question (durable)
RETRY_DISPATCH_MAX = 4                          # fast retries: retry dispatches of one question in this process
RETRY_BACKOFF_SEC = 300                         # after the fast retries: one more try per interval, never a person's
RETRY_RECHECK_SEC = 60                          # a timer whose reconcile put nothing out (or an overdue item) checks again

# why a person's turn, as the Q tells it (``handoff_kind``)
KIND_POLICY = "policy"
KIND_NO_RESPONDER = "no_independent_responder"
KIND_STOPPED = "stopped_by_user"
# rule 3: the escalation's policy item, first line of its message (a stored format)
POLICY_PREFIX = stored_messages.POLICY_PREFIX

_retries: dict[tuple[int, int], int] = {}
_backoff: dict[int, float] = {}                 # item id -> when its spent retries began their wait (monotonic)
_timers: dict[int, threading.Timer] = {}        # item id -> the pending interval retry
_lock = threading.Lock()


def _answered(item: dict) -> bool:
    return bool(int(item.get("answer_count") or 0))


def unclaimed_refusal(item: dict) -> bool:
    """A ``run_in_progress`` refusal before any responder claimed the item: capacity contention, the AI's turn."""
    return (item.get("responder_state") == "failed" and item.get("responder_error_code") == RUN_IN_PROGRESS
            and not item.get("responder_run_id") and not int(item.get("responder_attempts") or 0))


def _ai_failure(item: dict) -> bool:
    """An unanswered question whose responder failed for an AI-side reason (rule 2): not a person's code, and not the
    unclaimed capacity refusal (that one is plain "not started yet")."""
    if _answered(item) or item.get("responder_state") != "failed" or unclaimed_refusal(item):
        return False
    return (item.get("responder_error_code") or "") not in PERSON_CODES


def retry_due(item: dict) -> bool:
    """Rule 2: an AI-side responder failure that goes to a responder again now — within the fast bound at once, after
    it once per ``RETRY_BACKOFF_SEC``. Never a person's."""
    if not _ai_failure(item):
        return False
    return not spent(item) or _backoff_over(item)


def retry_waiting(item: dict) -> bool:
    """Rule 2: an AI-side failure whose fast retries are spent and whose next try waits for its interval — still the
    AI's turn (it blocks its card's successors and the run's completion), only nothing is dispatched yet."""
    return _ai_failure(item) and spent(item) and not _backoff_over(item)


def interval_phase(item: dict) -> bool:
    """Rule 2: an AI-side failure whose fast retries are spent — waiting for its interval (``retry_waiting``) or due
    again (``retry_due``) but not put out yet. Such an item always keeps one timer (``schedule_retry``) until it is
    dispatched, answered or a person's: an overdue item that nothing dispatched is tried again by its timer too."""
    return _ai_failure(item) and spent(item)


def spent(item: dict) -> bool:
    """The fast retries of an AI-side failure are used up (the interval retries go on: ``retry_due``)."""
    return (int(item.get("responder_attempts") or 0) >= RESPONDER_ATTEMPTS_MAX
            or retries(item) >= RETRY_DISPATCH_MAX)


def _item_id(item: dict) -> Optional[int]:
    try:
        return int(item.get("id"))
    except (TypeError, ValueError):
        return None


def _backoff_over(item: dict) -> bool:
    """The spent item's interval is over. Its wait starts the first time it is seen spent (or at its last interval
    retry, ``note_retry``); kept in this process — a restart tries it once at once, then waits again."""
    key = _item_id(item)
    if key is None:
        return False
    now = time.monotonic()
    with _lock:
        since = _backoff.setdefault(key, now)
    return now - since >= RETRY_BACKOFF_SEC


def schedule_retry(flow_id: Optional[str], item: dict, delay: Optional[float] = None) -> bool:
    """Rule 2: a spent item (``interval_phase``: waiting for its interval, or overdue with nothing put out) gets one
    timer that runs the Flow's question reconcile (``question.reconcile``: the dispatch of what is due) when the
    interval is over — no event of the Flow is needed for the next try. An overdue item's timer fires after
    ``RETRY_RECHECK_SEC``. ``delay``: the timer's delay as given (``_retry_fire``'s re-check), for any AI-side failure
    still not put out. One timer per item; True when one was started. Never raises."""
    key = _item_id(item)
    if not flow_id or key is None:
        return False
    if delay is None and not interval_phase(item):
        return False
    with _lock:
        if key in _timers:
            return False
        if delay is not None:
            left = max(1.0, float(delay))
        else:
            now = time.monotonic()
            remaining = RETRY_BACKOFF_SEC - (now - _backoff.setdefault(key, now))
            left = remaining + 1.0 if remaining > 0 else float(RETRY_RECHECK_SEC)
        timer = threading.Timer(left, _retry_fire, args=(flow_id, key))
        timer.daemon = True
        _timers[key] = timer
    try:
        timer.start()
    except Exception:  # noqa: BLE001 — the next event of the Flow tries it instead
        with _lock:
            _timers.pop(key, None)
        _log.warning("question retry timer not started item=%s", key, exc_info=True)
        return False
    _log.info("question responder retries spent item=%s: next try in %.0fs (still the AI's turn)", key, left)
    return True


def _retry_fire(flow_id: str, key: int) -> None:
    """The interval is over: the Flow's question reconcile, then ``_follow_up`` — the timer goes on while the item is
    still an AI-side failure nothing put out (the reconcile skipped it: the Flow's AI busy, a paused run, a failed read
    or a refused start)."""
    with _lock:
        _timers.pop(key, None)
    try:
        from flowgate.flow.card.settings.wait import question as question_wait  # noqa: PLC0415 — it imports this module

        question_wait.reconcile(flow_id)
    except Exception:  # noqa: BLE001
        _log.warning("question interval retry failed flow=%s item=%s", flow_id, key, exc_info=True)
    _follow_up(flow_id, key)


def _follow_up(flow_id: str, key: int) -> None:
    """After an interval timer's reconcile: the item read again. Still an AI-side failure (nothing dispatched it) -> a
    new timer (its interval, or ``RETRY_RECHECK_SEC`` when overdue or not spent); a failed read -> a timer after
    ``RETRY_RECHECK_SEC`` (unknown is never "done"); dispatched, answered, a person's or gone -> no timer (a dispatched
    responder's failure schedules again on its end, ``question._schedule_retries``). Never raises."""
    try:
        from flowgate.flow.card.settings.runtime import question_reads  # noqa: PLC0415

        items = question_reads.open_ai_questions(flow_id)
    except Exception:  # noqa: BLE001 — unknown: try again later, never dropped
        _log.warning("question interval retry re-check read failed flow=%s item=%s: checked again in %ss", flow_id,
                     key, RETRY_RECHECK_SEC, exc_info=True)
        schedule_retry(flow_id, {"id": key}, delay=RETRY_RECHECK_SEC)
        return
    item = next((i for i in items or () if _item_id(i) == key), None)
    if item is None or not _ai_failure(item):
        return                                  # answered, gone, a person's, or put out to a responder now
    if interval_phase(item) and not _backoff_over(item):
        schedule_retry(flow_id, item)           # put out and failed again meanwhile: its next interval
    else:
        _log.info("question interval retry not put out flow=%s item=%s: checked again in %ss", flow_id, key,
                  RETRY_RECHECK_SEC)
        schedule_retry(flow_id, item, delay=RETRY_RECHECK_SEC)


def ai_turn(item: dict) -> bool:
    """The unanswered question is the AI's turn (see the module docstring). An AI-side failure stays the AI's however
    many retries it took (rule 2): only ``PERSON_CODES`` make it a person's."""
    if _answered(item) or (item.get("asker_kind") or "ai") != "ai":
        return False                            # a person's own question is never put to a responder
    state = item.get("responder_state")
    if not state or state == "dispatched":
        return True
    if state != "failed":
        return False                            # user_decision (a person's), answered
    if unclaimed_refusal(item):
        return True
    return (item.get("responder_error_code") or "") not in PERSON_CODES


def turn(item: dict) -> Optional[str]:
    """``ai`` / ``human`` for an unanswered question, None once answered."""
    if _answered(item):
        return None
    return AI if ai_turn(item) else HUMAN


def handoff(item: dict) -> dict:
    """Why a person's-turn question is a person's (Q-3): ``handoff_kind`` and ``handoff_reason`` (the stored message
    in the request's language), plus ``handoff_policy_item`` for a policy hand-off that named its item (rule 3).
    Empty for the AI's turn."""
    if turn(item) != HUMAN:
        return {}
    code = item.get("responder_error_code") or ""
    message = (item.get("responder_error_message") or "")[:1000]
    if code == STOPPED_BY_USER:
        kind = KIND_STOPPED
    elif item.get("responder_state") == "user_decision" or code == USER_DECISION_REQUIRED:
        kind = KIND_POLICY
    elif code in PERSON_CODES:
        kind = KIND_NO_RESPONDER
    else:
        kind = None
    shown = stored_messages.responder_message(code, message, request_locale.current_locale())
    out = {"handoff_kind": kind, "handoff_reason": shown or None}
    if kind == KIND_POLICY:
        out["handoff_policy_item"] = policy_item_of(message)
    return out


def policy_item_of(message: Optional[str]) -> Optional[str]:
    """The policy item an escalation named (``POLICY_PREFIX`` first line), else None."""
    first = (message or "").split("\n", 1)[0]
    if not first.startswith(POLICY_PREFIX):
        return None
    return first[len(POLICY_PREFIX):].strip() or None


def escalation_message(reason: str, policy_item: Optional[str]) -> str:
    """Rule 3: the stored hand-off message — the policy item on its first line, then the responder's reason."""
    item = " ".join((policy_item or "").split())
    if not item or policy_item_of(reason):
        return reason
    return f"{POLICY_PREFIX}{item}\n{reason}"


# ── rule 2: retry ───────────────────────────────────────────────────────────────

def _key(item: dict) -> Optional[tuple[int, int]]:
    """Retry dispatches are counted per item and per claimed responder count: a retry that claims the item moves the
    count on (``responder_attempts``, itself bounded), one refused before any claim does not."""
    try:
        return int(item.get("id")), int(item.get("responder_attempts") or 0)
    except (TypeError, ValueError):
        return None


def retries(item: dict) -> int:
    key = _key(item)
    return _retries.get(key, 0) if key is not None else 0


def note_retry(item: dict) -> None:
    """One retry dispatched; an interval retry (the fast ones spent) starts the next interval."""
    key = _key(item)
    if key is None:
        return
    interval = spent(item)
    with _lock:
        _retries[key] = _retries.get(key, 0) + 1
        if interval:
            _backoff[key[0]] = time.monotonic()


def forget(item: dict) -> None:
    try:
        item_id = int(item.get("id"))
    except (TypeError, ValueError):
        return
    with _lock:
        for key in [k for k in _retries if k[0] == item_id]:
            _retries.pop(key, None)
        _backoff.pop(item_id, None)
        timer = _timers.pop(item_id, None)
    if timer is not None:
        timer.cancel()


def rotate(picks: list, failed_provider: Optional[str]) -> list:
    """The candidates with the provider that failed last moved behind the others (one candidate: itself again)."""
    if not failed_provider:
        return list(picks)
    first = [p for p in picks if p[0] != failed_provider]
    return first + [p for p in picks if p[0] == failed_provider]


# ── 4.3.2 Stop: the AI's questions become a person's ────────────────────────────

def stop_ai_turns(flow_id: str, user_id: Optional[str]) -> list[int]:
    """A person pressed Stop: every question of the Flow that is the AI's turn becomes a person's
    (``user_decision`` / ``STOPPED_BY_USER``), and a responder answering one now is cancelled. Returns the item ids
    handed over. Never raises (the Stop itself goes on)."""
    from flowgate.workspace.question.repository import question_items as db_items  # noqa: PLC0415
    from flowgate.flow.card.settings.runtime import question_reads  # noqa: PLC0415

    message = stored_messages.RESPONDER_MESSAGES[STOPPED_BY_USER]["ko"]     # stored; read in the reader's language
    handed: list[int] = []
    cancel: list[str] = []
    try:
        items = question_reads.open_ai_questions(flow_id)
    except Exception:  # noqa: BLE001
        _log.warning("stop question hand-over read failed flow=%s", flow_id, exc_info=True)
        return handed
    for item in items:
        if not ai_turn(item):
            continue
        try:
            run_id = item.get("responder_run_id")
            if item.get("responder_state") == "dispatched" and run_id:
                changed = db_items.escalate_responder(item["id"], run_id, STOPPED_BY_USER, message)
                if changed:
                    cancel.append(run_id)
            else:
                changed = db_items.set_responder_state(item["id"], db_items.RESPONDER_USER_DECISION,
                                                       STOPPED_BY_USER, message)
            if changed:
                handed.append(int(item["id"]))
                forget(item)
        except Exception:  # noqa: BLE001
            _log.warning("stop question hand-over failed flow=%s item=%s", flow_id, item.get("id"), exc_info=True)
    for run_id in cancel:
        try:
            from flowgate.ai.invoke.engine import chain  # noqa: PLC0415

            chain.cancel_run(run_id)
        except Exception:  # noqa: BLE001 — the item is a person's already; a finished run needs no cancel
            _log.info("stop: responder run not cancelled run=%s", run_id, exc_info=True)
    if handed:
        _log.info("stop handed AI-turn questions to a person flow=%s items=%s", flow_id, handed)
    return handed


# ── rule 4: what blocks the next card and the run's end ─────────────────────────

def blocking_nodes(flow_id: str, run_id: str, rows: list[dict]) -> frozenset:
    """The nodes of the run (``rows``) whose own AI — an AI run of the node's live attempt (``run_store.ai_runs_of_node``) —
    asked a question that is still the AI's turn. Questions of earlier runs or attempts never block. Raises on a failed
    read (the caller decides)."""
    from flowgate.flow.card.settings.runtime import question_reads  # noqa: PLC0415
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415

    askers = {i.get("asker_ai_run_id") for i in question_reads.open_ai_questions(flow_id)
              if ai_turn(i) and i.get("anchor_doc_id")}
    if not askers:
        return frozenset()
    return frozenset(row["node_key"] for row in rows or ()
                     if row.get("node_key") and askers & set(run_store.ai_runs_of_node(run_id, row["node_key"]) or ()))

