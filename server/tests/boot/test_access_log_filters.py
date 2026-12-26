"""Filters of the access log: empty Agent claims become one summary line, query tokens are hidden, and requests that
succeeded go to the log file only."""
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from flowgate.infra.observability import AccessLogFileFilter, AgentClaimSummaryFilter, install_access_log_redaction
from testkit.fakes.access_log import claim_clock  # noqa: F401  (fixture)

CLAIM = "/api/v1/agent/jobs/claim"
FORMAT = '%s - "%s %s HTTP/%s" %d'
LOGGER_JSON = Path(__file__).resolve().parents[2] / "logger.json"


def record(*args):
    return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, FORMAT, args, None)


def answered(status, path=CLAIM, method="POST", client="10.0.0.1:50000"):
    return record(client, method, path, "1.1", status)


@pytest.fixture
def file_lines(tmp_path):
    """Reads what a file handler of ``LogAssist.log`` got, as "[LEVEL]message" lines."""
    path = tmp_path / "default.log"
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter("[%(levelname)s]%(message)s"))
    logger = logging.getLogger("LogAssist.log")
    logger.addHandler(handler)
    yield lambda: path.read_text("utf-8").splitlines()
    logger.removeHandler(handler)
    handler.close()


@pytest.fixture
def summaries(caplog):
    """The DEBUG messages of ``LogAssist.log``, read at its own logger."""
    messages = []

    class Collect(logging.Handler):
        def emit(self, entry):
            if entry.levelno == logging.DEBUG:
                messages.append(entry.getMessage())

    logger, handler = logging.getLogger("LogAssist.log"), Collect()
    caplog.set_level(logging.DEBUG, logger=logger.name)
    logger.addHandler(handler)
    yield messages
    logger.removeHandler(handler)


@pytest.mark.parametrize("path", [CLAIM, "/flowgate" + CLAIM, CLAIM + "?wait=1", "/flowgate" + CLAIM + "?wait=1"])
def test_an_empty_claim_is_dropped(path):
    assert AgentClaimSummaryFilter().filter(answered(204, path)) is False


@pytest.mark.parametrize("kept", [
    answered(200), answered(401), answered(429), answered(500), answered(503),
    answered(204, "/api/v1/agent/jobs/heartbeat"), answered(204, CLAIM + "/more"), answered(204, method="GET"),
    record(), record("10.0.0.1:50000", "POST", CLAIM, 204), answered("204"), answered(204, client=None),
], ids=["ok", "unauthorized", "limited", "error", "unavailable", "other-route", "longer-path", "other-method",
        "no-args", "four-args", "text-status", "no-client"])
def test_every_other_record_is_kept(kept):
    assert AgentClaimSummaryFilter().filter(kept) is True


def test_the_first_empty_claim_after_the_interval_logs_one_summary(claim_clock, summaries):  # noqa: F811
    claims = AgentClaimSummaryFilter()
    for client in ("10.0.0.1:50000", "10.0.0.2:50000", "10.0.0.1:50001"):
        claims.filter(answered(204, client=client))
    claims.filter(answered(200))
    claim_clock(299)
    claims.filter(answered(204))
    assert summaries == []

    claim_clock(1)
    claims.filter(answered(200))
    assert summaries == []
    claims.filter(answered(204, client="10.0.0.2:50000"))
    claims.filter(answered(204))

    assert len(summaries) == 1
    assert summaries[0].endswith("agent_claim_idle seconds=300 total=4 10.0.0.1=3 10.0.0.2=1")

    claim_clock(300)
    claims.filter(answered(204))
    assert len(summaries) == 2
    assert summaries[1].endswith("agent_claim_idle seconds=300 total=2 10.0.0.1=1 10.0.0.2=1")


@pytest.mark.parametrize("status", [200, 204, 304])
def test_a_request_that_succeeded_goes_to_the_file_only(status, file_lines):
    assert AccessLogFileFilter().filter(answered(status, "/api/v1/projects", "GET")) is False
    assert file_lines() == [f'[DEBUG]10.0.0.1:50000 - "GET /api/v1/projects HTTP/1.1" {status}']


