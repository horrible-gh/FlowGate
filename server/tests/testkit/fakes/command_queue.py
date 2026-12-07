"""The command queue's controller thread for the tests that run queued commands.

A started server runs the controller; ``command_controller`` does the same for one test, so a queued command is
admitted, run and answered, and stops it afterwards.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def command_controller():
    """The controller thread of the command queue runs, as on a started server."""
    from flowgate.infra.process import command_queue

    command_queue.start()
    try:
        yield
    finally:
        command_queue.shutdown()
