"""The test card AI is never told to run code Cases: a one-stage writer saves the scenario and ends (FlowGate runs
the code Cases after it), and after FlowGate's code run the AI is handed only the Cases still left."""
import pytest

from flowgate.delivery.verify.runs import service as runs
from testkit.fakes.delivery_verify import scenario_text  # noqa: F401  (fixture)

API = "http://testserver/flowgate/api/v1"
TS = "flowgate.v02test.0172.0020-TS"
DOC = {"doc_id": TS, "project_id": "flowgate", "module": "v02test", "group_id": "flowgate.v02test.0172",
       "title": "scenario"}
SCENARIO = """---
test_contract_version: 2
---

# Login scenario

## Test Specification

### TC-001: the login page opens
- procedure: open /login
- expected: the login form is shown
- check: manual
- checker: human

### TC-002: a wrong password is refused
- procedure: run the login refusal test file
- expected: the sign-in is refused
- check: code
- run_command: pytest -q tests/test_login_refusal.py

### TC-003: the help link opens
- procedure: open the help link
- expected: the help page is shown
- check: manual
- checker: human
"""


@pytest.fixture(autouse=True)
def scenario(scenario_text):  # noqa: F811
    scenario_text(SCENARIO)


def mention(**options):
    return runs._build_test_run_mention(doc=DOC, api_base_url=API, raw_token="tok", locale="en",
                                        specification=True, **options)


@pytest.mark.parametrize("one_stage", [False, True])
def test_no_mention_asks_the_ai_to_run_or_wait_for_code_cases(one_stage):
    text = mention(one_stage=one_stage)

    assert "case run action of cards/test" not in text
    assert "Wait for all server runs" not in text
    assert "Never start or wait for a server run" in text


def test_a_one_stage_writer_saves_and_ends_and_flowgate_runs_the_code_cases():
    text = mention(one_stage=True)

    assert "Do NOT run the automated (code) Cases yourself" in text
    assert "FlowGate then runs every code Case in order" in text
    assert "save them and run them" not in text


def test_after_the_code_run_only_the_cases_left_are_handed_over():
    text = mention(one_stage=True, code_ran=True, recorded_case_ids={"TC-001"})

    mine = text.split("Cases you record (attempt")[1].split("Automated Cases")[0]
    assert "TC-003" in mine and "TC-001" not in mine and "TC-002" not in mine
    assert "were run by FlowGate on the server, in order" in text
    assert "Scenario writing and run" not in text                      # the scenario is final for this step
