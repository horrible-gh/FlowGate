import base64

import pytest

from config import settings
from flowgate.infra.git import credentials

KEY = base64.b64encode(bytes(range(32))).decode()
OTHER_KEY = base64.b64encode(bytes(range(32, 64))).decode()


@pytest.fixture
def configured_key(monkeypatch):
    monkeypatch.setenv(credentials.SECRET_ENV_KEY, KEY)
    monkeypatch.delenv(credentials.SECRET_ENV_KEY_PREV, raising=False)


def test_secret_round_trips_and_is_not_readable_in_storage(configured_key):
    stored = credentials.encrypt_secret("ghp_secret_token")
    assert "ghp_secret_token" not in stored
    assert credentials.decrypt_secret(stored) == "ghp_secret_token"


def test_same_secret_gives_a_different_ciphertext_each_time(configured_key):
    assert credentials.encrypt_secret("abc") != credentials.encrypt_secret("abc")


def test_changed_key_makes_the_secret_unreadable(configured_key, monkeypatch):
    stored = credentials.encrypt_secret("abc")
    monkeypatch.setenv(credentials.SECRET_ENV_KEY, OTHER_KEY)
    with pytest.raises(credentials.GitServiceError) as unreadable:
        credentials.decrypt_secret(stored)
    assert (unreadable.value.status, unreadable.value.code) == (500, "git_secret_unreadable")


def test_previous_key_reads_the_secret_after_rotation(configured_key, monkeypatch):
    stored = credentials.encrypt_secret("abc")
    monkeypatch.setenv(credentials.SECRET_ENV_KEY, OTHER_KEY)
    monkeypatch.setenv(credentials.SECRET_ENV_KEY_PREV, KEY)
    assert credentials.decrypt_secret(stored) == "abc"


def test_tampered_secret_is_unreadable(configured_key):
    raw = bytearray(base64.b64decode(credentials.encrypt_secret("abc")))
    raw[13] ^= 0x01
    with pytest.raises(credentials.GitServiceError) as unreadable:
        credentials.decrypt_secret(base64.b64encode(bytes(raw)).decode())
    assert unreadable.value.code == "git_secret_unreadable"


@pytest.mark.skipif(bool(getattr(settings, credentials.SECRET_ENV_KEY, None)),
                    reason="the host settings already carry a key, so no key file is generated")
def test_missing_key_is_generated_into_the_storage_folder(storage_root, monkeypatch):
    monkeypatch.delenv(credentials.SECRET_ENV_KEY, raising=False)
    stored = credentials.encrypt_secret("abc")
    assert (storage_root / ".flowgate-git-key").is_file()
    assert credentials.decrypt_secret(stored) == "abc"


@pytest.mark.parametrize("plain, expected", [
    (None, None),
    ("", "********"),
    ("12345678", "********"),
    ("123456789", "1234************6789"),
    ("ghp_abcdefghijklmnop", "ghp_************mnop"),
])
def test_secret_is_masked_for_display(plain, expected):
    assert credentials.mask_secret(plain) == expected


def test_service_error_carries_the_public_fields():
    error = credentials.GitServiceError(409, "git_conflict", "Conflict", {"files": ["a"]},
                                        params={"count": 2}, diagnostic="raw stderr")
    assert (error.status, error.code, error.message) == (409, "git_conflict", "Conflict")
    assert error.details == {"files": ["a"]} and error.params == {"count": 2}
    assert error.diagnostic == "raw stderr"
    assert str(error) == "git_conflict: Conflict"


def test_service_error_keeps_only_plain_params():
    params = {"text": "x", "flag": True, "count": 3, "ratio": 0.5, "names": ["a", "b"], "tuple": ("c",),
              "none": None, "nested": {"k": "v"}, "nan": float("nan"), "inf": float("inf"), "numbers": [1, 2]}
    error = credentials.GitServiceError(400, "c", "m", params=params)
    assert error.params == {"text": "x", "flag": True, "count": 3, "ratio": 0.5, "names": ["a", "b"], "tuple": ["c"]}


def test_service_error_copies_its_details_and_defaults_the_rest():
    details = {"files": ["a"]}
    error = credentials.GitServiceError(400, "c", "m", details)
    details["files"].append("b")
    assert error.details == {"files": ["a"]}
    bare = credentials.GitServiceError(400, "c", "m", details="not a dict", diagnostic=5)
    assert bare.details == {} and bare.params == {} and bare.diagnostic is None


def test_envelope_lists_params_and_details_only_when_present():
    bare = credentials.GitServiceError(400, "git_bad", "Bad")
    assert credentials.git_error_envelope(bare) == {"ok": False, "error": {"code": "git_bad", "message": "Bad"}}
    full = credentials.GitServiceError(400, "git_bad", "Bad", {"stage": "push"}, params={"n": 1})
    assert credentials.git_error_envelope(full) == {
        "ok": False, "error": {"code": "git_bad", "message": "Bad", "params": {"n": 1}, "details": {"stage": "push"}}}
