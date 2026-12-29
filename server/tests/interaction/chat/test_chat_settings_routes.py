"""GET and PATCH /api/v1/me/chat-settings: the signed-in user's chat settings."""
import pytest

from flowgate.shared import ai_run_ports

UNSCOPED_BAD = [
    pytest.param({"send_action": "shout"}, "send_action", id="send-action-unknown"),
    pytest.param({"send_action": None}, "send_action", id="send-action-null"),
    pytest.param({"context_mode": "never"}, "context_mode", id="context-mode-unknown"),
    pytest.param({"context_turns": 0}, "context_turns", id="turns-zero"),
    pytest.param({"context_turns": 1000}, "context_turns", id="turns-too-many"),
    pytest.param({"context_turns": True}, "context_turns", id="turns-bool"),
    pytest.param({"context_turns": "20"}, "context_turns", id="turns-text"),
    pytest.param({"command_policy": "maybe"}, "command_policy", id="policy-unknown"),
    pytest.param({"case_self_check_auto_approve": "yes"}, "case_self_check_auto_approve", id="self-check-text"),
    pytest.param({"case_self_check_auto_approve": None}, "case_self_check_auto_approve", id="self-check-null"),
    pytest.param({"timeout_seconds": 59}, "timeout_seconds", id="timeout-short"),
    pytest.param({"command_timeout_seconds": 2000}, "command_timeout_seconds", id="command-timeout-long"),
    pytest.param({"card_followup_limit": 11}, "card_followup_limit", id="followup-limit-high"),
    pytest.param({"commit_message_mode": "free"}, "commit_message_mode", id="commit-mode-unknown"),
    pytest.param({"commit_message_mode": None}, "commit_message_mode", id="commit-mode-null"),
    pytest.param({"commit_message_style": "x" * 1001}, "commit_message_style", id="commit-style-too-long"),
    pytest.param({"commit_message_style": 5}, "commit_message_style", id="commit-style-number"),
    pytest.param({"commit_message_style": "a\x07b"}, "commit_message_style", id="commit-style-control-character"),
    pytest.param({"favourite_colour": "red"}, "favourite_colour", id="unknown-field"),
    pytest.param({"source_access_mode": "edit"}, "source_access_mode", id="access-needs-a-flow"),
    pytest.param({"provider_id": "anything"}, "provider_id", id="provider-needs-a-flow"),
]
SCOPED_BAD = [
    pytest.param({"source_access_mode": "root"}, "source_access_mode", id="access-unknown"),
    pytest.param({"provider_id": "no-such-provider"}, "provider_id", id="provider-unknown"),
]


def scope_of(flow):
    return {"project_id": flow["project_id"], "group_id": flow["group_id"]}


def test_settings_of_a_user_who_never_saved_are_the_defaults_and_a_flow_adds_its_scope(client, flow):
    response = client.get("/api/v1/me/chat-settings")
    scoped = client.get("/api/v1/me/chat-settings", params=scope_of(flow))

    assert response.status_code == 200
    body = response.json()
    settings = body["settings"]
    assert body["ok"] is True and body["is_default"] is True and body["source_access_scope"] is None
    assert (settings["send_action"], settings["context_mode"], settings["context_turns"]) == ("none", "checkpoint_recent", 20)
    assert settings["source_access_mode"] == "read_only" and settings["command_policy"] == "user_approval"
    assert body["domain"]["source_access_mode"] == ["read_only", "execute", "edit", "edit_once"]
    assert body["domain"]["command_policy"] == ["always_approve", "user_approval", "reject"]
    assert scoped.json()["source_access_scope"] == scope_of(flow) and scoped.json()["settings"]["provider_id"] is None


def test_patch_saves_the_sent_fields_only_and_an_empty_patch_saves_nothing(client, member_client):
    empty = client.patch("/api/v1/me/chat-settings", json={})
    saved = client.patch("/api/v1/me/chat-settings", json={
        "send_action": "invoke_ai", "context_mode": "all", "context_turns": 7,
        "timeout_seconds": 120, "command_timeout_seconds": 30, "card_followup_limit": 5})
    read = client.get("/api/v1/me/chat-settings")
    seen_by_member = member_client.get("/api/v1/me/chat-settings")

    assert empty.status_code == 200 and empty.json()["is_default"] is True
    assert saved.status_code == 200, saved.text
    settings = saved.json()["settings"]
    assert saved.json()["is_default"] is False and settings["command_policy"] == "user_approval"
    assert (settings["send_action"], settings["context_mode"], settings["context_turns"]) == ("invoke_ai", "all", 7)
    assert (settings["timeout_seconds"], settings["command_timeout_seconds"], settings["card_followup_limit"]) == (120, 30, 5)
    assert read.json()["settings"]["send_action"] == "invoke_ai"
    assert seen_by_member.status_code == 200 and seen_by_member.json()["settings"]["send_action"] == "none"


