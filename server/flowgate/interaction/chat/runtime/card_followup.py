"""the chat that started a card run wakes up when the run stops, with the mode the screen shows then.

* **Arm.** A chat in edit or edit-once mode starts the Flow's card run (``/runs``, a card retry, a Flow restart, the CLI
  route or the API tool alike): :func:`arm` keeps one row per Flow (``chat_card_followups``) naming that chat, its user,
  the mode it started in and the wake-ups this chain has used. A start from a call this module woke keeps the count; any
  other start (the user's own call) begins a new chain at 0.
* **The saved mode is never touched here.** What the screen shows is what the woken call gets: edit edits, read only
  reads and reports. An edit-once the user picks while the cards run is kept for their next message
  (:func:`_shown_mode`).
* **An edit-once lasts until the work of its cards ends.** Its claim turned the saved mode to read only, so the row
  keeps it: while ``armed_mode`` is ``edit_once`` and the row is ``armed`` (the cards work) or ``waking`` (they
  stopped, the chat is being called), that conversation, and no other one of the Flow, works in edit-once
  (:func:`edit_once_goes_on`). The woken call takes it over: a mention copied while it was awaited only reads from
  then on, as it does when the wake-up fails (:func:`_end_waiting_copies`). It is over when
  the woken call ends without running cards again, when no wake-up is left, when the wake-up fails, and when the user
  presses a mode button, stops the cards or cancels the call that ran them: ``armed_mode`` turns to ``edit``, which
  means that the saved mode decides, and never back.
* **Wake.** The run's stop (``run_stop_hooks``, after the settlement commits; not a Stop, not ``gate_publish``) wakes the
  armed chat when the chat's Card follow-up (``card_followup_limit``, default 3, 0 = None) is not spent. The call is an
  ordinary chat AI call of that user on that chat (same AI pick, same mention) with one section in front saying why it
  was called and, by the grant it really got, whether it may go on with the work or only report; it writes its answer as
  an ordinary turn. Nothing else is shown in the chat.
* **Once per stop.** ``armed`` -> ``waking`` is a CAS: one stop wakes once. A run that works again before the call
  starts (``running`` again, e.g. its integration resumed it) gives the wake-up back and stays armed.

A failure here never reaches the run's settlement or the chat's start: it is logged and the chat simply is not woken.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Optional

import sqlalchemy as sa

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.identity.tokens import chat_mode
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_log = logging.getLogger(__name__)

_f = tables.chat_card_followups.c

TABLE = "chat_card_followups"
EDIT, EDIT_ONCE = "edit", "edit_once"
ARMED, WAKING, DONE = "armed", "waking", "done"

# The settlement committed a moment ago; give a run that resumes right away (an integration hold ending, a refill)
# the time to say so before the chat is called.
SETTLE_GRACE_SEC = 3.0
# The chat call that started the run may still be finishing its answer (one AI run per chat): try again for a while.
START_RETRY_SEC = 20.0
START_ATTEMPTS = 30
_RETRY_STATUS = (409, 423, 429, 503)

_COLUMNS = ("group_id, chat_doc_id, user_id, project_id, armed_mode, state, wakes_used, armed_ai_run_id, "
            "last_wake_ai_run_id, armed_at, updated_at")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def available() -> bool:
    """False until migration 217 is applied."""
    try:
        return bool(get_store().table_exists(TABLE))
    except Exception:  # noqa: BLE001
        return False


# ── storage ──────────────────────────────────────────────────────────────────

def get(flow_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(_f.group_id, _f.chat_doc_id, _f.user_id, _f.project_id, _f.armed_mode, _f.state, _f.wakes_used,
                  _f.armed_ai_run_id, _f.last_wake_ai_run_id, _f.armed_at, _f.updated_at)
        .where(_f.group_id == flow_id))


def _upsert(row: dict) -> None:
    get_store()._execute(
        f"INSERT INTO {TABLE} ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (group_id) DO UPDATE SET chat_doc_id = excluded.chat_doc_id, user_id = excluded.user_id, "
        "project_id = excluded.project_id, armed_mode = excluded.armed_mode, state = excluded.state, "
        "wakes_used = excluded.wakes_used, armed_ai_run_id = excluded.armed_ai_run_id, "
        "last_wake_ai_run_id = excluded.last_wake_ai_run_id, armed_at = excluded.armed_at, "
        "updated_at = excluded.updated_at",
        [row["group_id"], row["chat_doc_id"], row["user_id"], row["project_id"], row["armed_mode"], row["state"],
         int(row["wakes_used"]), row.get("armed_ai_run_id"), row.get("last_wake_ai_run_id"), row["armed_at"],
         row["updated_at"]])


def _take(flow_id: str, wakes_used: int) -> bool:
    """``armed`` -> ``waking`` with one more wake-up used (CAS on the count it read)."""
    return get_store()._execute_affected(
        sa.update(tables.chat_card_followups)
        .where(_f.group_id == flow_id, _f.state == ARMED, _f.wakes_used == int(wakes_used))
        .values(state=WAKING, wakes_used=_f.wakes_used + 1, updated_at=_now())) == 1


def _settle(flow_id: str, state: str, *, give_back: bool = False, ai_run_id: Optional[str] = None) -> None:
    """``waking`` -> ``state``; ``give_back`` returns the wake-up it took, ``ai_run_id`` names the woken call."""
    get_store()._execute_affected(
        sa.update(tables.chat_card_followups).where(_f.group_id == flow_id, _f.state == WAKING)
        .values(state=state, wakes_used=_f.wakes_used - (1 if give_back else 0),
                last_wake_ai_run_id=sa.func.coalesce(ai_run_id, _f.last_wake_ai_run_id), updated_at=_now()))


def _note_wake(flow_id: str, ai_run_id: Optional[str]) -> None:
    """The call that is being woken has this AI run id."""
    if ai_run_id and available():
        get_store()._execute_affected(
            sa.update(tables.chat_card_followups).where(_f.group_id == flow_id, _f.state == WAKING)
            .values(last_wake_ai_run_id=ai_run_id, updated_at=_now()))


def _close(flow_id: str) -> bool:
    """``armed`` -> ``done`` (a stop that wakes nobody)."""
    return get_store()._execute_affected(
        sa.update(tables.chat_card_followups).where(_f.group_id == flow_id, _f.state == ARMED)
        .values(state=DONE, updated_at=_now())) == 1


# ── an edit-once that goes on ────────────────────────────────────────────────

def _open_job(*where):
    return sa.and_(_f.armed_mode == EDIT_ONCE, _f.state.in_([ARMED, WAKING]), *where)


def edit_once_goes_on(user_id: str, project_id: str, flow_id: str, chat_doc_id: Optional[str]) -> bool:
    """The cards an edit-once call of this user started from the conversation ``chat_doc_id`` are not done: still
    working, or stopped with the call that goes on with their work not started yet. That call is one of the same
    conversation; another conversation of the Flow has no part in it. A run that went idle without waking the chat
    ended that work."""
    if not chat_doc_id or not available():
        return False
    row = get_store()._fetch_one(sa.select(_f.state).where(
        _open_job(_f.group_id == flow_id, _f.user_id == user_id, _f.project_id == project_id,
                  _f.chat_doc_id == chat_doc_id)))
    if row is None:
        return False
    return row["state"] == WAKING or not _at_rest(flow_id)


def _at_rest(flow_id: str) -> bool:
    """The Flow's run is idle and nothing of it settles it again (``gate_publish``: the work of a confirm goes on)."""
    from flowgate.flow.graph.run.execution.settle import IDLE_GATE_PUBLISH
    from flowgate.flow.graph.store import run_store
    run = run_store.active_run(flow_id)
    return not run or (run.get("status") == run_store.IDLE and run.get("idle_reason") != IDLE_GATE_PUBLISH)


