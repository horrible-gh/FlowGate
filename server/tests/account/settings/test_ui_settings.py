"""GET/PATCH /api/v1/me/ui-settings: the signed-in user's own interface settings."""
import pytest

RETENTION = "ai_finished_card_retention_minutes"
RETENTION_CHOICES = [-1, 0, 30, 60, 120, 180, 360, 720, 1440]
RETENTION_MESSAGE = f"{RETENTION} must be one of -1, 0, 30, 60, 120, 180, 360, 720, 1440."
DEFAULTS = {RETENTION: -1, "designer_left_width": 280, "designer_right_width": 300, "designer_bottom_height": 320,
            "designer_taskbar_style": "flowgate", "voice_action": "text", "voice_service": "", "voice_model": "",
            "voice_realtime": False,
            **{f"designer_font_scale_{area}": 100 for area in ("all", "chat", "document", "panel", "code", "terminal")},
            **{f"designer_tab_hidden_{tab}": False for tab in ("project", "file", "palette", "conversation", "git")},
            "designer_start_density": "normal",
            "designer_right_tab_order": "conversation,palette,git,file", "designer_right_tab_floating": "file"}


def settings_of(client):
    return client.get("/api/v1/me/ui-settings").json()["settings"]


def refusal(field, message):
    return {"ok": False, "error": {"code": "invalid_request", "field": field, "message": message}}


def test_a_new_user_reads_the_defaults_and_reading_creates_nothing(user_client):
    first = user_client.get("/api/v1/me/ui-settings")
    second = user_client.get("/api/v1/me/ui-settings")

    body = first.json()
    assert first.status_code == 200 and body["ok"] is True and body["is_default"] is True
    assert body["defaults"] == DEFAULTS
    assert body["settings"] == {**DEFAULTS, "updated_at": None}
    assert second.json()["is_default"] is True and second.json()["settings"]["updated_at"] is None


def test_the_answer_lists_the_choices_the_screen_draws(user_client):
    domain = user_client.get("/api/v1/me/ui-settings").json()["domain"]

    assert domain[RETENTION] == RETENTION_CHOICES
    assert domain["designer_taskbar_style"] == ["flowgate", "modern", "dock", "classic"]
    assert domain["designer_left_width"] == {"min": 200, "max": 4000}
    assert domain["designer_right_width"] == {"min": 240, "max": 4000}
    assert domain["designer_bottom_height"] == {"min": 160, "max": 4000}
    assert domain["voice_action"] == ["text", "audio"] and domain["voice_realtime"] == [False, True]


def test_reading_requires_a_signed_in_user(anon_client):
    assert anon_client.get("/api/v1/me/ui-settings").status_code == 401


def test_saving_requires_a_signed_in_user(anon_client):
    assert anon_client.patch("/api/v1/me/ui-settings", json={"designer_left_width": 300}).status_code == 401


def test_a_saved_value_is_read_back_with_its_time(user_client):
    saved = user_client.patch("/api/v1/me/ui-settings", json={RETENTION: 60, "designer_left_width": 350})

    assert saved.status_code == 200
    assert saved.json()["settings"][RETENTION] == 60 and saved.json()["is_default"] is False
    body = user_client.get("/api/v1/me/ui-settings").json()
    assert body["is_default"] is False and body["settings"]["updated_at"]
    assert body["settings"][RETENTION] == 60 and body["settings"]["designer_left_width"] == 350
    assert body["settings"]["designer_right_width"] == 300


def test_settings_belong_to_the_user_who_saved_them(user_client, client):
    user_client.patch("/api/v1/me/ui-settings", json={"designer_bottom_height": 500, RETENTION: 30,
                                                      "designer_taskbar_style": "dock", "voice_action": "audio"})

    other = client.get("/api/v1/me/ui-settings").json()
    assert other["settings"] == {**DEFAULTS, "updated_at": None} and other["is_default"] is True


def test_an_empty_patch_saves_nothing_and_keeps_the_user_on_defaults(user_client):
    response = user_client.patch("/api/v1/me/ui-settings", json={})

    assert response.status_code == 200 and response.json()["is_default"] is True
    assert settings_of(user_client) == {**DEFAULTS, "updated_at": None}


