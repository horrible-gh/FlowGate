"""Continue a manual conflict resolution with the same AI while files remain.

Return control to the user after two consecutive runs without progress or on cancellation.
Card merges share the decision rule. Each session stores progress in ``resolver_continue`` for recovery.

Admission holds the registry lock when ``bind_run`` takes ``LOCK``. Release ``LOCK`` before looking up
or starting a run to avoid reversing the lock order.
"""
from __future__ import annotations

import logging
import threading
import time
from contextvars import ContextVar
from typing import Optional
from urllib.parse import urlsplit

from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.shared import ai_run_ports
from flowgate.shared import locale as request_locale
from flowgate.shared import stored_messages

log = logging.getLogger(__name__)

CONTINUE = "continue"
HAND_OVER = "hand_over"
STALL_LIMIT = 2
# A next run refused at admission is no run (stalls stay); this many refusals in a row hand the session back.
REFUSAL_LIMIT = 3
STATE_KEY = "resolver_continue"
ATTEMPT_KEY = "resolver_attempt"   # conflict.RESOLVER_ATTEMPT_KEY
POLL_SEC = 2
# An admission refused only because something else holds the group now: wait, it is not an attempt.
WAIT_CODES = frozenset(("run_in_progress", "run_already_active", "group_lease_active",
                        "graph_execution_active", "git_busy", "start_pending"))

_start: ContextVar[Optional[dict]] = ContextVar("resolver_continue_start", default=None)
LOCK = threading.RLock()
_loop_lock = threading.Lock()
_loop: Optional[threading.Thread] = None
_kicked = False


def decide(start_remaining: int, end_remaining: int, stalls: int, end_reason: Optional[str],
           limit: int = STALL_LIMIT) -> tuple[str, int]:
    """``(CONTINUE | HAND_OVER, stalls after this run)``. Card merge hands over at the first stall (``limit=1``)."""
    if end_reason == "cancelled":
        return HAND_OVER, stalls
    if end_remaining < start_remaining:
        return CONTINUE, 0
    stalls += 1
    return (HAND_OVER if stalls >= limit else CONTINUE), stalls


def ai_failure_values(record) -> Optional[dict]:
    """The code and values of a resolver run that failed (``stored_messages.failure_text``), None for one that did not."""
    if not record:
        return {"code": stored_messages.AI_NOT_REGISTERED}
    failed = (record.get("outcome") in ("error", "failed")
              or record.get("end_reason") in ("worker_error", "timeout", "provider_failed")
              or record.get("stop_code") == "provider_failed"
              or record.get("exit_code") not in (None, 0))
    if not failed:
        return None
    detail = record.get("error_message") or record.get("message") or record.get("end_reason") or record.get("stop_code")
    return {"code": stored_messages.AI_FAILED, "exit_code": record.get("exit_code"),
            "detail": str(detail) if detail else None}


def ai_failure(record):
    """``ai_failure_values`` as the text that is stored (ko)."""
    values = ai_failure_values(record)
    return None if values is None else stored_messages.failure_text(values, "ko")


def end_reason(run: dict) -> str:
    event = run.get("cancel_event")
    if ("cancelled" in (run.get("end_reason"), run.get("stop_code"))
            or (event is not None and getattr(event, "is_set", lambda: False)())):
        return "cancelled"
    return str(run.get("stop_code") or run.get("end_reason") or "")


def _eligible(session: Optional[dict]) -> bool:
    return bool(session) and bool(session.get("group_id")) and not db_git.is_branch_merge_session(session)


def human_started(start_run, *, provider_id: Optional[str], user_id: Optional[str],
                  locale: Optional[str], messages: Optional[list]):
    """``start_run`` of a person's resolve press: the run it admits is continued (``bind_run``). The API
    address of the press is kept, so the next runs reach the server the same way."""
    def call(**kwargs):
        token = _start.set({"provider_id": provider_id, "user_id": user_id, "locale": locale or "ko",
                            "messages": list(messages or []), "stalls": 0,
                            "api_base_url": kwargs.get("api_base_url")})
        try:
            return start_run(**kwargs)
        finally:
            _start.reset(token)
    return call


def _run_ids(state) -> list:
    """The runs of the resolve ``state`` is the progress of, the current one last."""
    if not isinstance(state, dict):
        return []
    return list(state.get("run_ids") or [state.get("run_id")])


