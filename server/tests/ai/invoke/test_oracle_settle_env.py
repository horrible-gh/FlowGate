"""``FLOWGATE_ORACLE_SETTLE_SEC``: the wait before judging, read once when the engine is imported.

The e2e server sets "0" (its fake CLI registers the result before it exits). Anything that is not a
finite number keeps the default 3 seconds: "nan", "inf" and "1e309" parse as floats, but
``time.sleep`` refuses them and the judge would never run.
"""
import math

import pytest

from flowgate.ai.invoke.engine import runtime


@pytest.mark.parametrize("raw, seconds", [
    ("0", 0.0),
    ("2.5", 2.5),
    (" 1 ", 1.0),
    ("-1", 0.0),
    ("-inf", 3),
    ("nan", 3),
    ("inf", 3),
    ("Infinity", 3),
    ("1e309", 3),
    ("abc", 3),
    ("", 3),
    ("   ", 3),
    (None, 3),
])
def test_settle_wait_is_a_finite_non_negative_number_or_the_default(raw, seconds):
    value = runtime._oracle_settle_sec(raw)

    assert value == seconds
    assert math.isfinite(value) and value >= 0  # what the judge's time.sleep accepts
