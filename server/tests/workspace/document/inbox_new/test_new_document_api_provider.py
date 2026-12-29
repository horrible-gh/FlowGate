"""The first registration of a report by an API provider, from the tool it is offered to the stored document: the tool
tells how to write the commit message, and the message it sends is taken the way the person's setting says."""
import pytest

from flowgate.shared import commit_style
from testkit.fakes.ai_api_author import api_author  # noqa: F401  (registers the fixture)
from testkit.fakes.document_new import COMMIT, REPORT, registration, stored  # noqa: F401  (registers the fixture)
from testkit.seed import commit_styles
from testkit.seed.commit_styles import MESSAGE, STYLE, default_words

DOCUMENT = {"title": "Login report", "doc_type": "TR", "content": REPORT}


@pytest.fixture
def report_step(registration):
    """The registration in a Flow whose next step is the report."""
    registration.plan("TR")
    return registration


def message_rule(tool: dict) -> str:
    return tool["schema"]["properties"]["commit_message"]["description"]


def registered(run: dict) -> dict:
    """The stored document of the run's last submission."""
    event = run["submission_events"][-1]
    assert event["ok"] is True, event
    return stored(event["doc_id"])


def test_a_default_message_is_asked_for_and_stored(report_step, api_author):
    run = api_author.register(report_step, {**DOCUMENT, "commit_message": COMMIT})

    row = registered(run)
    assert "type(scope): summary" in message_rule(api_author.offered[0])
    assert row["commit_message"] == COMMIT and commit_style.MARK not in row["meta"]


def test_a_message_in_the_persons_style_is_asked_for_and_stored_with_its_lines(report_step, api_author):
    commit_styles.write(report_step.owner)

    run = api_author.register(report_step, {**DOCUMENT, "commit_message": MESSAGE})

    row, told = registered(run), message_rule(api_author.offered[0])
    assert told.endswith(commit_style.section(STYLE, "en")) and default_words(told) == []
    assert row["commit_message"] == MESSAGE and row["meta"][commit_style.MARK] is True


@pytest.mark.parametrize("styled, message", [(False, COMMIT), (True, MESSAGE)], ids=["default", "styled"])
def test_a_report_sent_without_a_message_is_refused_and_taken_when_it_is_sent_again(
        report_step, api_author, styled, message):
    if styled:
        commit_styles.write(report_step.owner)

    run = api_author.register(report_step, DOCUMENT, {**DOCUMENT, "commit_message": message})

    assert "HTTP 422" in api_author.told[0] and "invalid_commit_message" in api_author.told[0]
    assert (STYLE.split("\n")[0] in api_author.told[0]) is styled
    assert registered(run)["commit_message"] == message


def test_a_message_sent_with_another_document_is_ignored(registration, api_author):
    run = api_author.register(registration, {"title": "Login memo", "doc_type": "M", "content": "# Memo\n\nChecked.\n",
                                             "commit_message": COMMIT})

    assert not registered(run)["commit_message"]
