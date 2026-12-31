from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Optional

RUN_RECORD = "run_record"
STORED_RUN = "stored_run"
ACTIVE_LEASE = "active_lease"
START_RUN = "start_run"
API_BASE_URL = "api_base_url"
GROUP = "group"
COMMAND_ACCESS = "command_access"
NOTE_TEST_RECORD = "note_test_record"
NOTE_REVIEW_SUBMISSION = "note_review_submission"
SCENARIO_ONLY = "scenario_only"
CASE_REVIEW_END = "case_review_end"
ON_TEST_CARD = "on_test_card"
API_ONLY_REFUSAL = "api_only_refusal"
NEW_SCENARIO_REFUSAL = "new_scenario_refusal"
SOURCE_CHANGES = "source_changes"
BASE_PULLED = "base_pulled"
# the mode the chat screens show (interaction/chat/runtime/shown_mode): a card run took or left the Flow, so it may be
# another one; and the mode of the user's call that answers in a conversation now
CHAT_CARDS_CHANGED = "chat_cards_changed"
CHAT_ANSWERING_MODE = "chat_answering_mode"
# the edge level of a chat call (interaction/chat/edge)
CHAT_EDGE_LEVEL = "chat_edge_level"
CHAT_EDGE_ISSUED = "chat_edge_issued"
CHAT_EDGE_PROMPT = "chat_edge_prompt"
CHAT_EDGE_ANSWERED = "chat_edge_answered"
CHAT_EDGE_TURNS = "chat_edge_turns"
CHAT_EDGE_AI_BODY = "chat_edge_ai_body"
CHAT_EDGE_SOURCE_REFUSAL = "chat_edge_source_refusal"
CHAT_EDGE_SOURCE_CHANGED = "chat_edge_source_changed"
CHAT_EDGE_EDIT_ONCE_COMMITTED = "chat_edge_edit_once_committed"
CHAT_EDGE_HANDED_OVER = "chat_edge_handed_over"
# the allowance ([allow this time]) a chat call is started with
CHAT_EDGE_ALLOWANCE_CHECK = "chat_edge_allowance_check"
CHAT_EDGE_ALLOWANCE_CARRIES = "chat_edge_allowance_carries"
CHAT_EDGE_ALLOWANCE_HOLD = "chat_edge_allowance_hold"
CHAT_EDGE_ALLOWANCE_START_FAILED = "chat_edge_allowance_start_failed"
# what the System screen shows about the commands of an execute-mode chat (interaction/chat/session)
CHAT_EXECUTE_MODE_VIEW = "chat_execute_mode_view"
# how the AI writes the commit messages of a project (workspace/project/settings/commit_message)
PROJECT_COMMIT_STYLE = "project_commit_style"
# the waiting questions the cards of a Flow show by their [Q] mark (flow/graph/canvas/question_marks)
CARD_QUESTIONS = "card_questions"
# a write beside the Flow guard, for the files a Flow's messages carry (workspace/conversation/media/folders)
FLOW_WRITE = "flow_write"
PORT_NAMES = (RUN_RECORD, STORED_RUN, ACTIVE_LEASE, START_RUN, API_BASE_URL, GROUP, CARD_QUESTIONS, COMMAND_ACCESS,
              NOTE_TEST_RECORD, NOTE_REVIEW_SUBMISSION, SCENARIO_ONLY, CASE_REVIEW_END,
              ON_TEST_CARD, API_ONLY_REFUSAL, NEW_SCENARIO_REFUSAL, SOURCE_CHANGES, BASE_PULLED,
              CHAT_CARDS_CHANGED, CHAT_ANSWERING_MODE,
              CHAT_EDGE_LEVEL, CHAT_EDGE_ISSUED, CHAT_EDGE_PROMPT, CHAT_EDGE_ANSWERED, CHAT_EDGE_TURNS,
              CHAT_EDGE_AI_BODY, CHAT_EDGE_SOURCE_REFUSAL, CHAT_EDGE_SOURCE_CHANGED, CHAT_EDGE_EDIT_ONCE_COMMITTED,
              CHAT_EDGE_HANDED_OVER, CHAT_EDGE_ALLOWANCE_CHECK, CHAT_EDGE_ALLOWANCE_CARRIES,
              CHAT_EDGE_ALLOWANCE_HOLD, CHAT_EDGE_ALLOWANCE_START_FAILED, CHAT_EXECUTE_MODE_VIEW,
              PROJECT_COMMIT_STYLE, FLOW_WRITE)

