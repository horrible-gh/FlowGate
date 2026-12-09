"""The finished-card retention setting read from storage: a value already *sitting* in storage is repaired on the
way out and the call proceeds, while a value *arriving* in a save is refused with the live domain.

A setting must never be able to stop finished cards from working. The trap the parametrized cases exist for:
``-1`` is a member of the domain, not a lower bound; a range clamp turns "never expires" into 30 minutes.
"""
import pytest

from flowgate.account.settings.ui import service as uss

FIELD = uss.RETENTION_FIELD


def test_unknown_user_is_treated_like_someone_who_never_saved(memory_ui_settings):
    assert uss.resolve_ui_settings(None) == (uss.defaults(), True)


@pytest.mark.parametrize("stored", [None, True, False, "30", "abc", 45, -2, -60, 0.5, 100_000])
def test_values_outside_the_domain_read_back_as_the_default(memory_ui_settings, stored):
    memory_ui_settings.row = {"user_id": "u1", FIELD: stored, "created_at": "x", "updated_at": "t"}
    settings, is_default = uss.resolve_ui_settings("u1")
    assert settings[FIELD] == -1
    # Still "saved": the row exists, it just holds something unusable.
    assert is_default is False


def test_reading_never_writes(memory_ui_settings):
    memory_ui_settings.row = {"user_id": "u1", FIELD: -2, "created_at": "x", "updated_at": "t"}
    uss.resolve_ui_settings("u1")
    # A repair written back would erase the value that explains the problem.
    assert memory_ui_settings.writes == []
    assert memory_ui_settings.row[FIELD] == -2


def test_a_repaired_value_shows_up_immediately(memory_ui_settings):
    # The response is re-read, not echoed: whatever the table now holds is what the
    # screen sees, even when the server had to substitute the default.
    memory_ui_settings.row = {"user_id": "u1", FIELD: 45, "created_at": "x", "updated_at": "t"}
    body = uss.settings_response("u1")
    assert body["settings"][FIELD] == -1


def test_an_unreachable_store_answers_defaults_instead_of_failing(unreachable_ui_settings):
    assert uss.resolve_ui_settings_safe("u1") == uss.defaults()
    body = uss.settings_response_safe("u1")
    assert body["ok"] is True
    assert body["settings"][FIELD] == -1
    assert body["domain"][FIELD] == list(uss.RETENTION_DOMAIN_MINUTES)


def test_a_broken_store_does_not_take_the_get_down(unreachable_ui_settings, user_client):
    response = user_client.get("/api/v1/me/ui-settings")
    assert response.status_code == 200
    assert response.json()["settings"][FIELD] == -1


def test_the_message_quotes_the_live_domain(memory_ui_settings):
    with pytest.raises(uss.UiSettingsError) as exc:
        uss.validate_patch({FIELD: 45})
    for value in uss.RETENTION_DOMAIN_MINUTES:
        assert str(value) in exc.value.message
