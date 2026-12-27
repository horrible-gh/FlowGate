"""One help item, cards/test, for the test card AI and the chat AI: the card scenario API only."""
import json

import pytest

from flowgate.interaction.help import loader

ITEM = "/api/v1/help/items/cards/test"


def test_cards_test_passes_the_catalog_check_in_every_language():
    assert loader.validate_catalog() is True
    for locale in ("ko", "en", "ja"):
        item, resolved, missing = loader.load_item("cards/test", locale)
        assert (item["locale"], resolved, missing) == (locale, locale, [])


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_the_example_is_a_scenario_api_case_registration_in_every_language(locale):
    item, resolved, _missing = loader.load_item("cards/test", locale)
    assert resolved == locale

    cases = item["request"]["cases"]["example"]["cases"]

    assert [(c["case_label"], c["check_method"]) for c in cases] == [("TC-001", "code"), ("TC-002", "manual")]


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_test_card_token_and_chat_token_read_the_same_item(token_client, chat_client, locale):
    card = token_client("TS", scope="test_run").get(f"{ITEM}?locale={locale}")
    chat = chat_client(mode="read").get(f"{ITEM}?locale={locale}")

    assert card.status_code == 200, card.text
    assert chat.status_code == 200, chat.text
    request = card.json()["content"]["request"]
    assert request["actions"] == chat.json()["content"]["request"]["actions"]
    # secure the scenario -> register cases -> check them in the [Scenario] window -> run
    order = [json.dumps(step["route"]) for step in request["order"]]
    assert "/test-scenario" in order[0] and "/test-scenarios/{scenario_id}/cases" in order[1]
    assert "/test-scenarios/{scenario_id}" in order[2] and "/test-cases/{case_id}/runs" in order[3]
    # the old document path is not taught any more
    assert "/test-spec/" not in json.dumps(request)


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_a_code_cases_run_result_and_a_persons_broken_record_are_two_routes(token_client, locale):
    response = token_client("TS", scope="test_run").get(f"{ITEM}?locale={locale}")
    assert response.status_code == 200, response.text
    content = response.json()["content"]
    run_result, broken = "/test-case-runs/{exec_id}/result", "/test-cases/{case_id}/result"

    of_run, = [a for a in content["request"]["actions"] if run_result in json.dumps(a["route"])]
    of_case, = [a for a in content["request"]["actions"] if broken in json.dumps(a["route"])]
    assert "code_case_server_only" in of_run["body"]
    assert "broken_reason" in of_case["body"] and "code_case_server_only" in of_case["body"]
    # the server records what it ran, a person only that the case is broken
    server, person = [row["how"] for row in content["response"]["recording"] if row["case"].startswith("code")]
    assert run_result in server and broken not in server
    assert broken in person and run_result not in person
    assert run_result in content["errors"] and broken in content["errors"]


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_a_changed_source_is_told_for_a_passed_and_a_failed_case(locale):
    item, _resolved, _missing = loader.load_item("cards/test", locale)

    status, verdict = item["response"]["status"], item["response"]["verdict"]

    assert "`rerun_reason`" in status and "`source_changed`" in status
    assert "`case_ids`" in verdict and "`case_already_judged`" in verdict


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_a_chat_is_told_to_judge_only_with_an_approved_self_check(token_client, locale):
    response = token_client("TS", scope="test_run").get(f"{ITEM}?locale={locale}")
    assert response.status_code == 200, response.text
    content = response.json()["content"]

    asked, = [a for a in content["request"]["actions"] if "/case-self-checks" in json.dumps(a["route"])]
    assert "case_ids" in asked["body"] and "`terminal`" in asked["body"]
    assert "`case_self_check_required`" in content["errors"] and "`case_self_check_not_requestable`" in content["errors"]


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_a_cases_run_history_and_review_history_are_two_routes(token_client, locale):
    response = token_client("TS", scope="test_run").get(f"{ITEM}?locale={locale}")
    assert response.status_code == 200, response.text
    content = response.json()["content"]
    routes = [json.dumps(action["route"]) for action in content["request"]["actions"]]

    assert any("GET" in r and "/test-cases/{case_id}/runs" in r for r in routes), routes
    assert any("GET" in r and "/test-cases/{case_id}/reviews" in r for r in routes), routes
    # a card whose scenario line holds a TS of the document era is told to have it migrated, not to secure it again
    assert "scenario_document_written" in json.dumps(content["request"]["order"][0])
    assert "migrate_scenario" in content["errors"]