# the level of a chat that has none
CHAT_EDGE_BASE = "base"

# the error code of an ``api_only_refusal`` / ``new_scenario_refusal`` answer: a test card's TS goes through the
# scenario API only
SCENARIO_API_ONLY = "scenario_is_api_only"

# the codes of a ``case_review_end`` answer
CASE_REVIEWS_MISSING = "case_reviews_missing"      # a case that ran or was skipped has no verdict written
CASE_REVIEW_CONFIRM = "case_review_confirm"        # the round's one question whether a case is missing
NO_CASES = "scenario_no_cases"                     # the self-check's entry for a scenario with no active case

# the ``cause`` of a finding the server wrote for a case left to run, and the heading of the text it is told in
CASES_LEFT = "cases_left"
CASES_LEFT_HEADING = "## Cases left to run"
# the ``cause`` of a finding the server wrote for a broken case left when nothing is left to run: the server's own hold
CASES_BROKEN = "cases_broken"

_handlers: dict[str, Callable[..., Any]] = {}
_lock = threading.Lock()


def register(name: str, handler: Callable[..., Any]) -> None:
    if name not in PORT_NAMES:
        raise ValueError(f"unknown AI run port: {name}")
    if not callable(handler):
        raise TypeError(f"AI run port {name} handler is not callable")
    with _lock:
        _handlers[name] = handler


def unregister(name: str) -> None:
    with _lock:
        _handlers.pop(name, None)


def registered(name: str) -> bool:
    with _lock:
        return name in _handlers


def _call(name: str, *args, **kwargs):
    with _lock:
        handler: Optional[Callable[..., Any]] = _handlers.get(name)
    if handler is None:
        raise LookupError(f"AI run port {name} is not registered")
    return handler(*args, **kwargs)


def run_record(run_id: str) -> Optional[dict]:
    return _call(RUN_RECORD, run_id)


def stored_run(run_id: str) -> Optional[dict]:
    return _call(STORED_RUN, run_id)


def active_lease(group_id: str) -> Optional[dict]:
    return _call(ACTIVE_LEASE, group_id)


def start_run(**kwargs):
    return _call(START_RUN, **kwargs)


def api_base_url(user_id) -> str:
    return _call(API_BASE_URL, user_id)


def group(group_id: str) -> Optional[dict]:
    return _call(GROUP, group_id)


def card_questions(flow_id: str, waiting: dict[int, str]) -> set[int]:
    """The item ids among the Flow's ``waiting`` questions (``{item_id: doc_id}``) a card shows by its [Q] mark."""
    return _call(CARD_QUESTIONS, flow_id, waiting)


def command_access_for_token(auth: dict) -> Optional[str]:
    return _call(COMMAND_ACCESS, auth)


def note_test_record_progress(auth: dict, ts_id: str, kind: str) -> None:
    _call(NOTE_TEST_RECORD, auth, ts_id, kind)


def note_review_submission(run_id: str, rejection: Optional[dict]) -> bool:
    """The inbox refused this run's review submission (``rejection``), or stored it (None)."""
    return bool(_call(NOTE_REVIEW_SUBMISSION, run_id, rejection))


def scenario_only(doc: Optional[dict]) -> bool:
    """``doc`` is a test card's scenario in the card's own cycle: its case runs write no report."""
    return bool(_call(SCENARIO_ONLY, doc))


def case_review_end(doc: Optional[dict], ai_run_id: Optional[str]) -> Optional[dict]:
    """What the end of a review of the test card's scenario ``doc`` comes to by its cases: a refusal or a question
    (``code``), or the ``verdict`` (``hold``: broken cases left, nothing to run) and ``findings`` to store. None:
    ``doc`` is no such scenario."""
    return _call(CASE_REVIEW_END, doc, ai_run_id)


def on_test_card(doc: Optional[dict]) -> bool:
    """``doc`` is a test card's scenario: no report (TSR) is written for it."""
    return bool(_call(ON_TEST_CARD, doc))