def end_edit_once(flow_id: str, *, user_id: Optional[str] = None, ai_run_id: Optional[str] = None) -> None:
    """The edit-once that goes on in the Flow is over: the saved mode decides from now on. ``user_id``: only the one of
    this user; ``ai_run_id``: only the one this call started or was woken for."""
    if not available():
        return
    where = [_f.group_id == flow_id]
    if user_id is not None:
        where.append(_f.user_id == user_id)
    if ai_run_id is not None:
        where.append(sa.or_(_f.armed_ai_run_id == ai_run_id, _f.last_wake_ai_run_id == ai_run_id))
    _end_jobs(*where)


def _end_jobs(*where) -> None:
    store = get_store()
    rows = store._fetch_all(sa.select(_f.group_id, _f.user_id, _f.project_id).where(_open_job(*where)))
    if not rows:
        return
    store._execute_affected(sa.update(tables.chat_card_followups).where(_open_job(*where))
                            .values(armed_mode=EDIT, updated_at=_now()))
    for row in rows:
        chat_mode.announce(row["user_id"], row["project_id"], row["group_id"])


def _end_waiting_copies(flow_id: str) -> None:
    """The wake-up that carried the edit-once is over without a call: a mention copied in its conversation meanwhile
    only reads from now on. A mode the user pressed since then decides itself (the edit-once is no longer theirs)."""
    row = get(flow_id)
    if row and row["armed_mode"] == EDIT_ONCE:
        db_tokens.narrow_copied_chats(row["user_id"], row["project_id"], flow_id, row["chat_doc_id"],
                                      chat_mode.READ_ONLY)