@pytest.mark.parametrize("minutes", RETENTION_CHOICES)
def test_every_listed_retention_is_saved_and_read_back(user_client, minutes):
    response = user_client.patch("/api/v1/me/ui-settings", json={RETENTION: minutes})

    assert response.status_code == 200
    assert response.json()["settings"][RETENTION] == minutes
    assert settings_of(user_client)[RETENTION] == minutes


@pytest.mark.parametrize("value, message", [
    (None, f"{RETENTION} must not be null."),
    (True, f"{RETENTION} must be an integer."),
    ("30", f"{RETENTION} must be an integer."),
    (30.0, f"{RETENTION} must be an integer."),
    (5, RETENTION_MESSAGE),
    (1441, RETENTION_MESSAGE),
    (-2, RETENTION_MESSAGE),
])
def test_a_retention_outside_the_list_is_refused_and_the_saved_one_stays(user_client, value, message):
    user_client.patch("/api/v1/me/ui-settings", json={RETENTION: 60})

    response = user_client.patch("/api/v1/me/ui-settings", json={RETENTION: value})

    assert response.status_code == 422
    assert response.json() == refusal(RETENTION, message)
    assert settings_of(user_client)[RETENTION] == 60


def test_an_unknown_field_is_refused_before_a_wrong_known_one(user_client):
    response = user_client.patch("/api/v1/me/ui-settings", json={RETENTION: 45, "retention_minutes": 30})

    assert response.status_code == 422
    assert response.json() == refusal("retention_minutes", "unknown field: retention_minutes.")
    assert settings_of(user_client)[RETENTION] == -1


@pytest.mark.parametrize("field, low, high", [
    ("designer_left_width", 200, 4000),
    ("designer_right_width", 240, 4000),
    ("designer_bottom_height", 160, 4000),
])
def test_a_dock_size_accepts_its_limits_and_refuses_beyond_them(user_client, field, low, high):
    for edge in (low, high):
        assert user_client.patch("/api/v1/me/ui-settings", json={field: edge}).status_code == 200
        assert settings_of(user_client)[field] == edge

    for value in (low - 1, high + 1):
        response = user_client.patch("/api/v1/me/ui-settings", json={field: value})
        assert response.status_code == 422
        assert response.json() == refusal(field, f"{field} must be between {low} and {high}.")
    assert settings_of(user_client)[field] == high


@pytest.mark.parametrize("value, message", [
    (None, "designer_left_width must not be null."),
    ("300", "designer_left_width must be an integer."),
    (300.5, "designer_left_width must be an integer."),
    (True, "designer_left_width must be an integer."),
])
def test_a_dock_size_of_the_wrong_type_is_refused(user_client, value, message):
    response = user_client.patch("/api/v1/me/ui-settings", json={"designer_left_width": value})

    assert response.status_code == 422
    assert response.json() == refusal("designer_left_width", message)
    assert settings_of(user_client)["designer_left_width"] == 280


def test_an_unknown_dock_field_is_refused(user_client):
    response = user_client.patch("/api/v1/me/ui-settings", json={"designer_top_height": 300})

    assert response.status_code == 422
    assert response.json() == refusal("designer_top_height", "unknown field: designer_top_height.")


def test_all_three_sizes_are_saved_together_and_a_size_not_sent_keeps_its_value(user_client):
    user_client.patch("/api/v1/me/ui-settings", json={"designer_left_width": 444, "designer_right_width": 555,
                                                      "designer_bottom_height": 222})
    user_client.patch("/api/v1/me/ui-settings", json={"designer_right_width": 600})

    body = settings_of(user_client)
    assert (body["designer_left_width"], body["designer_right_width"], body["designer_bottom_height"]) == (444, 600, 222)


def test_dragging_a_panel_does_not_count_as_choosing_a_retention(user_client):
    body = user_client.patch("/api/v1/me/ui-settings", json={"designer_bottom_height": 400}).json()

    assert body["is_default"] is True and body["settings"]["designer_bottom_height"] == 400
    assert body["settings"][RETENTION] == -1 and body["settings"]["updated_at"] is None


