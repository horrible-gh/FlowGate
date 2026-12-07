"""How long a worker token works: it is valid for a day after it was issued and refused after that."""
import pytest
from fastapi import HTTPException

from flowgate.account.identity.tokens import service as token_service
from testkit import seed

EXPIRED = "Token has expired. Please inform the user of the copied message result."
# Hours after the issue -> whether the token still verifies.
AGES = [
    pytest.param(0, True, id="at-once"),
    pytest.param(23, True, id="one-hour-before-the-end"),
    pytest.param(25, False, id="one-hour-after-the-end"),
    pytest.param(24 * 30, False, id="a-month-later"),
]


@pytest.mark.parametrize("hours,valid", AGES)
def test_a_token_is_valid_for_its_lifetime_only(document, admin_user, token_clock, hours, valid):
    issued = seed.tokens.issue_worker_token(document, admin_user)
    token_clock.advance(hours * 3600)

    if valid:
        assert token_service.verify(issued["raw_token"])["token_id"] == issued["token_id"]
    else:
        with pytest.raises(HTTPException) as refused:
            token_service.verify(issued["raw_token"])
        assert refused.value.status_code == 401 and refused.value.detail == EXPIRED


def test_the_lifetime_is_a_day(document, admin_user, token_clock):
    issued = seed.tokens.issue_worker_token(document, admin_user)

    record = token_service.verify(issued["raw_token"])

    assert token_service.TOKEN_TTL_HOURS == 24
    assert record["expires_at"] == issued["expires_at"]
