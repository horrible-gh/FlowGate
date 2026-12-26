"""The stand-ins of the seen API base tests: a server restart that forgot every base, a counter of the writes of the
Agent's seen base, the person's request origin kept in the settings and the operator's own base."""
import pytest

from flowgate.account.settings.repository import system_settings
from flowgate.account.settings.system import operator_base


@pytest.fixture(autouse=True)
def restarted(monkeypatch):
    """No FLOWGATE_OPERATOR_API_BASE and no remembered person's base: what a card start sees after a restart."""
    monkeypatch.setattr(operator_base._settings(), "FLOWGATE_OPERATOR_API_BASE", None, raising=False)
    operator_base._reset_for_tests()
    yield
    operator_base._reset_for_tests()


def count_seen_base_writes(monkeypatch, service):
    """The SQL of every write of the seen API base that ``service`` makes, in order."""
    writes = []
    execute = service.s._execute

    def counted(sql, *args, **kwargs):
        if "SET seen_api_base" in str(sql):
            writes.append(sql)
        return execute(sql, *args, **kwargs)

    monkeypatch.setattr(service.s, "_execute", counted)
    return writes


def person_address_stored(monkeypatch, user_id, base):
    """The person's request origin kept as e0ea1dc keeps it (``system_settings`` ``operator_base_seen_<user>``),
    which ``operator_base.remembered`` answers after a restart."""
    key = getattr(operator_base, "SEEN_KEY_PREFIX", "operator_base_seen_") + user_id
    system_settings.set_value(key, base, "string")
    if hasattr(operator_base, "use_store_in_tests"):
        monkeypatch.setattr(operator_base, "_tests_use_store", True)
    else:                                                   # a tree without e0ea1dc: read the row the same way
        in_memory = operator_base.remembered
        monkeypatch.setattr(operator_base, "remembered",
                            lambda uid: in_memory(uid) or (system_settings.get_value(key) if uid == user_id else None))


def operator_base_is(monkeypatch, base):
    """The operator set FLOWGATE_OPERATOR_API_BASE to ``base``."""
    monkeypatch.setattr(operator_base._settings(), "FLOWGATE_OPERATOR_API_BASE", base, raising=False)
