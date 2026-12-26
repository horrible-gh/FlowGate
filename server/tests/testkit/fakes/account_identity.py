"""Stand-ins for the account/identity tests: password hash cost, wall clock, host sign-in (PAM), the database ping and
the token revoke write.

Every swap of a server module attribute lives here (test folders only request the fixtures); the folder's
conftest.py re-exports them.
"""
from __future__ import annotations

import platform
from datetime import datetime, timedelta, timezone

import pytest


# ── password hashes: the cheapest bcrypt cost ────────────────────────────────

@pytest.fixture
def fast_password_hashes(monkeypatch):
    """Passwords and recovery codes are hashed with bcrypt's lowest cost.

    The default cost makes every user creation, sign-in and set-up take a noticeable fraction of a second and
    a whole file would not fit its time limit. What a hash proves does not depend on the cost; hashes that were
    made with another cost still verify.
    """
    from passlib.context import CryptContext

    from flowgate.account.identity.auth import backup_codes, password

    monkeypatch.setattr(password, "_ctx", CryptContext(
        schemes=["bcrypt", "pbkdf2_sha256"], deprecated=["pbkdf2_sha256"], bcrypt__rounds=4))
    monkeypatch.setattr(backup_codes, "_ctx", CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=4))


# ── wall clock of the sign-in lock and of the invitation ─────────────────────

class WallClock:
    """The time the sign-in lock and the invitation lifetime are measured with; the test moves it by hand."""

    def __init__(self):
        self._now = datetime.now(timezone.utc)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float = 0.0, **delta) -> datetime:
        """Move time forward: ``advance(299)``, ``advance(minutes=6)``, ``advance(days=7)``."""
        self._now = self._now + timedelta(seconds=seconds, **delta)
        return self._now


@pytest.fixture
def wall_clock(monkeypatch):
    """A ``WallClock`` behind the lock of failed sign-ins and the 7-day invitation link."""
    from flowgate.account.identity.auth import routes
    from flowgate.account.identity.users import system_users

    clock = WallClock()
    monkeypatch.setattr(routes, "_now_utc", clock.now)
    monkeypatch.setattr(system_users, "_now", clock.now)
    return clock


# ── host sign-in: a PAM backend that knows a few accounts ────────────────────

class FakePam:
    """The PAM backend of ``os_auth``: ``accept(name, password)`` registers a host account.

    ``fail_with(code)`` makes the next refusals carry a PAM service error (codes 1 to 4 mean that the host
    could not decide, which the server reports as "unavailable" instead of a wrong password).
    """

    def __init__(self):
        self.accounts: dict[str, str] = {}
        self.calls: list[str] = []
        self.code = 0
        self._service_code = None

    def accept(self, name: str, password: str) -> "FakePam":
        self.accounts[name] = password
        return self

    def fail_with(self, code: int) -> "FakePam":
        self._service_code = code
        return self

    def authenticate(self, name, password, service=None, resetcreds=None):
        self.calls.append(name)
        accepted = self.accounts.get(name) == password
        self.code = 0 if accepted or self._service_code is None else self._service_code
        return accepted

    def pam_acct_mgmt(self, *args, **kwargs):
        return 0


@pytest.fixture
def os_host(monkeypatch):
    """A ``FakePam`` as the host's sign-in: OS sign-in is available and answers for the accounts it was given."""
    from flowgate.account.identity.auth import os_auth

    if platform.system() != "Linux":
        pytest.skip("the stand-in replaces the Linux PAM backend")
    host = FakePam()
    monkeypatch.setattr(os_auth, "_backend", lambda: host)
    return host


# ── another administrator who is a moment faster ─────────────────────────────

@pytest.fixture
def user_made_meanwhile(store, monkeypatch):
    """``user_made_meanwhile(username=..., email=...)``: the next request that changes users finds this user made by
    somebody else by the time it holds the access lock."""
    from flowgate.account.identity.users import system_users
    from testkit import seed

    lock_access, waiting = system_users._lock_access, []

    def lock():
        lock_access()
        while waiting:
            seed.users.create_user(**waiting.pop())

    monkeypatch.setattr(system_users, "_lock_access", lock)
    return lambda **fields: waiting.append(fields)


# ── database ping of the connection check ────────────────────────────────────

@pytest.fixture
def database_ping_fails(store, monkeypatch):
    """The ``SELECT 1`` that ``/auth/connection-check`` sends fails; every other statement still runs."""
    from flowgate.infra.db.connection import get_store

    store = get_store()
    original = store._fetch_one

    def fetch_one(sql, *args, **kwargs):
        if str(sql).strip() == "SELECT 1 AS ok":
            raise RuntimeError("simulated database outage")
        return original(sql, *args, **kwargs)

    monkeypatch.setattr(store, "_fetch_one", fetch_one)


@pytest.fixture
def token_revoke_fails(store, monkeypatch):
    """The ``UPDATE tokens SET revoked_at`` that revokes a token fails; every other statement still runs."""
    from flowgate.infra.db.connection import get_store

    store = get_store()
    original = store._execute

    def execute(sql, *args, **kwargs):
        if str(sql).strip().startswith("UPDATE tokens SET revoked_at"):
            raise RuntimeError("simulated database outage")
        return original(sql, *args, **kwargs)

    monkeypatch.setattr(store, "_execute", execute)


@pytest.fixture
def no_os_host(monkeypatch):
    """The host has no sign-in backend (no PAM service, no Windows logon): OS sign-in is unavailable."""
    from flowgate.account.identity.auth import os_auth

    def backend():
        raise os_auth.Unavailable()

    monkeypatch.setattr(os_auth, "_backend", backend)


@pytest.fixture
def token_clock(monkeypatch):
    """A ``WallClock`` behind the lifetime of worker tokens (24 hours from issue)."""
    from datetime import datetime

    from flowgate.account.identity.tokens import service

    clock = WallClock()

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            moment = clock.now()
            return moment if tz is None else moment.astimezone(tz)

    monkeypatch.setattr(service, "datetime", Frozen)
    return clock
