from fastapi import HTTPException

from flowgate.infra.db import resilience


class OperationalError(Exception):
    pass


class PoolTimeoutError(Exception):
    pass


class IntegrityError(Exception):
    pass


def test_driver_availability_errors_are_unavailable():
    assert resilience.unavailable(OperationalError("down")) is True
    assert resilience.unavailable(PoolTimeoutError("busy")) is True


def test_other_errors_are_not_unavailable():
    assert resilience.unavailable(IntegrityError("dup")) is False
    assert resilience.unavailable(ValueError("bad")) is False
    assert resilience.unavailable(None) is False


def test_wrapped_availability_error_is_found_through_the_cause():
    try:
        try:
            raise OperationalError("down")
        except OperationalError as inner:
            raise RuntimeError("wrapper") from inner
    except RuntimeError as outer:
        assert resilience.unavailable(outer) is True


def test_auth_unavailable_answers_503_with_retry_after():
    error = resilience.auth_unavailable(OperationalError("down"))
    assert isinstance(error, HTTPException)
    assert error.status_code == 503
    assert error.headers == {"Retry-After": "1"}


def test_checkout_validation_ignores_a_backend_of_another_kind():
    class OtherBackend:
        pass

    backend = OtherBackend()
    resilience.install_checkout_validation(backend)
    assert not hasattr(backend, "_flowgate_validated")
