"""The run's time ending right before a model call: the loop ends as timed out and handles no earlier answer again."""
import pytest

from testkit.fakes.ai_api_loop import api_loop, call  # noqa: F401  (fixture)
from testkit.fakes.ai_api_loop_deadline import time_readings  # noqa: F401  (fixture)

DOCUMENT = {"title": "Report", "content": "# Report", "doc_type": "NR"}
LEFT = 1000.0
FIRST_TURN = (LEFT, LEFT)
# Both ways a later turn finds the time used up must end the run alike.
SECOND_TURN = pytest.mark.parametrize("readings", [
    (*FIRST_TURN, 0.0), (*FIRST_TURN, LEFT, 0.0)], ids=["at the start of the turn", "right before the call"])


def assert_timed_out(loop, turns):
    assert loop.run["timed_out"] is True
    assert (loop.run["api_turns_used"], loop.run["turn_limit_exhausted"]) == (turns, False)


@pytest.mark.parametrize("readings", [(0.0,), (LEFT, 0.0)], ids=["at the start of the turn", "right before the call"])
def test_time_that_ends_in_the_first_turn_calls_no_model(api_loop, time_readings, readings):
    time_readings(*readings)

    assert api_loop.execute() == ("started_ok", None)

    assert api_loop.requests == [] and "model_http_calls" not in api_loop.run
    assert api_loop.run["last_message_received"] is False
    assert_timed_out(api_loop, turns=1)


@SECOND_TURN
def test_refused_submission_of_the_turn_before_is_not_sent_again(api_loop, time_readings, readings):
    time_readings(*readings)
    api_loop.answer("_inbox_register", 422, {"ok": False, "code": "not_accepted"})
    api_loop.model(call("register_document", DOCUMENT, "submit"))

    assert api_loop.execute() == ("started_ok", None)

    assert api_loop.inputs("_inbox_register") == [DOCUMENT]
    assert [call_id for call_id, _text in api_loop.tool_results()] == ["submit"]
    assert len(api_loop.requests) == 1 and len(api_loop.run["register_errors"]) == 1
    assert_timed_out(api_loop, turns=2)


@SECOND_TURN
def test_tool_of_the_turn_before_is_not_run_again(api_loop, time_readings, readings):
    time_readings(*readings)
    api_loop.model(call("read_help", {}, "read"), text="Reading.")

    assert api_loop.execute() == ("started_ok", None)

    assert api_loop.inputs("read_help") == [{}]
    assert api_loop.run["tool_calls_received"] == 1 and api_loop.run["last_message"] == "Reading."
    assert_timed_out(api_loop, turns=2)


@SECOND_TURN
def test_text_of_a_timed_out_chat_is_not_registered_as_its_reply(api_loop, time_readings, readings):
    time_readings(*readings)
    api_loop.model(call("read_help", {}, "read"), text="Let me look.")

    assert api_loop.execute(scope="chat") == ("started_ok", None)

    assert api_loop.inputs("_conversation_turn_register") == []
    assert api_loop.run["last_message"] == "Let me look."
    assert_timed_out(api_loop, turns=2)