def recover() -> None:
    """Server start: the thread that was waking a chat is gone, so the edit-once it carried is over."""
    if available():
        for row in get_store()._fetch_all(sa.select(_f.group_id).where(_open_job(_f.state == WAKING))):
            _end_waiting_copies(row["group_id"])
        _end_jobs(_f.state == WAKING)


def tell_user(flow_id: str) -> None:
    """The mode the user of an edit-once that goes on in the Flow sees may have changed."""
    if not available():
        return
    row = get_store()._fetch_one(sa.select(_f.user_id, _f.project_id).where(_open_job(_f.group_id == flow_id)))
    if row:
        chat_mode.announce(row["user_id"], row["project_id"], flow_id)


# ── arm ──────────────────────────────────────────────────────────────────────

def _mode(user_id: str, project_id: str, flow_id: str) -> str:
    from flowgate.interaction.chat.repository import user_chat_source_access
    return user_chat_source_access.resolve_source_access_mode(user_id, project_id, flow_id)


def arm(caller) -> bool:
    """A chat (``authz.Caller`` of an edit / edit-once chat token) asked the Flow's card run to start. True when the
    run now works and its stop will call this chat again; False otherwise (nothing armed). Never raises."""
    try:
        return _arm(caller)
    except Exception:  # noqa: BLE001 -- the start already happened; the chat just will not wake
        _log.warning("card follow-up arm failed", exc_info=True)
        return False


def after_start(caller, result):
    """:func:`arm`, and tell the chat in the start's answer whether it is called again (``followup.wakes``)."""
    wakes = arm(caller)
    if isinstance(result, dict):
        result["followup"] = {"wakes": wakes}
    return result


def _running(flow_id: str) -> bool:
    """The Flow's run works now. A start that ran nothing (no card to run, every card waits, a restart still
    pending) leaves it idle / paused: no stop will come, so nothing may wait for one."""
    from flowgate.flow.graph.store import run_store
    run = run_store.active_run(flow_id)
    return bool(run) and run.get("status") == run_store.RUNNING


def _drop_stale(flow_id: str, chat_doc_id: str) -> None:
    """No run works: this chat's ``armed`` row can never be woken. Close it. Another chat's row is left to its own
    stop hook."""
    row = get(flow_id)
    if row and row.get("state") == ARMED and row.get("chat_doc_id") == chat_doc_id:
        _close(flow_id)


