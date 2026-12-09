"""GET/PATCH /api/v1/me/ui-settings: the Designer's right-hand tab order and the tabs taken out into windows."""
import pytest

from testkit.seed import account_settings as settings_seed

URL = "/api/v1/me/ui-settings"
ORDER = "designer_right_tab_order"
FLOATING = "designer_right_tab_floating"
KEYS = ["conversation", "palette", "git", "file"]
DEFAULTS = ("conversation,palette,git,file", "file")
REVERSED = "file,git,palette,conversation"


def right_tabs(client):
    settings = client.get(URL).json()["settings"]
    return settings[ORDER], settings[FLOATING]


def test_a_new_user_reads_the_default_order_with_only_the_file_tool_floating(user_client):
    body = user_client.get(URL).json()

    assert (body["settings"][ORDER], body["settings"][FLOATING]) == DEFAULTS
    assert (body["defaults"][ORDER], body["defaults"][FLOATING]) == DEFAULTS
    assert body["domain"][ORDER] == KEYS and body["domain"][FLOATING] == KEYS
    assert body["unavailable"] == []


def test_both_values_are_saved_per_user_without_choosing_a_retention(user_client, client):
    saved = user_client.patch(URL, json={ORDER: REVERSED, FLOATING: "git,file"})

    assert saved.status_code == 200 and saved.json()["is_default"] is True
    assert (saved.json()["settings"][ORDER], saved.json()["settings"][FLOATING]) == (REVERSED, "git,file")
    assert right_tabs(user_client) == (REVERSED, "git,file")
    assert user_client.get(URL).json()["settings"]["designer_tab_hidden_git"] is False
    assert right_tabs(client) == DEFAULTS


def test_a_value_not_sent_keeps_what_was_saved(user_client):
    user_client.patch(URL, json={ORDER: REVERSED})

    user_client.patch(URL, json={FLOATING: "git"})

    assert right_tabs(user_client) == (REVERSED, "git")


def test_the_floating_tabs_are_stored_in_tab_key_order(user_client):
    response = user_client.patch(URL, json={FLOATING: "file,conversation,git"})

    assert response.status_code == 200
    assert right_tabs(user_client) == (DEFAULTS[0], "conversation,git,file")


def test_no_floating_tab_is_a_saved_value_and_not_a_missing_one(user_client):
    response = user_client.patch(URL, json={FLOATING: ""})

    assert response.status_code == 200
    assert right_tabs(user_client) == (DEFAULTS[0], "")


@pytest.mark.parametrize("field, value", [
    (ORDER, ""),
    (ORDER, "conversation,palette,git"),
    (ORDER, "conversation,palette,git,file,file"),
    (ORDER, "conversation,palette,git,git"),
    (ORDER, "conversation, palette,git,file"),
    (ORDER, "conversation,palette,git,nope"),
    (ORDER, "conversation,palette,git,file,"),
    (ORDER, 123),
    (ORDER, None),
    (ORDER, True),
    (ORDER, KEYS),
    (FLOATING, "file,file"),
    (FLOATING, "git, file"),
    (FLOATING, " file"),
    (FLOATING, "nope"),
    (FLOATING, "file,"),
    (FLOATING, ","),
    (FLOATING, 1),
    (FLOATING, None),
    (FLOATING, False),
    (FLOATING, ["file"]),
])
def test_a_value_that_breaks_the_rule_refuses_the_whole_patch(user_client, field, value):
    response = user_client.patch(URL, json={"designer_tab_hidden_git": True, field: value})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request" and error["field"] == field
    assert user_client.get(URL).json()["settings"]["designer_tab_hidden_git"] is False
    assert right_tabs(user_client) == DEFAULTS


def test_the_right_tab_fields_are_checked_after_every_other_field(user_client):
    with_density = user_client.patch(URL, json={FLOATING: "nope", ORDER: "nope", "designer_start_density": "nope"})
    tabs_only = user_client.patch(URL, json={FLOATING: "nope", ORDER: "nope"})

    assert with_density.status_code == 422 and with_density.json()["error"]["field"] == "designer_start_density"
    assert tabs_only.status_code == 422 and tabs_only.json()["error"]["field"] == ORDER


@pytest.mark.parametrize("order, floating, expected", [
    ("git,git,file,file", "nope", DEFAULTS),
    ("conversation, palette,git,file", "git, file", DEFAULTS),
    (REVERSED, "", (REVERSED, "")),
    (REVERSED, "file,git", (REVERSED, "git,file")),
])
def test_a_stored_value_that_breaks_the_rule_is_read_as_the_default(user_client, user, order, floating, expected):
    settings_seed.store_right_tabs(user, order=order, floating=floating)

    assert right_tabs(user_client) == expected


def test_an_unreadable_row_answers_the_defaults_and_names_the_fields(user_client, unreadable_designer_view):
    response = user_client.get(URL)

    assert response.status_code == 200
    body = response.json()
    assert (body["settings"][ORDER], body["settings"][FLOATING]) == DEFAULTS
    assert ORDER in body["unavailable"] and FLOATING in body["unavailable"]
