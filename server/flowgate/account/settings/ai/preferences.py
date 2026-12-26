"""Personal choices, validated before any field is written."""
from flowgate.ai.providers.repository import user_ai_preferences as repo
from flowgate.account.settings.ai import (
    title_provider as ai_title_provider,
    service as ai_settings_service,
)
from flowgate.ai.providers import execution_policy as policy


class InvalidPreference(ValueError):
    def __init__(self, code, **extra):
        self.detail = {"code": code, **extra}
        super().__init__(code)


def payload(user_id):
    saved = repo.get(user_id)
    title = ai_title_provider.unless_deleted(saved["title_provider"], "auto")
    default = policy.get_repeat_count_max()
    own = saved["repeat_count_max"]
    # The user preference applies as saved (1..30); the stored system value is only the default.
    return {"title_provider": title,
            "title_provider_effective": ai_title_provider.value() if title == "auto" else title,
            "repeat_count_max": own,
            "repeat_count_max_effective": own if policy.valid_user_repeat_count_max(own) else default,
            "repeat_count_default": default, "repeat_count_min": policy.REPEAT_COUNT_MIN_MAX,
            "repeat_count_hard_max": policy.REPEAT_COUNT_HARD_MAX}


def patch(user_id, values):
    if "title_provider" in values:
        title = values["title_provider"]
        if (not isinstance(title, str) or not title or title != title.strip()
                or (title not in {"auto", "off", "executor"}
                    and ai_settings_service.selectable_provider(None, title, user_id) is None)):
            raise InvalidPreference("invalid_title_provider")
    if "repeat_count_max" in values:
        own = values["repeat_count_max"]
        if own is not None and not policy.valid_user_repeat_count_max(own):
            raise InvalidPreference("repeat_count_out_of_range", max=policy.REPEAT_COUNT_HARD_MAX)
    repo.patch(user_id, values)
    return payload(user_id)
