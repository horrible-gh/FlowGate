"""System-wide title provider policy; never a member of an AI group."""
from flowgate.account.settings.repository import system_settings
from flowgate.ai.providers.repository import ai_providers
from flowgate.account.settings.ai import service as ai_settings_service

KEY = ai_providers.SYSTEM_TITLE_KEY
BUILT_IN = frozenset({"auto", "off", "executor"})


def default_provider():
    # With no administrator value, titles are written by the AI that replied ("executor").
    return "executor"


def unless_deleted(choice, fallback):
    """A saved choice as it stands, or ``fallback`` when it names an AI that was deleted (one switched off stays)."""
    return choice if choice in BUILT_IN or ai_providers.get_public_row(choice) else fallback


def value():
    stored = system_settings.get(KEY)
    return unless_deleted(stored["setting_value"], default_provider()) if stored else default_provider()


def row():
    return {"setting_key": KEY, "setting_value": value(), "value_type": "string",
            "description": "AI used for automatic titles", "updated_at": "", "updated_by": None}


def validate(value):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("ai_title_provider must be off, executor or an enabled provider id")
    if value in {"off", "executor"}:
        return
    provider = ai_providers.get_public_row(value)
    if not provider or not provider.get("enabled"):
        raise ValueError("ai_title_provider must be off, executor or an enabled provider id")


def selected(executor, user_id=None):
    from flowgate.ai.providers.repository import user_ai_preferences
    personal = unless_deleted(user_ai_preferences.get(user_id)["title_provider"], "auto") if user_id else "auto"
    setting = value() if personal == "auto" else personal
    return None if setting == "off" else executor if setting == "executor" else setting
