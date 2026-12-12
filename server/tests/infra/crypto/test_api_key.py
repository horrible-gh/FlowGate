import base64
import os
import stat

import pytest

from config import settings
from flowgate.infra.crypto import api_key

KEY = base64.b64encode(bytes(range(32))).decode()
OTHER_KEY = base64.b64encode(bytes(range(32, 64))).decode()


@pytest.fixture
def configured_key(monkeypatch):
    monkeypatch.setenv(api_key.KEY_ENV, KEY)
    monkeypatch.delenv(api_key.KEY_PREV_ENV, raising=False)


def test_encrypted_value_round_trips(configured_key):
    stored = api_key.encrypt_api_key("sk-secret-123")
    assert stored.startswith(api_key.ENC_PREFIX)
    assert "sk-secret-123" not in stored
    assert api_key.decrypt_api_key(stored) == "sk-secret-123"


def test_unicode_value_round_trips(configured_key):
    assert api_key.decrypt_api_key(api_key.encrypt_api_key("키-🔑")) == "키-🔑"


def test_same_plaintext_gives_different_ciphertext(configured_key):
    assert api_key.encrypt_api_key("abc") != api_key.encrypt_api_key("abc")


@pytest.mark.parametrize("value", [None, ""])
def test_absent_value_passes_through(configured_key, value):
    assert api_key.encrypt_api_key(value) == value
    assert api_key.decrypt_api_key(value) == value


def test_already_encrypted_value_is_not_wrapped_again(configured_key):
    stored = api_key.encrypt_api_key("abc")
    assert api_key.encrypt_api_key(stored) == stored


def test_legacy_plaintext_is_read_as_it_is(configured_key):
    assert api_key.is_encrypted("sk-plain") is False
    assert api_key.decrypt_api_key("sk-plain") == "sk-plain"


def test_is_encrypted_tells_prefixed_value_apart(configured_key):
    assert api_key.is_encrypted(api_key.encrypt_api_key("abc")) is True
    assert api_key.is_encrypted(None) is False
    assert api_key.is_encrypted(5) is False


def test_tampered_ciphertext_is_refused(configured_key):
    raw = bytearray(base64.b64decode(api_key.encrypt_api_key("abc")[len(api_key.ENC_PREFIX):]))
    raw[13] ^= 0x01
    tampered = api_key.ENC_PREFIX + base64.b64encode(bytes(raw)).decode()
    with pytest.raises(api_key.ApiKeyCryptoError, match="cannot be decrypted"):
        api_key.decrypt_api_key(tampered)


def test_truncated_ciphertext_is_refused(configured_key):
    short = api_key.ENC_PREFIX + base64.b64encode(b"short").decode()
    with pytest.raises(api_key.ApiKeyCryptoError, match="truncated"):
        api_key.decrypt_api_key(short)


def test_unreadable_ciphertext_is_refused(configured_key):
    with pytest.raises(api_key.ApiKeyCryptoError, match="not readable"):
        api_key.decrypt_api_key(api_key.ENC_PREFIX + "A")


def test_changed_key_is_refused_and_not_read_as_plaintext(configured_key, monkeypatch):
    stored = api_key.encrypt_api_key("abc")
    monkeypatch.setenv(api_key.KEY_ENV, OTHER_KEY)
    with pytest.raises(api_key.ApiKeyCryptoError, match="cannot be decrypted"):
        api_key.decrypt_api_key(stored)


def test_previous_key_decrypts_after_rotation(configured_key, monkeypatch):
    stored = api_key.encrypt_api_key("abc")
    monkeypatch.setenv(api_key.KEY_ENV, OTHER_KEY)
    monkeypatch.setenv(api_key.KEY_PREV_ENV, KEY)
    assert api_key.decrypt_api_key(stored) == "abc"


@pytest.mark.parametrize("bad", ["***not-base64***", base64.b64encode(b"too short").decode()])
def test_invalid_key_setting_is_refused(monkeypatch, bad):
    monkeypatch.setenv(api_key.KEY_ENV, bad)
    with pytest.raises(api_key.ApiKeyCryptoError, match=api_key.KEY_ENV):
        api_key.encrypt_api_key("abc")


needs_no_settings_key = pytest.mark.skipif(
    bool(getattr(settings, api_key.KEY_ENV, None)),
    reason="the host settings already carry a key, so no key file is generated",
)


@needs_no_settings_key
def test_missing_key_is_generated_into_the_storage_folder(storage_root, monkeypatch):
    monkeypatch.delenv(api_key.KEY_ENV, raising=False)
    stored = api_key.encrypt_api_key("abc")
    key_file = storage_root / api_key.KEY_FILE_NAME
    assert key_file.is_file()
    assert len(base64.b64decode(key_file.read_text(encoding="ascii"))) == 32
    if os.name != "nt":
        assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    assert api_key.decrypt_api_key(stored) == "abc"


@needs_no_settings_key
def test_generated_key_is_reused_by_the_next_encryption(storage_root, monkeypatch):
    monkeypatch.delenv(api_key.KEY_ENV, raising=False)
    first = api_key.encrypt_api_key("one")
    key_file = storage_root / api_key.KEY_FILE_NAME
    content = key_file.read_text(encoding="ascii")
    second = api_key.encrypt_api_key("two")
    assert key_file.read_text(encoding="ascii") == content
    assert api_key.decrypt_api_key(first) == "one" and api_key.decrypt_api_key(second) == "two"
