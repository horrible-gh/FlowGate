"""The edge level in GET and PATCH /api/v1/me/chat-settings, and the name the screen shows for it."""
import pytest

from testkit.seed import flow_card, workspace_conversation

URL = "/api/v1/me/chat-settings"
NAME_KEY = "chat_edge_context_name"


def scope_of(flow):
    return {"project_id": flow["project_id"], "group_id": flow["group_id"]}


def access_row(user, flow):
    from flowgate.interaction.chat.repository import user_chat_source_access

    return user_chat_source_access.get(user["user_id"], flow["project_id"], flow["group_id"])


def rename(store, value):
    store._execute("UPDATE system_settings SET setting_value = ? WHERE setting_key = ?", [value, NAME_KEY])


def test_level_is_base_until_the_user_picks_one_and_is_theirs_alone(client, member_client, flow):
    before = client.get(URL).json()
    saved = client.patch(URL, json={"edge_context_level": "mid"})
    after = client.get(URL, params=scope_of(flow)).json()

    assert before["settings"]["edge_context_level"] == before["defaults"]["edge_context_level"] == "base"
    assert before["domain"]["edge_context_level"] == ["base", "low", "mid", "high"]
    assert before["edge_context"] == {"name": "엣지 컨텍스트"}
    assert saved.status_code == 200, saved.text
    assert saved.json()["settings"]["edge_context_level"] == after["settings"]["edge_context_level"] == "mid"
    # is_default: no user_chat_settings row was made
    assert after["is_default"] is True and after["settings"]["updated_at"] is None
    assert member_client.get(URL).json()["settings"]["edge_context_level"] == "base"


@pytest.mark.parametrize("value", [None, "", "extreme", "HIGH", 1, True, ["high"]])
def test_unknown_level_is_a_422_and_saves_nothing(client, value):
    client.patch(URL, json={"edge_context_level": "low"})

    response = client.patch(URL, json={"edge_context_level": value})

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"
    assert response.json()["error"]["field"] == "edge_context_level"
    assert client.get(URL).json()["settings"]["edge_context_level"] == "low"


def test_saving_the_level_leaves_the_mode_and_the_claimed_edit_once_as_they_are(client, flow, chat, admin_user):
    flow_card.chat_mode(admin_user, flow, "edit_once")
    workspace_conversation.chat_token(chat, admin_user)
    claimed = access_row(admin_user, flow)

    for scope in ({}, scope_of(flow)):
        for level in ("high", "base"):
            assert client.patch(URL, params=scope, json={"edge_context_level": level}).status_code == 200

    assert access_row(admin_user, flow) == claimed


def test_an_unused_edit_once_is_still_there_after_the_level_is_saved(client, flow, chat, admin_user):
    flow_card.chat_mode(admin_user, flow, "edit_once")
    unused = access_row(admin_user, flow)

    client.patch(URL, params=scope_of(flow), json={"edge_context_level": "low"})

    assert access_row(admin_user, flow) == unused
    assert workspace_conversation.chat_token(chat, admin_user)["source_access"] == "read_write"


def test_saving_the_mode_leaves_the_level_as_it_is(client, flow):
    client.patch(URL, json={"edge_context_level": "high"})

    for mode in ("execute", "edit", "edit_once", "read_only"):
        saved = client.patch(URL, params=scope_of(flow), json={"source_access_mode": mode})
        settings = saved.json()["settings"]
        assert (settings["source_access_mode"], settings["edge_context_level"]) == (mode, "high")


def test_name_comes_from_its_one_system_setting(client, store):
    rename(store, "  Rule\nlevel ")
    named = client.get(URL).json()["edge_context"]
    rename(store, "  ")
    blank = client.get(URL).json()["edge_context"]

    assert named == {"name": "Rule level"}
    assert blank == {"name": "엣지 컨텍스트"}