def _arm(caller) -> bool:
    if not available():
        return False
    scope, token = caller.scope, caller.token or {}
    chat_doc_id, flow_id = caller.chat_doc_id, (caller.group or {}).get("group_id")
    user_id, project_id = scope.user_id, scope.project_id
    if not (chat_doc_id and flow_id and user_id and project_id):
        return False
    if not _running(flow_id):
        # No stop will come for a start that ran nothing: it arms nothing.
        _drop_stale(flow_id, chat_doc_id)
        return False
    if _mode(user_id, project_id, flow_id) != EDIT and token.get("source_access") != "read_write":
        return False
    ai_run_id = scope.ai_run_id or token.get("ai_run_id")
    row = get(flow_id)
    woken = bool(row and ai_run_id and row.get("last_wake_ai_run_id") == ai_run_id
                 and row.get("chat_doc_id") == chat_doc_id)
    used = int(row["wakes_used"]) if woken else 0
    from flowgate.interaction.chat.runtime import settings as chat_settings
    limit = chat_settings.card_followup_limit_safe(user_id)
    wakes = limit > 0 and used < limit

    def takes_edit_once() -> bool:
        """The call still works in edit-once (a copied mention: did until these cards took the Flow) and the user has
        picked no mode since its claim turned theirs to read."""
        now_token = db_tokens.get_by_id(token.get("token_id")) or {}
        return (now_token.get("chat_mode") in (chat_mode.EDIT_ONCE, chat_mode.EDIT_ONCE_HELD)
                and _mode(user_id, project_id, flow_id) == chat_mode.READ_ONLY)

    armed_mode = EDIT_ONCE if wakes and takes_edit_once() else EDIT
    now = _now()
    _upsert({"group_id": flow_id, "chat_doc_id": chat_doc_id, "user_id": user_id, "project_id": project_id,
             "armed_mode": armed_mode, "state": ARMED, "wakes_used": used, "armed_ai_run_id": ai_run_id,
             "last_wake_ai_run_id": row.get("last_wake_ai_run_id") if woken else None,
             "armed_at": now, "updated_at": now})
    if not _running(flow_id):
        # The run stopped between the check and the row: its stop hook may have found nothing armed. Never leave
        # the row waiting for a stop that already went by.
        _close(flow_id)
        return False
    if armed_mode == EDIT_ONCE and not takes_edit_once():
        end_edit_once(flow_id)                       # a mode pressed while the row was written did not see it
    return wakes


# ── wake ─────────────────────────────────────────────────────────────────────

def on_run_stopped(flow_id: str, run_id: str, reason: str) -> None:
    """``run_stop_hooks`` handler: decide now, call the chat on a thread (never inside the settlement)."""
    if not available():
        return
    row = get(flow_id)
    if row is None or row.get("state") != ARMED:
        return
    from flowgate.interaction.chat.runtime import settings as chat_settings
    limit = chat_settings.card_followup_limit_safe(row["user_id"])
    used = int(row.get("wakes_used") or 0)
    if limit <= 0 or used >= limit:
        _close(flow_id)
        _tell_edit_once(row)
        return
    if not _take(flow_id, used):
        return                                            # another stop took it
    _tell_edit_once(row)
    thread = threading.Thread(target=_wake, args=(dict(row), run_id, reason, used + 1, limit),
                              name=f"card-followup-{flow_id}", daemon=True)
    thread.start()


def _tell_edit_once(row: dict) -> None:
    """The row of an edit-once moved on: its user's screens read the mode again."""
    if row.get("armed_mode") == EDIT_ONCE:
        chat_mode.announce(row["user_id"], row["project_id"], row["group_id"])


def _run_idle(run_id: str) -> bool:
    from flowgate.flow.graph.store import run_store
    run = run_store.run_by_id(run_id)
    return bool(run) and run.get("status") == run_store.IDLE


