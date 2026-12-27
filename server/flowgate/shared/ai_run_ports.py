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
PORT_NAMES = (RUN_RECORD, STORED_RUN, ACTIVE_LEASE, START_RUN, API_BASE_URL, GROUP, COMMAND_ACCESS,
              NOTE_TEST_RECORD, NOTE_REVIEW_SUBMISSION, SCENARIO_ONLY, CASE_REVIEW_END,
              ON_TEST_CARD, API_ONLY_REFUSAL, NEW_SCENARIO_REFUSAL, SOURCE_CHANGES, BASE_PULLED)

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