def _carries_on(current, continues) -> bool:
    return (isinstance(current, dict) and current.get("run_id") == continues
            and current.get("phase") == "pending" and not current.get("cancelled"))


def bind_run(run: dict) -> None:
    """Admission, before the worker runs. A person's start becomes the session's progress (its AI, stalls 0,
    an earlier failure dropped); a next run the server started carries it on, and is cancelled if the person
    stopped meanwhile; any other resolver run on the session ends the progress."""
    merge_id = run.get("merge_id")
    if merge_id is None:
        return
    start = _start.get()
    continues = (start or {}).get("continues")
    stale = False
    try:
        with LOCK:
            session = db_git.get_session(int(merge_id))
            if not session or session.get("status") != "open":
                stale = continues is not None
                return
            context = db_git.session_context(session)
            if start is None or not _eligible(session):
                if context.pop(STATE_KEY, None) is not None:
                    db_git.set_session_context(int(merge_id), context)
                return
            if continues is not None and not _carries_on(context.get(STATE_KEY), continues):
                stale = True
                return
            attempt = context.get(ATTEMPT_KEY)
            if (isinstance(attempt, dict) and attempt.get("state") == "failed"
                    and attempt.get("run_id") != run.get("run_id")):
                context.pop(ATTEMPT_KEY, None)
            chain = run.get("chain_provider_ids") or [None]
            # Every run of this resolve, so a stop sent to the run the screen still shows (an earlier one) is
            # this resolve's stop too. A person's press starts a new resolve.
            earlier = _run_ids(context.get(STATE_KEY)) if continues is not None else []
            context[STATE_KEY] = {
                **{k: v for k, v in start.items() if k != "continues"},
                "run_id": run.get("run_id"), "run_ids": [*earlier, run.get("run_id")], "phase": "running",
                "provider_id": start.get("provider_id") or run.get("provider_id") or chain[0],
                "start_remaining": len(db_git.remaining_conflicts(int(merge_id))),
            }
            db_git.set_session_context(int(merge_id), context)
    except Exception:  # noqa: BLE001 - the person's start goes on; it is just not continued
        log.warning("resolver continuation not recorded merge=%s run=%s", merge_id, run.get("run_id"), exc_info=True)
        return
    finally:
        if stale:
            # Stopped (or closed) between the look and the admission: this run must not work.
            event = run.get("cancel_event")
            if event is not None:
                event.set()
            log.info("resolver continuation dropped at admission merge=%s run=%s", merge_id, run.get("run_id"))
    if not stale:
        ensure_loop()


def superseded(context: dict, run: dict) -> bool:
    """The session goes on from a newer run than ``run`` (a late end of an earlier one)."""
    state = context.get(STATE_KEY)
    return isinstance(state, dict) and bool(state.get("run_id")) and state.get("run_id") != run.get("run_id")


def after_run(context: dict, run: dict, remaining: int) -> bool:
    """``note_resolver_finished``: True = the server goes on (no failure recorded). Changes ``context`` in place;
    the caller writes it. A hand-over drops the progress; a stop always hands over, also after the judgment."""
    state = context.get(STATE_KEY)
    if not isinstance(state, dict) or not run.get("run_id") or state.get("run_id") != run.get("run_id"):
        return False
    reason = "cancelled" if state.get("cancelled") else end_reason(run)
    if reason == "cancelled":
        context.pop(STATE_KEY, None)
        return False
    if state.get("phase") == "pending":
        return True
    action, stalls = decide(int(state.get("start_remaining") or 0), remaining, int(state.get("stalls") or 0), reason)
    if action == HAND_OVER:
        context.pop(STATE_KEY, None)
        return False
    state.update(phase="pending", stalls=stalls, last_end=reason or None,
                 provider_id=run.get("provider_id") or state.get("provider_id"))
    return True