def test_saving_the_retention_leaves_the_sizes_alone(user_client):
    body = user_client.patch("/api/v1/me/ui-settings", json={RETENTION: 120}).json()["settings"]

    assert body[RETENTION] == 120
    assert (body["designer_left_width"], body["designer_right_width"], body["designer_bottom_height"]) == (280, 300, 320)


def test_a_retention_and_a_size_in_one_patch_are_both_kept(user_client):
    user_client.patch("/api/v1/me/ui-settings", json={RETENTION: 60, "designer_right_width": 333})

    body = settings_of(user_client)
    assert body[RETENTION] == 60 and body["designer_right_width"] == 333 and body["designer_left_width"] == 280


def test_nothing_is_saved_when_one_field_of_the_patch_is_wrong(user_client):
    user_client.patch("/api/v1/me/ui-settings", json={RETENTION: 30})

    response = user_client.patch("/api/v1/me/ui-settings", json={RETENTION: 720, "designer_left_width": 400,
                                                                 "designer_right_width": 1, "voice_action": "audio"})

    assert response.status_code == 422 and response.json()["error"]["field"] == "designer_right_width"
    body = settings_of(user_client)
    assert body[RETENTION] == 30 and body["designer_left_width"] == 280 and body["voice_action"] == "text"


@pytest.mark.parametrize("style", ["flowgate", "modern", "dock", "classic"])
def test_every_taskbar_style_is_saved_alone_and_read_back(user_client, client, style):
    before = settings_of(user_client)

    response = user_client.patch("/api/v1/me/ui-settings", json={"designer_taskbar_style": style})

    assert response.status_code == 200 and response.json()["is_default"] is True
    after = settings_of(user_client)
    assert after["designer_taskbar_style"] == style
    assert {key: value for key, value in after.items() if key != "designer_taskbar_style"} == \
        {key: value for key, value in before.items() if key != "designer_taskbar_style"}
    assert settings_of(client)["designer_taskbar_style"] == "flowgate"


def test_the_other_settings_do_not_change_the_saved_taskbar_style(user_client):
    user_client.patch("/api/v1/me/ui-settings", json={"designer_taskbar_style": "modern"})

    user_client.patch("/api/v1/me/ui-settings", json={"designer_left_width": 350})
    user_client.patch("/api/v1/me/ui-settings", json={RETENTION: 60})

    assert settings_of(user_client)["designer_taskbar_style"] == "modern"


@pytest.mark.parametrize("value", [None, "", "neon", 1, True, [], {}])
def test_a_wrong_taskbar_style_refuses_the_whole_patch(user_client, value):
    response = user_client.patch("/api/v1/me/ui-settings", json={"designer_taskbar_style": value,
                                                                 "designer_left_width": 350})

    assert response.status_code == 422
    assert response.json()["error"]["field"] == "designer_taskbar_style"
    body = settings_of(user_client)
    assert body["designer_taskbar_style"] == "flowgate" and body["designer_left_width"] == 280


def test_the_voice_action_is_saved_per_user_without_choosing_a_retention(user_client, client):
    response = user_client.patch("/api/v1/me/ui-settings", json={"voice_action": "audio", "voice_realtime": False})

    assert response.status_code == 200 and response.json()["is_default"] is True
    assert settings_of(user_client)["voice_action"] == "audio"
    assert settings_of(client)["voice_action"] == "text"


@pytest.mark.parametrize("field, value", [
    ("voice_action", "video"),
    ("voice_action", 1),
    ("voice_realtime", "yes"),
    ("voice_realtime", 1),
    ("voice_service", "bad name"),
    ("voice_model", "a/b"),
    ("voice_model", 7),
])
def test_a_wrong_voice_choice_is_refused_and_nothing_is_saved(user_client, field, value):
    response = user_client.patch("/api/v1/me/ui-settings", json={"voice_action": "audio", field: value})

    assert response.status_code == 422
    assert response.json() == refusal(field, f"Invalid {field} value.")
    assert settings_of(user_client)["voice_action"] == "text"
