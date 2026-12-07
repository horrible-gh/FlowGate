"""routers/login/auth.py: the bearer token check of the login package."""
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import HTTPException

from config import settings
from routers.login import auth


def make_token(**claims) -> str:
    payload = {"sub": "user-1", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
    payload.update(claims)
    payload = {key: value for key, value in payload.items() if value is not None}
    return jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")


def refused(token: str) -> HTTPException:
    with pytest.raises(HTTPException) as caught:
        auth.verify_token(token)
    return caught.value


def test_valid_token_gives_the_user_id():
    assert auth.verify_token(make_token()) == "user-1"


def test_expired_token_is_401():
    error = refused(make_token(exp=datetime.now(timezone.utc) - timedelta(minutes=1)))

    assert error.status_code == 401
    assert error.detail == "Token has expired"


def test_token_without_a_subject_is_401():
    error = refused(make_token(sub=None))

    assert error.status_code == 401
    assert error.detail == "Invalid authentication credentials"
    assert error.headers == {"WWW-Authenticate": "Bearer"}


def test_token_without_an_expiry_is_401():
    token = jwt.encode({"sub": "user-1"}, settings.SECRET_KEY, algorithm="HS256")

    assert refused(token).status_code == 401


def test_token_waiting_for_the_second_factor_is_401():
    error = refused(make_token(totp_pending=True))

    assert error.status_code == 401
    assert error.detail == "2FA verification required"


def test_token_signed_with_another_key_is_401():
    token = jwt.encode({"sub": "user-1", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                       "another-key-of-at-least-32-bytes-long", algorithm="HS256")

    assert refused(token).detail == "Invalid authentication credentials"


@pytest.mark.parametrize("token", ["", "not-a-token", "a.b.c"])
def test_text_that_is_no_token_is_401(token):
    assert refused(token).status_code == 401


def test_logged_out_token_is_refused_even_before_its_expiry():
    token = make_token(sub="user-logged-out")
    assert auth.is_token_blacklisted(token) is False

    auth.token_blacklist.add(token)

    assert auth.is_token_blacklisted(token) is True
    assert refused(token).detail == "Token has been logged out"