def api_only_refusal(doc: Optional[dict]) -> Optional[dict]:
    """The 409 ``SCENARIO_API_ONLY`` body for a test card's TS (the document path is refused), or None."""
    return _call(API_ONLY_REFUSAL, doc)


def new_scenario_refusal(token_rec: Optional[dict]) -> Optional[dict]:
    """Why a new TS document of the test card behind ``token_rec`` is refused (``SCENARIO_API_ONLY``), or None."""
    return _call(NEW_SCENARIO_REFUSAL, token_rec)


def source_changes(scenario: dict) -> dict:
    """What a changed source means for the test card's scenario: ``due``, the cases that have to run again, and ``kept``,
    the cases whose pass stands with the files changed since their runs, by the commit the runs were made on:
    ``{"cases", "source_commit", "paths" (None: not told), "partial"}``."""
    return _call(SOURCE_CHANGES, scenario)


def project_commit_style(project_id: Optional[str]) -> str:
    """The style the AI writes the commit messages of this project in, whoever asked for the work; "" for the default
    one, for an unknown project and with no handler registered."""
    return (_call(PROJECT_COMMIT_STYLE, project_id) or "") if project_id and registered(PROJECT_COMMIT_STYLE) else ""


def base_pulled(group_id: Optional[str]) -> None:
    """The upstream branch was pulled into the Flow branch. The job of its card was stored with the pull's record: this
    only makes the card at once instead of at the next sweep. Called with no Git lock and no AI lease of the pull held.
    Never raises: the pull is done, whatever becomes of its card."""
    if not group_id:
        return
    try:
        _call(BASE_PULLED, group_id)
    except Exception:
        logging.getLogger(__name__).warning("the card of a pull in %s was not made at once", group_id, exc_info=True)


# The edge level of a chat call. With no handler registered every chat is one without a level.

def chat_edge_level(user_id: Optional[str]) -> tuple[str, bool]:
    """``(level, fallback)`` a chat token of the user is issued with; ``fallback``: the level could not be read."""
    return _call(CHAT_EDGE_LEVEL, user_id) if registered(CHAT_EDGE_LEVEL) else (CHAT_EDGE_BASE, False)


def chat_edge_issued(token: dict, level: str, fallback: bool, **call) -> None:
    """The chat token ``token`` (the values of its row) was issued with this level. ``call``: ``followup`` (FlowGate
    called the chat again on its own), ``allowance_id`` and ``carried`` (what the call was started with)."""
    if registered(CHAT_EDGE_ISSUED):
        _call(CHAT_EDGE_ISSUED, token, level, fallback, **call)


def chat_edge_prompt(prompt: str, call: dict, locale: Optional[str]) -> str:
    """``prompt``, settled for the AI, with the lines of the level of the chat call ``call`` at its end."""
    return _call(CHAT_EDGE_PROMPT, prompt, call, locale) if registered(CHAT_EDGE_PROMPT) else prompt


def chat_edge_answered(token_id: str, seq: int, body: str, based_on_seq: int) -> None:
    """The chat call of ``token_id`` wrote the turn ``seq`` with this body, having read up to ``based_on_seq``."""
    if registered(CHAT_EDGE_ANSWERED):
        _call(CHAT_EDGE_ANSWERED, token_id, seq, body, based_on_seq)


def chat_edge_turns(doc_id: str, turns: list[dict]) -> list[dict]:
    """The turns of a conversation as a signed-in screen gets them (``edge_context``); never for an AI."""
    return _call(CHAT_EDGE_TURNS, doc_id, turns) if registered(CHAT_EDGE_TURNS) else turns


def chat_edge_ai_body(body: str) -> str:
    """The body of an AI's turn as another AI reads it: without the marker line of a blocked answer."""
    return _call(CHAT_EDGE_AI_BODY, body) if registered(CHAT_EDGE_AI_BODY) else body


def chat_edge_source_refusal(auth: Optional[dict], needs_write: bool = False) -> Optional[dict]:
    """Why the chat AI behind the token ``auth`` may not change the source now (``status``, ``code``, ``message``,
    ``missing_steps``), or None; anyone else always may. Asked right before the change; ``chat_edge_source_changed``
    tells that it was made. ``needs_write``: the path does not judge the chat's mode itself."""
    return (_call(CHAT_EDGE_SOURCE_REFUSAL, auth, needs_write)
            if registered(CHAT_EDGE_SOURCE_REFUSAL) else None)


