"""Every help item listed for a token answers, whole and under the same name in every language."""
import pytest

from testkit.seed.help import names_of

CHAT_LEAVES = ("cards/place", "cards/run", "cards/roles", "cards/questions", "conversation/recovery",
               "conversation/turn", "documents/edit", "documents/edit_by_id")


def test_item_names_never_translate(token_client):
    client = token_client("TR")

    listed = {locale: names_of(client, f"?locale={locale}") for locale in ("ko", "ja", "en")}

    assert listed["ja"] == listed["ko"] == listed["en"]
    assert listed["ko"][:2] == ["notices", "documents"]


@pytest.mark.parametrize("type_code", ["N", "TR", "TS", "P"])
def test_every_listed_item_answers_and_no_chat_leaf_opens(token_client, type_code):
    client = token_client(type_code, scope="new" if type_code == "P" else "edit")

    for name in names_of(client):
        response = client.get(f"/api/v1/help/items/{name}")
        assert response.status_code == 200, (name, response.text)
        for child in response.json().get("children", []):
            assert client.get(f"/api/v1/help/items/{name}/{child['name']}").status_code == 200, (name, child)
    for leaf in CHAT_LEAVES:
        assert client.get(f"/api/v1/help/items/{leaf}").status_code in (403, 404), leaf


@pytest.mark.parametrize("type_code,scope", [("TR", "edit"), ("P", "new"), ("TS", "edit"), ("TR", "review")])
def test_no_item_answers_with_a_placeholder_left_unfilled(token_client, type_code, scope):
    client = token_client(type_code, scope=scope)

    answer = client.get("/api/v1/help?detail=true")

    assert answer.status_code == 200, answer.text
    assert "{{" not in answer.text
    for item in answer.json()["items"]:
        for child in item.get("children", []):
            text = client.get(f"/api/v1/help/items/{item['name']}/{child['name']}").text
            assert "{{" not in text, (item["name"], child["name"])


def test_item_names_are_case_sensitive(token_client):
    assert token_client("TR").get("/api/v1/help/items/Notices").status_code == 404