@pytest.mark.parametrize("status", [400, 404, 500, 503])
def test_a_failed_request_stays_on_the_console_unchanged_and_goes_to_the_file(status, file_lines):
    failed = answered(status, "/api/v1/projects", "GET")

    assert AccessLogFileFilter().filter(failed) is True
    assert (failed.levelno, failed.levelname) == (logging.INFO, "INFO")
    assert file_lines() == [f'[DEBUG]10.0.0.1:50000 - "GET /api/v1/projects HTTP/1.1" {status}']


@pytest.mark.parametrize("unfamiliar", [
    logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "plain text", (), None),
    logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "%s %s", ("GET", 200), None),
], ids=["no-args", "two-args"])
def test_an_unfamiliar_record_stays_on_the_console(unfamiliar, file_lines):
    assert AccessLogFileFilter().filter(unfamiliar) is True
    assert file_lines() == [f"[DEBUG]{unfamiliar.getMessage()}"]


def test_the_console_starts_at_info_and_the_file_at_debug():
    levels = json.loads(LOGGER_JSON.read_text("utf-8"))

    assert levels["console"]["level"] == "info"
    assert levels["base"]["level"] == levels["file_timed"]["level"] == "debug"


def test_installing_twice_attaches_each_filter_once_and_hides_the_token(caplog, file_lines):
    logger = logging.getLogger("access-log-filters-test")
    caplog.set_level(logging.INFO, logger=logger.name)

    first = install_access_log_redaction(logger.name)
    second = install_access_log_redaction(logger.name)
    for status in (200, 401):
        logger.info(FORMAT, "10.0.0.1:50000", "GET", "/api/v1/events/stream?token=raw-value&last=1", "1.1", status)
    logger.info(FORMAT, "10.0.0.1:50000", "POST", CLAIM, "1.1", 204)

    assert second is first
    assert [type(item).__name__ for item in logger.filters] == [
        "AccessLogTokenRedactionFilter", "AgentClaimSummaryFilter", "AccessLogFileFilter"]
    line = '10.0.0.1:50000 - "GET /api/v1/events/stream?token=[redacted]&last=1 HTTP/1.1"'
    assert [entry.getMessage() for entry in caplog.records if entry.name == logger.name] == [f"{line} 401"]
    assert file_lines() == [f"[DEBUG]{line} 200", f"[DEBUG]{line} 401"]


def test_claims_of_many_threads_are_all_counted(claim_clock, summaries):  # noqa: F811
    claims = AgentClaimSummaryFilter()
    with ThreadPoolExecutor(max_workers=8) as pool:
        kept = list(pool.map(lambda n: claims.filter(answered(204, client=f"10.0.0.{n % 2}:50000")), range(2000)))

    claim_clock(300)
    claims.filter(answered(204))

    assert not any(kept)
    assert len(summaries) == 1
    assert summaries[0].endswith("agent_claim_idle seconds=300 total=2000 10.0.0.0=1000 10.0.0.1=1000")


def test_a_summary_that_cannot_be_logged_changes_no_other_record(claim_clock, caplog):  # noqa: F811
    refused = []

    class Refuse(logging.Handler):
        def emit(self, entry):
            refused.append(entry.getMessage())
            raise RuntimeError("injected")

    claims, logger, handler = AgentClaimSummaryFilter(), logging.getLogger("LogAssist.log"), Refuse()
    caplog.set_level(logging.DEBUG, logger=logger.name)
    logger.addHandler(handler)
    try:
        claims.filter(answered(204))
        claim_clock(300)
        dropped = claims.filter(answered(204))
        kept = claims.filter(answered(200))
    finally:
        logger.removeHandler(handler)

    assert len(refused) == 1 and "agent_claim_idle" in refused[0]
    assert dropped is False and kept is True