def stop(run_id: Optional[str], merge_id=None) -> Optional[str]:
    """A person stopped ``run_id`` (``cancel_run``), the current run of a resolve or an earlier one of it (the
    screen may still show that one when the server has gone on to the next). Kept on the session, so a restart
    keeps it too: a running run hands back when it ends; while the next run is awaited the session is handed
    back now. Returns the run the caller still has to stop: the run going on now (a later one than ``run_id``
    when an earlier one was stopped), ``run_id`` itself once handed back; None when the server was not going
    on from that run."""
    from flowgate.delivery.gate.merge import conflict
    if not run_id:
        return None
    for mid in ([int(merge_id)] if merge_id is not None else _tracked()):
        with LOCK:
            session = db_git.get_session(mid)
            context = db_git.session_context(session)
            state = context.get(STATE_KEY)
            if (not session or session.get("status") != "open" or not isinstance(state, dict)
                    or run_id not in _run_ids(state)):
                continue
            current = state.get("run_id")
            state["cancelled"] = True
            db_git.set_session_context(mid, context)
            if state.get("phase") == "pending":
                # The session's current run: an earlier run's id would be read as its late end (``superseded``).
                conflict.note_resolver_finished(mid, {"run_id": current, "end_reason": "cancelled",
                                                      "stop_code": "cancelled", "provider_id": state.get("provider_id")})
                return run_id
        return current
    return None


def continuing(session: Optional[dict]) -> Optional[dict]:
    """The session's progress while the server goes on with it (its last run is `run_id`); else None."""
    state = db_git.session_context(session).get(STATE_KEY) if session else None
    return state if isinstance(state, dict) else None


def going_on(group_id: str) -> Optional[dict]:
    """The progress of the group's open session while the server goes on with it, also between two runs; else
    None (also once a person stopped it)."""
    state = continuing(db_git.get_open_session_by_group(group_id))
    return state if state and state.get("run_id") and not state.get("cancelled") else None


def clear(merge_id: int) -> None:
    with LOCK:
        session = db_git.get_session(int(merge_id))
        context = db_git.session_context(session)
        if session and context.pop(STATE_KEY, None) is not None:
            db_git.set_session_context(int(merge_id), context)


def _on_closed(merge_id, _status) -> None:
    clear(int(merge_id))


def _live(group_id: str, run_id: Optional[str]) -> bool:
    run = ai_run_ports.run_record(str(run_id or ""))
    if run is not None:
        return run.get("status") != "finished"
    lease = ai_run_ports.active_lease(group_id)
    return bool(lease and lease.get("run_id") == run_id)


def _wait_refusal(exc: Exception) -> bool:
    detail = getattr(exc, "detail", None)
    code = detail.get("code") if isinstance(detail, dict) else getattr(exc, "code", None)
    return getattr(exc, "status_code", getattr(exc, "status", None)) == 409 and code in WAIT_CODES


def _start_run(**kwargs):
    return ai_run_ports.start_run(**kwargs)


def _launch(session: dict, state: dict) -> None:
    """The next run: same AI (pinned), user, language, first message and API address; the mention is built at
    admission from what is left then. The session's auto authority stays as the person's press recorded it."""
    from starlette.requests import Request
    from flowgate.delivery.gate.git_routes import _resolve_conflict_mention_builder
    group_id, merge_id = session["group_id"], int(session["merge_id"])
    group = ai_run_ports.group(group_id) or {}
    project_id = group.get("project_id") or db_git.session_project_id(session)
    user, locale = state.get("user_id"), request_locale.normalize(state.get("locale"))
    base = state.get("api_base_url") or ai_run_ports.api_base_url(user)
    parsed = urlsplit(base)
    request = Request({"type": "http", "method": "POST", "scheme": parsed.scheme,
                       "server": (parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)),
                       "path": parsed.path, "root_path": "", "query_string": b"", "headers": []})
    token = _start.set({**{k: state.get(k) for k in ("provider_id", "user_id", "locale", "messages", "stalls")},
                        "api_base_url": base, "continues": state.get("run_id")})
    try:
        _start_run(project_id=project_id, module=group.get("module"), group_id=group_id, doc_ref="",
                   action_scope="resolve_conflict", mode="single", continuation_target_seq=None,
                   continuation_review_mode=False, continuation_instruction_mode=None, continuation_locale=locale,
                   issued_to=user, api_base_url=base, provider_id=state.get("provider_id"), provider_pinned=True,
                   merge_id=merge_id, mention_builder=_resolve_conflict_mention_builder(
                       group_id=group_id, project_id=project_id, merge_id=merge_id, request=request,
                       locale=locale, messages=list(state.get("messages") or [])))
    finally:
        _start.reset(token)


