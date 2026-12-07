from datetime import date
from types import SimpleNamespace

import pytest

from flowgate.infra.process import command_limits as limits
from flowgate.infra.process import memory_limit

GIB = 1024 ** 3


def test_every_line_has_limits_that_can_run_a_command(store):
    for line in limits.LINES:
        current = limits.limits(line)
        assert current.line == line
        assert current.cpu >= 1 and current.ram_mb > 0 and current.concurrency >= 0


def test_limits_equal_the_defaults_when_nothing_is_saved(store):
    current = limits.limits(limits.AI)
    assert current.ram_mb == limits.default(limits.AI, "ram_mb")
    assert current.concurrency == limits.default(limits.AI, "concurrency")
    assert current.cpu == min(limits.processors(), limits.default(limits.AI, "cpu")) or current.cpu == 1


def test_unknown_line_is_refused(store):
    with pytest.raises(ValueError, match="unknown command line"):
        limits.limits("batch")


def test_ram_in_bytes_follows_megabytes():
    assert limits.LineLimits("ai", 1, 512, 1).ram_bytes == 512 * 1024 * 1024


def test_setting_keys_name_line_and_field():
    assert limits.key("test", "cpu") == "command_test_cpu"
    assert limits.key("ai", "ram_mb") == "command_ai_ram_mb"


@pytest.mark.parametrize("pool, cpu, expected", [(4, 2, 2), (5, 2, 3), (1, 4, 1), (0, 2, 1), (8, 0, 8)])
def test_old_processor_pool_becomes_a_concurrency(pool, cpu, expected):
    assert limits.legacy_concurrency(pool, cpu) == expected


@pytest.mark.parametrize("cpu, concurrency, processors, expected", [
    (2, 3, 8, 6), (2, 3, 4, 4), (4, 0, 8, 4), (0, 0, 8, 1), (3, 2, 1, 1),
])
def test_selfcheck_pool_is_concurrency_times_cpu_within_the_server(cpu, concurrency, processors, expected):
    assert limits.selfcheck_pool(cpu, concurrency, processors) == expected


@pytest.mark.parametrize("total, expected", [
    (28 * GIB, 16384),
    (64 * GIB, 40448),
    (2 * GIB, 1024),
    (1, 1024),
    (0, None),
])
def test_automatic_ram_budget_leaves_room_for_the_server(total, expected):
    assert limits.budget_auto_mb(total) == expected


def test_budget_without_a_saved_value_is_automatic(store):
    value, source = limits.budget_mb()
    assert source == "auto"
    assert value is None or value >= limits.AUTO_MIN_MB


def test_wait_limit_is_a_positive_number_of_seconds(store):
    assert limits.wait_limit_sec() > 0


def test_memory_note_names_the_ceiling_when_a_slot_is_known():
    slot = SimpleNamespace(limits=limits.LineLimits("ai", 1, 768, 1))
    assert limits.memory_note(None) == limits.MEMORY_EXCEEDED_TEXT
    assert limits.memory_note(slot) == f"{limits.MEMORY_EXCEEDED_TEXT} (RAM 768 MB)"


def test_every_refusal_has_a_text():
    for reason in (limits.DISABLED, limits.WAIT_EXPIRED, limits.OVER_BUDGET, limits.CANCELLED):
        assert limits.REFUSAL_TEXT[reason]


def test_peak_of_a_day_keeps_the_highest_value():
    day = date(2001, 3, 10)
    limits.record_peak("ai", 100, today=day)
    limits.record_peak("ai", 300, today=day)
    limits.record_peak("ai", 200, today=day)
    assert limits.peak_7d("ai", today=day) == 300


def test_peak_covers_the_last_seven_days_only():
    first = date(2002, 5, 1)
    limits.record_peak("card", 900, today=first)
    assert limits.peak_7d("card", today=date(2002, 5, 7)) == 900
    assert limits.peak_7d("card", today=date(2002, 5, 8)) is None


def test_peak_of_a_line_without_records_is_unknown():
    assert limits.peak_7d("selfcheck", today=date(1999, 1, 1)) is None


def test_status_lists_every_line_with_its_limits(store):
    status = limits.status()
    assert [row["line"] for row in status["lines"]] == list(limits.LINES)
    for row in status["lines"]:
        assert {"cpu", "ram_mb", "concurrency", "running", "waiting", "peak_7d_mb", "queue"} <= set(row)
    assert status["processors"] >= 1
    assert status["budget"]["source"] == "auto"
    assert set(status["ram_limit"]) == {"enforced", "mechanism", "reason"}


def test_physical_memory_is_a_positive_number_of_bytes():
    total = memory_limit.physical_memory()
    assert total is None or total > 0


def test_ram_limit_status_always_says_why_it_is_not_enforced(store):
    status = memory_limit.status()
    assert set(status) == {"enforced", "mechanism", "reason"}
    if not status["enforced"]:
        assert status["reason"]