def test_patch_saves_the_source_access_and_the_policy_of_one_flow_only(client, flow):
    response = client.patch("/api/v1/me/chat-settings", params=scope_of(flow),
                            json={"source_access_mode": "execute", "command_policy": "always_approve"})

    assert response.status_code == 200, response.text
    assert response.json()["settings"]["source_access_mode"] == "execute"
    read = client.get("/api/v1/me/chat-settings", params=scope_of(flow)).json()["settings"]
    assert read["source_access_mode"] == "execute" and read["command_policy"] == "always_approve"
    assert client.get("/api/v1/me/chat-settings").json()["settings"]["source_access_mode"] == "read_only"


def test_automatic_self_check_approval_is_mine_and_leaves_the_other_settings_unsaved(client, member_client):
    before = client.get("/api/v1/me/chat-settings").json()
    saved = client.patch("/api/v1/me/chat-settings", json={"case_self_check_auto_approve": True})
    read = client.get("/api/v1/me/chat-settings").json()
    member = member_client.get("/api/v1/me/chat-settings").json()
    off = client.patch("/api/v1/me/chat-settings", json={"case_self_check_auto_approve": False})

    assert before["settings"]["case_self_check_auto_approve"] is False
    assert before["defaults"]["case_self_check_auto_approve"] is False
    assert saved.status_code == 200, saved.text
    assert read["settings"]["case_self_check_auto_approve"] is True
    # is_default: no user_chat_settings row was made
    assert read["is_default"] is True and read["settings"]["updated_at"] is None
    assert member["settings"]["case_self_check_auto_approve"] is False
    assert off.json()["settings"]["case_self_check_auto_approve"] is False


def test_the_commit_message_style_is_mine_and_its_text_stays_while_the_default_is_chosen(client, member_client):
    def commit_fields(answer):
        return answer.json()["settings"]["commit_message_mode"], answer.json()["settings"]["commit_message_style"]

    path, style = "/api/v1/me/chat-settings", "가" * 998 + "\n끝"
    before = client.get(path)
    saved = client.patch(path, json={"commit_message_mode": "custom", "commit_message_style": style})
    default = client.patch(path, json={"commit_message_mode": "default"})
    again = client.patch(path, json={"commit_message_mode": "custom"})

    assert commit_fields(before) == ("default", "")
    assert before.json()["domain"]["commit_message_mode"] == ["default", "custom"]
    assert before.json()["domain"]["commit_message_style_max"] == 1000
    assert saved.status_code == 200, saved.text
    assert [commit_fields(answer) for answer in (saved, default, again)] == [
        ("custom", style), ("default", style), ("custom", style)]
    # its own storage: no user_chat_settings row was made
    assert again.json()["is_default"] is True and commit_fields(member_client.get(path)) == ("default", "")


@pytest.mark.parametrize("mode, text, counts", [
    ("custom", " Korean, please \n", "Korean, please"), ("custom", " \n ", ""), ("default", "Korean, please", "")])
def test_a_style_counts_only_when_it_is_chosen_and_written(client, admin_user, mode, text, counts):
    saved = client.patch("/api/v1/me/chat-settings", json={"commit_message_mode": mode, "commit_message_style": text})

    assert saved.status_code == 200, saved.text
    assert ai_run_ports.chat_commit_style(admin_user["user_id"]) == counts
    assert ai_run_ports.chat_commit_style("nobody") == ai_run_ports.chat_commit_style(None) == ""


@pytest.mark.parametrize("patch, field", UNSCOPED_BAD)
def test_patch_with_a_bad_field_is_a_422_naming_the_field(client, patch, field):
    response = client.patch("/api/v1/me/chat-settings", json=patch)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request" and response.json()["error"]["field"] == field


@pytest.mark.parametrize("patch, field", SCOPED_BAD)
def test_patch_of_a_flow_with_a_bad_field_is_a_422_naming_the_field(client, flow, patch, field):
    response = client.patch("/api/v1/me/chat-settings", params=scope_of(flow), json=patch)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["field"] == field


def test_a_project_without_its_flow_is_a_422(client, flow):
    half = client.get("/api/v1/me/chat-settings", params={"project_id": flow["project_id"]})

    assert half.status_code == 422, half.text
    assert half.json()["error"]["field"] == "source_access_mode"


def test_scope_that_the_user_may_not_use_is_refused(outsider_client, flow):
    read = outsider_client.get("/api/v1/me/chat-settings", params=scope_of(flow))
    write = outsider_client.patch("/api/v1/me/chat-settings", params=scope_of(flow), json={"source_access_mode": "edit"})

    assert read.status_code == 403, read.text
    assert write.status_code == 403, write.text


@pytest.mark.parametrize("missing", ["project", "flow"])
def test_scope_that_does_not_exist_is_a_404(client, flow, missing):
    scope = {"project_id": "noproject" if missing == "project" else flow["project_id"],
             "group_id": flow["group_id"] if missing == "project" else f"{flow['project_id']}.none.9999"}

    response = client.get("/api/v1/me/chat-settings", params=scope)

    assert response.status_code == 404, response.text


def test_callers_without_a_sign_in_are_refused(anonymous_client):
    read = anonymous_client.get("/api/v1/me/chat-settings")
    write = anonymous_client.patch("/api/v1/me/chat-settings", json={"send_action": "none"})

    assert read.status_code == 401 and write.status_code == 401, (read.text, write.text)
