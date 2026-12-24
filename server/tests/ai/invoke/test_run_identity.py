"""Run numbers: one counter per UTC day, its limit, its activation, and the statements MySQL/MariaDB receive for it."""
import re
from datetime import datetime, timezone

import pytest

from flowgate.ai.invoke.repository import ai_run_identity
from testkit.fakes import infra_db

DAY = datetime(2026, 1, 5, 12, tzinfo=timezone.utc)
NEXT_DAY = datetime(2026, 1, 6, 12, tzinfo=timezone.utc)


@pytest.fixture(params=["own rules", "mysql rules"])
def sent(request, store):
    """Every test runs on the database's own path and on the MySQL path; the list is empty on the first."""
    if request.param == "own rules":
        yield []
        return
    with infra_db.mysql_rules(store) as statements:
        yield statements


@pytest.fixture
def activate_from(tmp_path):
    """``activate_from(serial)``: activate the counter with a scratch folder of the run ``serial`` of ``DAY``."""
    def activate(serial):
        root = tmp_path / f"scratch-{serial}"
        (root / f"aiv2_20260105_{serial:06d}").mkdir(parents=True)
        return ai_run_identity.initialize(scratch_roots=[root])
    return activate


def test_numbers_count_up_within_their_day(sent):
    assert [ai_run_identity.allocate(at=at) for at in (DAY, DAY, NEXT_DAY, DAY)] == [
        "aiv2_20260105_000001", "aiv2_20260105_000002", "aiv2_20260106_000001", "aiv2_20260105_000003"]


def test_activation_only_raises_the_counter(sent, activate_from):
    numbers = []
    for recorded in (5, 3, 10):
        activate_from(recorded)
        numbers.append(ai_run_identity.allocate(at=DAY)[-6:])

    assert numbers == ["000006", "000007", "000011"]


def test_a_day_without_a_number_left_is_refused_and_keeps_its_counter(sent, activate_from):
    activate_from(999998)

    assert ai_run_identity.allocate(at=DAY) == "aiv2_20260105_999999"
    for _attempt in range(2):
        with pytest.raises(RuntimeError, match="ai_run_id_exhausted"):
            ai_run_identity.allocate(at=DAY)
    assert ai_run_identity.allocate(at=NEXT_DAY) == "aiv2_20260106_000001"


def test_mysql_gets_the_day_column_quoted(store, activate_from):
    with infra_db.mysql_rules(store) as statements:
        activate_from(5)
        ai_run_identity.allocate(at=DAY)

    named = [text for text in statements if "utc_date" in text]
    assert len(named) >= 4 and not [text for text in named if re.search(r"(?<!`)utc_date|utc_date(?!`)", text)]