def _status_of(exc: Exception):
    """The HTTP status a refused start carries (``status_code``, else ``status``), or None."""
    try:
        if exc.status_code:
            return exc.status_code
    except AttributeError:
        pass
    try:
        return exc.status
    except AttributeError:
        return None


def _wake(row: dict, run_id: str, reason: str, number: int, limit: int) -> None:
    flow_id = row["group_id"]
    try:
        time.sleep(SETTLE_GRACE_SEC)
        for attempt in range(START_ATTEMPTS):
            if not _run_idle(run_id):
                _settle(flow_id, ARMED, give_back=True)   # it works again: its next stop wakes the chat
                return
            try:
                ai_run_id = start_chat(row, run_id, reason, number, limit)
            except Exception as exc:  # noqa: BLE001
                if _status_of(exc) in _RETRY_STATUS and attempt + 1 < START_ATTEMPTS:
                    time.sleep(START_RETRY_SEC)
                    continue
                raise
            # From here the woken call's own grant is the edit-once; it goes on after it only if it runs cards again.
            _settle(flow_id, DONE, ai_run_id=ai_run_id)
            _tell_edit_once(row)
            return
        raise RuntimeError("chat start kept being refused")
    except Exception:  # noqa: BLE001
        _log.warning("card follow-up wake failed flow=%s run=%s", flow_id, run_id, exc_info=True)
        try:
            _settle(flow_id, DONE, give_back=True)
            _end_waiting_copies(flow_id)
            _tell_edit_once(row)
        except Exception:  # noqa: BLE001
            _log.warning("card follow-up wake cleanup failed flow=%s", flow_id, exc_info=True)


def _module_of(flow_id: str) -> Optional[str]:
    parts = flow_id.split(".")
    return parts[1] if len(parts) > 2 and parts[1] != "none" else None


REASON_LABELS = {
    "ko": {"completed": "완료", "no_targets": "실행할 카드 없음", "waiting_confirm": "확정 대기",
           "needs_intervention": "개입 필요", "merge_conflict": "병합 충돌", "error": "오류",
           "blocked_recovery": "복구 대기", "blocked_rejected": "반려로 막힘", "hold": "보류", "step_done": "한 단계 끝",
           "waiting_approval": "개입 필요"},
    "en": {"completed": "completed", "no_targets": "no card to run", "waiting_confirm": "waiting for confirm",
           "needs_intervention": "needs intervention", "merge_conflict": "merge conflict", "error": "error",
           "blocked_recovery": "waiting for recovery", "blocked_rejected": "blocked by a rejection", "hold": "on hold",
           "step_done": "step done", "waiting_approval": "needs intervention"},
}