def chat_edge_source_changed(auth: Optional[dict]) -> None:
    """The caller behind ``auth`` changed the source, and the change is there; recorded for a chat AI only. Never for a
    request that failed or left the source as it was."""
    if registered(CHAT_EDGE_SOURCE_CHANGED):
        _call(CHAT_EDGE_SOURCE_CHANGED, auth)


def chat_edge_refusal_detail(refusal: dict) -> dict:
    """The ``detail`` of an HTTP answer that tells ``refusal``."""
    return {key: refusal[key] for key in ("code", "message", "missing_steps")}


def chat_edge_edit_once_committed(token_id: str) -> None:
    """The chat call has the edit-once for good; runs in the transaction that commits it."""
    if registered(CHAT_EDGE_EDIT_ONCE_COMMITTED):
        _call(CHAT_EDGE_EDIT_ONCE_COMMITTED, token_id)


def chat_edge_handed_over(token_id: str) -> None:
    """The copied mention of the chat call is about to leave: no run of its own marks where it starts."""
    if registered(CHAT_EDGE_HANDED_OVER):
        _call(CHAT_EDGE_HANDED_OVER, token_id)


def chat_edge_allowance_check(allowance_id: str, doc_id: Optional[str], user_id: str) -> None:
    """The user's chat call may be started with this allowance now, else an HTTPException."""
    _call(CHAT_EDGE_ALLOWANCE_CHECK, allowance_id, doc_id, user_id)


def chat_edge_allowance_carries(allowance_id: Optional[str]) -> bool:
    """The call this allowance starts goes on with the edit-once of the blocked call."""
    return bool(allowance_id and registered(CHAT_EDGE_ALLOWANCE_CARRIES)
                and _call(CHAT_EDGE_ALLOWANCE_CARRIES, allowance_id))


def chat_edge_allowance_hold(allowance_id: str, token: dict, carried: bool) -> None:
    """The chat token ``token`` takes the allowance, in the transaction that stores it; an HTTPException when another
    call was first."""
    _call(CHAT_EDGE_ALLOWANCE_HOLD, allowance_id, token, carried)


def chat_edge_allowance_start_failed(allowance_id: Optional[str]) -> None:
    """The start request with this allowance failed: its call gives back what it took."""
    if allowance_id and registered(CHAT_EDGE_ALLOWANCE_START_FAILED):
        _call(CHAT_EDGE_ALLOWANCE_START_FAILED, allowance_id)


def chat_cards_changed(**change) -> None:
    """A Graph run or a card's AI took or left the Flow (``flow_id``, or the Graph run ``run_id``; ``stopped``: a
    person stopped it). Told after the open transaction commits; never the caller's failure."""
    if registered(CHAT_CARDS_CHANGED):
        _call(CHAT_CARDS_CHANGED, **change)


def chat_answering_mode(user_id: str, project_id: str, group_id: str, chat_doc_id: str) -> Optional[str]:
    """The mode the user's call that answers in the conversation has now (None: none answers). A copied mention is
    capped to it, so with no handler registered this raises instead of telling that none answers."""
    return _call(CHAT_ANSWERING_MODE, user_id, project_id, group_id, chat_doc_id)


def flow_write(flow_id: str, body: Callable[[], Any], *, gone: Exception, busy: Exception,
               before: Optional[Callable[[], Callable[[], object]]] = None) -> Any:
    """``body`` in one transaction under the Flow's write guard; raises ``gone`` for a Flow that is no longer there and
    ``busy`` for a lock that was not had. With no handler registered this raises: nothing is written unguarded.
    ``before``: file work under the lock ahead of the transaction; it answers how to take that work back."""
    return _call(FLOW_WRITE, flow_id, body, gone=gone, busy=busy, before=before)


def chat_execute_mode_view() -> dict:
    """How execute mode differs from the Self-check deny list: ``execute_groups`` (names refused there only) and
    ``execute_marks`` (listed names it treats its own way). Empty with no handler registered."""
    return _call(CHAT_EXECUTE_MODE_VIEW) if registered(CHAT_EXECUTE_MODE_VIEW) else {}
