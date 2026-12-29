"""``--record-expected``: store what the command result tests read as their expected JSON instead of comparing it.

Off unless the option is given. The files are written once every test has ended, by the main process (a parallel worker
hands its results over). A Self-check runs in a copy of the source that is thrown away, so a recording run also prints
the files it wrote, packed: one base64 text of the zlib-compressed JSON object ``{case: text}``.
"""
from __future__ import annotations

import base64
import hashlib
import json
import zlib

import pytest

from testkit import command_result_view

OPTION = "--record-expected"
HANDED_OVER = "flowgate_expected_results"


def pytest_addoption(parser):
    parser.getgroup("flowgate").addoption(
        OPTION, action="store_true", default=False,
        help="Write the expected command result files from this run instead of comparing with them.")


def pytest_configure(config):
    command_result_view.record_expected(config.getoption(OPTION, default=False))


def pytest_sessionfinish(session):
    output = getattr(session.config, "workeroutput", None)
    if output is not None:
        output[HANDED_OVER] = dict(command_result_view.recorded)


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    command_result_view.recorded.update((getattr(node, "workeroutput", None) or {}).get(HANDED_OVER) or {})


def pytest_terminal_summary(terminalreporter, config):
    if not config.getoption(OPTION, default=False):
        return
    written = command_result_view.write_recorded()
    data = json.dumps(written, ensure_ascii=False, sort_keys=True).encode("utf-8")
    packed = base64.b64encode(zlib.compress(data, 9)).decode("ascii")
    terminalreporter.write_line(
        f"recorded expected results: {len(written)}, sha256 {hashlib.sha256(data).hexdigest()}, packed {len(packed)}")
    for start in range(0, len(packed), 120):
        terminalreporter.write_line(f"expected| {packed[start:start + 120]}")
    terminalreporter.write_line("expected| end")