def wake_section(flow_id: str, run_id: str, reason: str, number: int, limit: int, locale: str = "ko", *,
                 may_edit: bool = False) -> str:
    """What the woken call reads first: why it was called, and what to do. Only a call whose own grant may edit
    (``may_edit``) is told to go on with the work; any other one reports the result and leaves the rest to the user."""
    loc = "ko" if locale == "ko" else "en"
    label = REASON_LABELS[loc].get(reason, reason)
    if loc == "ko":
        head = [
            "## 카드 실행이 멈춰서 다시 부른 호출",
            "---",
            "이번 호출은 새 사용자 메시지가 아닙니다. 이 채팅에서 시작한 카드 실행이 멈춰서 FlowGate가 다시 불렀습니다.",
            f"- Flow {flow_id} · 실행 {run_id} · 멈춘 이유: {label} ({reason}) · 후속 처리 {number}/{limit}회째",
        ]
        if not may_edit:
            return "\n".join(head + [
                "- 할 일: 카드 상태와 레포트를 읽고, 사용자가 이 채팅에서 요청한 목표를 기준으로 판정해 결과만 보고합니다."
                " 이번 호출에는 편집 권한이 없습니다. 소스·문서를 고치거나 카드를 놓거나 다시 실행하지 않습니다.",
                "- 고칠 것이 남았으면 무엇이 왜 남았고 어떻게 고치면 되는지 적습니다. 고칠지는 사용자가 정합니다.",
                "- 답 턴은 평소 답처럼 결과만 짧게 씁니다. \"깨어났습니다\" 같은 알림은 쓰지 않습니다.",
                "- 이 멘션 '지금 할 일'의 '마지막 사용자 메시지'는 이번에는 이 절을 뜻합니다. 이미 답한 요청에 다시 답하지"
                " 말고, 위 판정과 보고를 합니다.",
            ])
        return "\n".join(head + [
            "- 할 일: 카드 상태와 레포트를 읽고, 사용자가 이 채팅에서 요청한 목표를 기준으로 판정합니다. 끝났으면 끝난 것을"
            " 확인하고, 아니면 지시서 수정, 카드 다시 실행, 채팅에서 직접 수정, 테스트 서버 확인 중 필요한 일을 바로 합니다."
            " 카드를 다시 실행하면 멈출 때 또 불립니다(시작 응답의 followup.wakes가 true일 때).",
            "- 카드를 다시 실행했으면 기다리거나 상태를 반복 조회하지 말고 바로 답을 마칩니다. 이 호출이 도는 동안에는"
            " 카드 AI가 시작하지 못합니다.",
            "- 사용자와 이미 정한 일입니다. 질의 방침에서 물으라고 한 것이 아니면 묻지 않습니다. 확정 칸은 누르지 않습니다.",
            "- 답 턴은 평소 답처럼 한 일과 결과만 짧게 씁니다. \"깨어났습니다\" 같은 알림은 쓰지 않습니다.",
            "- 이 멘션 '지금 할 일'의 '마지막 사용자 메시지'는 이번에는 이 절을 뜻합니다. 이미 답한 요청에 다시 답하고"
            " 끝내지 말고, 위 판정과 후속 조치를 합니다.",
        ])
    head = [
        "## Called again because a card run stopped",
        "---",
        "This call is not a new user message. A card run this chat started has stopped, so FlowGate called the chat again.",
        f"- Flow {flow_id} · run {run_id} · stopped: {label} ({reason}) · follow-up {number}/{limit}",
    ]
    if not may_edit:
        return "\n".join(head + [
            "- Read the card state and reports, judge them against what the user asked for in this chat, and report the"
            " result only. This call may not edit: do not change source or documents, place cards or run them again.",
            "- If something is left to fix, say what, why and how it could be fixed. The user decides whether to fix it.",
            "- Write your turn like an ordinary answer: the result, briefly. No \"I woke up\" notice.",
            "- 'The last user message' in this mention's 'What to do now' means this section this time. Do not answer"
            " the request you already answered: judge and report as above.",
        ])
    return "\n".join(head + [
        "- Read the card state and reports and judge them against what the user asked for in this chat. If the work is"
        " done, confirm it; otherwise do what is needed now (fix the instruction, run the card again, fix it from the"
        " chat, check on the test server). Running a card again calls you again when it stops (when the start answer's"
        " followup.wakes is true).",
        "- After running a card again, end your answer at once: do not wait or poll. While this call runs, the cards"
        " cannot start their AI.",
        "- The work was already agreed with the user. Ask only what the decision policy says to ask. Never press a confirm.",
        "- Write your turn like an ordinary answer: what you did and the result, briefly. No \"I woke up\" notice.",
        "- 'The last user message' in this mention's 'What to do now' means this section this time. Do not answer the"
        " request you already answered and stop: judge and follow up as above.",
    ])


def with_wake_section(mention: str, section: str) -> str:
    """The mention a woken call gets: ``section`` kept wherever the provider handoff renders the prompt.

    A template mention carries only its record, and the provider handoff (``terminal_prompt.finalize``) renders
    it again from the record's values: text joined in front of it is dropped there. So the section goes into the
    template's ``materials`` value; a legacy mention (no template record) gets it in front, as before."""
    from flowgate.ai.prompt import terminal_prompt
    from flowgate.ai.prompt.mention import service as mention_service

    _, task = terminal_prompt.split(mention)
    if task and "mention" in task:
        return mention_service.add_card_materials(task, section)
    return section + "\n\n" + mention