def _launch_refused(merge_id: int, state: dict, exc: Exception) -> None:
    """A next run refused at admission did not run: the stall count stays. ``REFUSAL_LIMIT`` refusals in a row
    hand the session back with the refusal as the reason."""
    from flowgate.delivery.gate.merge import conflict
    log.warning("resolver continuation start refused merge=%s code=%s", merge_id,
                getattr(exc, "code", None) or getattr(exc, "status_code", None), exc_info=True)
    with LOCK:
        session = db_git.get_session(merge_id)
        context = db_git.session_context(session)
        current = context.get(STATE_KEY)
        if not session or session.get("status") != "open" or not _carries_on(current, state.get("run_id")):
            return
        refusals = int(current.get("refusals") or 0) + 1
        if refusals < REFUSAL_LIMIT:
            current["refusals"] = refusals
            db_git.set_session_context(merge_id, context)
            return
        context.pop(STATE_KEY, None)
        db_git.set_session_context(merge_id, context)
    detail = getattr(exc, "detail", None)
    conflict.note_resolver_finished(merge_id, {
        "run_id": state.get("run_id"), "end_reason": "provider_failed", "provider_id": state.get("provider_id"),
        "error_message": str(detail.get("message") or detail) if isinstance(detail, dict) else str(exc)})


def _look(merge_id: int) -> Optional[tuple[dict, dict]]:
    """``(session, a copy of its progress)``, or None (the progress is dropped when nothing is left to do)."""
    with LOCK:
        session = db_git.get_session(merge_id)
        if not session or session.get("status") != "open":
            return None
        context = db_git.session_context(session)
        state = context.get(STATE_KEY)
        if not isinstance(state, dict):
            return None
        if not _eligible(session) or not db_git.remaining_conflicts(merge_id):
            context.pop(STATE_KEY, None)
            db_git.set_session_context(merge_id, context)
            return None
        return session, dict(state)


def pump(merge_id: int) -> bool:
    """One look at one session. Returns whether its progress is still kept."""
    from flowgate.delivery.gate.merge import conflict
    merge_id = int(merge_id)
    looked = _look(merge_id)
    if looked is None:
        return False
    session, state = looked
    run_id = state.get("run_id")
    if state.get("phase") == "running":
        if _live(session["group_id"], run_id):
            return True
        # Its end was never noted (a restart): judge it now from what was kept.
        ended = dict(ai_run_ports.stored_run(str(run_id or "")) or {})
        ended["run_id"] = run_id
        if state.get("cancelled"):
            ended["stop_code"] = "cancelled"
        conflict.note_resolver_finished(merge_id, ended)
        return True
    if state.get("cancelled"):   # a stop whose hand-back was not written yet (a restart)
        conflict.note_resolver_finished(merge_id, {"run_id": run_id, "end_reason": "cancelled",
                                                   "stop_code": "cancelled", "provider_id": state.get("provider_id")})
        return True
    if ai_run_ports.active_lease(session["group_id"]):
        return True
    looked = _look(merge_id)
    if looked is None or not _carries_on(looked[1], run_id):
        return looked is not None
    try:
        _launch(session, state)
    except Exception as exc:  # noqa: BLE001
        if not _wait_refusal(exc):
            _launch_refused(merge_id, state, exc)
    return True


def _tracked() -> list[int]:
    return [int(s["merge_id"]) for s in db_git.list_open_sessions()
            if isinstance(db_git.session_context(s).get(STATE_KEY), dict)]


def _run() -> None:
    global _loop, _kicked
    while True:
        with _loop_lock:
            _kicked = False
        time.sleep(POLL_SEC)
        try:
            ids = _tracked()
        except Exception:  # noqa: BLE001
            log.exception("resolver continuation scan failed")
            continue
        for merge_id in ids:
            try:
                pump(merge_id)
            except Exception:  # noqa: BLE001
                log.exception("resolver continuation failed merge=%s", merge_id)
        if not ids:
            with _loop_lock:
                if not _kicked:
                    _loop = None
                    return


def ensure_loop() -> None:
    global _loop, _kicked
    with _loop_lock:
        _kicked = True
        if _loop is None or not _loop.is_alive():
            _loop = threading.Thread(target=_run, name="resolver-continue", daemon=True)
            _loop.start()


def recover() -> None:
    """Server start: sessions whose progress was kept go on."""
    try:
        if _tracked():
            ensure_loop()
    except Exception:  # noqa: BLE001
        log.warning("resolver continuation recovery failed", exc_info=True)


db_git.on_session_closed(_on_closed)
