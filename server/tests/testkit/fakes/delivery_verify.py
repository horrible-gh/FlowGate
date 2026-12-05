"""Stand-ins for the delivery/verify tests: the command queue's controller, as a started server runs it."""
from __future__ import annotations

import pytest


@pytest.fixture
def command_controller():
    """The controller thread of the command queue runs, so a queued command is admitted, executed and answered."""
    from flowgate.infra.process import command_queue

    command_queue.start()
    try:
        yield
    finally:
        command_queue.shutdown()
