"""The log line of an AI start that did not happen: waiting for the Flow's running AI is routine, anything else is not."""
import logging

import pytest
from fastapi import HTTPException

from flowgate.flow.graph.engine.nodes import dispatch

BUSY = HTTPException(status_code=409, detail={"code": "run_in_progress", "message": "busy"})
JOB = {"run_id": "run_none", "node_key": "gn_none", "graph_exec_id": "exec_none"}


@pytest.fixture
def start_lines(caplog):
    """``start_lines()``: ``(level, text)`` of the lines logged about an AI start so far."""
    caplog.set_level(logging.DEBUG)
    return lambda: [(entry.levelname, entry.getMessage()) for entry in caplog.records
                    if entry.getMessage().startswith("graph AI start")]


@pytest.fixture
def kept_requests(unwired_execution_hooks):
    """The execution port keeps every refused start for a later try."""
    unwired_execution_hooks.register(lambda action, *args, **kwargs: action == "start_failed")


def test_a_start_that_waits_for_the_running_ai_is_a_debug_line(store, ai_starts, kept_requests, start_lines):
    ai_starts.fail_next(BUSY)

    dispatch.start_ai(JOB)

    (level, text), = start_lines()
    assert level == "DEBUG" and text.startswith("graph AI start waits run=run_none node=gn_none")


def test_any_other_kept_failure_stays_a_warning(store, ai_starts, kept_requests, start_lines):
    ai_starts.fail_next()

    dispatch.start_ai(JOB)

    assert start_lines() == [("WARNING", "graph AI start failed run=run_none node=gn_none: provider unavailable")]
