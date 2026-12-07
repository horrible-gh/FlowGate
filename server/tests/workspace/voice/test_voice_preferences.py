"""A user's voice choices: preferences.valid, resolve and save."""
import pytest

from flowgate.account.settings.ui.service import UiSettingsError
from flowgate.workspace.voice import preferences
from testkit import seed

DEFAULTS = {"voice_action": "text", "voice_service": "", "voice_model": "", "voice_realtime": False}
TINY = {"voice_service": "fake-whisper", "voice_model": "tiny"}


@pytest.fixture
def user_id(store):
    return seed.users.create_user()["user_id"]


def test_resolve_without_a_user_gives_the_defaults(store):
    assert preferences.resolve(None) == DEFAULTS
    assert preferences.resolve("") == DEFAULTS


def test_resolve_for_a_user_with_no_saved_choice_gives_the_defaults(user_id):
    assert preferences.resolve(user_id) == DEFAULTS


def test_saved_choices_are_read_back(user_id):
    preferences.save(user_id, {"voice_action": "audio"})

    assert preferences.resolve(user_id) == {**DEFAULTS, "voice_action": "audio"}


def test_saving_part_of_the_choices_keeps_the_others(user_id, voice):
    voice.mark_installed("fake-whisper", "tiny")
    preferences.save(user_id, {"voice_action": "audio"})

    preferences.save(user_id, TINY)

    assert preferences.resolve(user_id) == {**DEFAULTS, **TINY, "voice_action": "audio"}


@pytest.mark.parametrize("key, value, expected", [
    ("voice_action", "text", True), ("voice_action", "audio", True), ("voice_action", "video", False),
    ("voice_action", 1, False), ("voice_realtime", True, True), ("voice_realtime", 1, False),
    ("voice_realtime", "true", False), ("voice_service", "", True), ("voice_service", "fake-whisper", True),
    ("voice_model", "a.b-c_d", True), ("voice_service", "a b", False), ("voice_service", "x" * 101, False),
    ("voice_model", None, False),
])
def test_valid_accepts_only_well_formed_values(key, value, expected):
    assert preferences.valid(key, value) is expected


def test_saving_nothing_or_for_nobody_changes_nothing(user_id):
    preferences.save(user_id, {})
    preferences.save(None, {"voice_action": "audio"})

    assert preferences.resolve(user_id) == DEFAULTS


def test_a_stored_value_that_is_no_longer_valid_falls_back_to_its_default(user_id):
    preferences.save(user_id, {"voice_action": "bogus"})

    assert preferences.resolve(user_id) == DEFAULTS


def test_choosing_a_model_that_is_not_installed_is_rejected(user_id, voice):
    with pytest.raises(UiSettingsError):
        preferences.save(user_id, TINY)

    assert preferences.resolve(user_id) == DEFAULTS


def test_choosing_a_service_without_a_model_is_rejected(user_id, voice):
    with pytest.raises(UiSettingsError):
        preferences.save(user_id, {"voice_service": "fake-whisper"})


def test_clearing_both_choices_is_valid_before_the_first_install(user_id, voice):
    preferences.save(user_id, {"voice_service": "", "voice_model": ""})

    assert preferences.resolve(user_id) == DEFAULTS


def test_realtime_with_a_model_that_cannot_stream_is_rejected(user_id, voice):
    voice.mark_installed("fake-whisper", "base")

    with pytest.raises(UiSettingsError):
        preferences.save(user_id, {"voice_service": "fake-whisper", "voice_model": "base", "voice_realtime": True})

    assert preferences.resolve(user_id)["voice_realtime"] is False


def test_realtime_is_checked_against_the_default_model_when_no_choice_is_named(user_id, voice):
    voice.ready("fake-whisper", "base")
    with pytest.raises(UiSettingsError):
        preferences.save(user_id, {"voice_realtime": True})

    voice.ready("sherpa-onnx", "stream-ko")
    preferences.save(user_id, {"voice_realtime": True})

    assert preferences.resolve(user_id)["voice_realtime"] is True


def test_a_choice_survives_the_removal_of_its_model(user_id, client, voice):
    voice.mark_installed("fake-whisper", "tiny")
    preferences.save(user_id, TINY)

    response = client.delete("/api/v1/voice/services/fake-whisper/models/tiny")

    assert response.status_code == 200
    assert preferences.resolve(user_id) == {**DEFAULTS, **TINY}


def test_one_users_choices_are_invisible_to_another_user(user_id):
    other = seed.users.create_user()["user_id"]

    preferences.save(user_id, {"voice_action": "audio"})

    assert preferences.resolve(user_id)["voice_action"] == "audio"
    assert preferences.resolve(other) == DEFAULTS