def _shown_mode(user_id: str, project_id: str, flow_id: str) -> Optional[str]:
    """The mode a woken call is capped to: read only while edit-once is picked (that one answer is for the user's next
    message, so this call neither edits nor spends it), else None -- the stored mode the screen shows decides."""
    return "read_only" if _mode(user_id, project_id, flow_id) == EDIT_ONCE else None


def start_chat(row: dict, run_id: str, reason: str, number: int, limit: int, locale: str = "ko") -> Optional[str]:
    """Start the ordinary chat AI call of the armed chat's user on that chat; returns its AI run id."""
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.ai.prompt import invoke_mention as invoke_mention_service
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.flow.graph.engine.nodes.ai_node_starter import api_base_url
    from flowgate.interaction.chat.runtime import settings as chat_settings
    from flowgate.workspace.conversation.media.image_delivery import ConversationMention

    flow_id, project_id, user_id, doc_id = row["group_id"], row["project_id"], row["user_id"], row["chat_doc_id"]
    module = _module_of(flow_id)
    # The Flow's AI while it can still be selected; otherwise the AI the screen shows as my default, named
    # explicitly: admission without a choice takes the system AI chain, which leaves my own default AI out.
    provider_id = chat_settings.flow_provider_for_run(user_id, project_id, flow_id)
    origin = "stored" if provider_id else None
    if provider_id is None:
        provider_id = chat_settings.default_provider_for_run(user_id, project_id)
        origin = "default_fallback" if provider_id else None
    base = api_base_url(user_id)
    shown_mode = _shown_mode(user_id, project_id, flow_id)

    def mention_builder(raw_token: str, _scratch_dir: str):
        rec = token_service.inspect_for_replay(raw_token)
        # Known before the AI starts: cards it runs right away go on with the count and the edit-once of this chain.
        _note_wake(flow_id, rec.get("ai_run_id"))
        section = wake_section(flow_id, run_id, reason, number, limit, locale,
                               may_edit=rec.get("source_access") == "read_write")
        mention = invoke_mention_service.build_conversation_mention(
            doc_id=doc_id, project=project_id, module=module, group_name=flow_id, raw_token=raw_token,
            token_id=rec["token_id"], api_base_url=base,
            provider=ai_invoke_service.resolve_pinned_provider_name(project_id, provider_id),
            provider_id=provider_id, user_id=user_id, source_access=rec.get("source_access"),
            command_access=rec.get("command_access"), command_execution=True, locale=locale,
            one_shot_claimed=True if rec.get("chat_mode") == chat_mode.EDIT_ONCE else None,
            client_source_access_mode=shown_mode,
        )
        if not mention:
            return mention
        context = mention.image_context if isinstance(mention, ConversationMention) else None
        text = with_wake_section(str(mention), section)
        return ConversationMention(text, context) if context is not None else text

    result = ai_invoke_service.start_run(
        project_id=project_id, module=module, group_id=flow_id, doc_ref=doc_id, action_scope="chat", mode="single",
        continuation_target_seq=None, continuation_review_mode=False, continuation_instruction_mode=None,
        continuation_locale=None, issued_to=user_id, api_base_url=base, mention_builder=mention_builder,
        provider_id=provider_id, provider_pinned=True if provider_id else None,
        client_provider_origin=origin, client_source_access_mode=shown_mode,
        # an edit chat's wake-up is refused and retried (_wake) while a card holds the Flow, never taken as a read chat.
        chat_followup=True,
    )
    run = str((result or {}).get("run_id") or "")
    return run or None


def register() -> None:
    from flowgate.flow.graph.ports import run_stop_hooks
    run_stop_hooks.register(on_run_stopped)


def unregister() -> None:
    from flowgate.flow.graph.ports import run_stop_hooks
    run_stop_hooks.register(None)
