"""The sweep's line about approval pins whose worktree cleanup never ended: their number, when it changed."""
import logging

from flowgate.delivery.gate.publish import approval_freeze


def test_the_number_of_waiting_pins_is_logged_only_when_it_changes(caplog):
    caplog.set_level(logging.WARNING)

    for count in (17, 17, 16, 0, 0, 1):
        approval_freeze._log_awaiting_cleanup("pins-of-this-test", count)

    lines = [entry.getMessage() for entry in caplog.records if "approval_pin_awaiting_cleanup" in entry.getMessage()]
    assert [line.split(": ")[1].split(" ")[0] for line in lines] == ["17", "16", "1"]
    assert all("pins-of-this-test" in line for line in lines)
