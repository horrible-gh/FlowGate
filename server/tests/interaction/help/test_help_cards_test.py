"""F172-31: one help item, cards/test, for the test card AI and the chat AI."""
import pytest

from flowgate.delivery.verify.runs.spec import parse_spec
from flowgate.interaction.help import loader

ITEM = "/api/v1/help/items/cards/test"


def test_cards_test_passes_the_catalog_check_in_every_language():
    assert loader.validate_catalog() is True
    for locale in ("ko", "en", "ja"):
        item, resolved, missing = loader.load_item("cards/test", locale)
        assert (item["locale"], resolved, missing) == (locale, locale, [])


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_the_example_specification_parses_in_every_language(locale):
    item, resolved, _missing = loader.load_item("cards/test", locale)
    assert resolved == locale

    parsed = parse_spec(item["request"]["cases"]["example"])

    assert parsed["errors"] == []
    assert [(c["case_id"], c["check"]) for c in parsed["cases"]] == [("TC-001", "code"), ("TC-002", "manual")]


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_test_card_token_and_chat_token_read_the_same_item(token_client, chat_client, locale):
    card = token_client("TS", scope="test_run").get(f"{ITEM}?locale={locale}")
    chat = chat_client(mode="read").get(f"{ITEM}?locale={locale}")

    assert card.status_code == 200, card.text
    assert chat.status_code == 200, chat.text
    assert card.json()["content"]["request"]["actions"] == chat.json()["content"]["request"]["actions"]
    assert "/test-spec/cases/{case_id}/run" in card.json()["content"]["request"]["actions"][1]["route"]
