"""runtime_checks: dependency pin, effective pool and connection budget checks (read-only start-up checks)."""
from types import SimpleNamespace

import pytest

import runtime_checks
from config import DBBackend

REQUIREMENTS = """\
uvicorn[standard]==0.34.0
sqloader==0.2.17
psycopg2-binary==2.9.12
pytest==8.3.4
jinja2>=3.1.0
# comment==1.0
"""
POOL = {"impl": "ThreadedConnectionPool", "minconn": 20, "maxconn": 24, "max_parallel_queries": 20}


class Log:
    """A logger that keeps its lines."""

    def __init__(self):
        self.lines: list[tuple[str, str]] = []

    def info(self, message):
        self.lines.append(("info", message))

    def warning(self, message):
        self.lines.append(("warning", message))

    def error(self, message):
        self.lines.append(("error", message))


@pytest.fixture
def requirements(tmp_path):
    path = tmp_path / "requirements.txt"
    path.write_text(REQUIREMENTS, encoding="utf-8")
    return path


def test_pins_are_the_exact_versions_only():
    assert runtime_checks.parse_pins(REQUIREMENTS) == {
        "uvicorn": "0.34.0", "sqloader": "0.2.17", "psycopg2-binary": "2.9.12", "pytest": "8.3.4"}


@pytest.mark.parametrize("name,normalized", [("Psycopg2_Binary", "psycopg2-binary"), ("a.b__c", "a-b-c"), ("SQLoader", "sqloader")])
def test_package_names_are_normalized(name, normalized):
    assert runtime_checks.normalize_name(name) == normalized


def test_installed_version_of_a_missing_package_is_none():
    assert runtime_checks.installed_version("no-such-package-in-this-venv") is None
    assert runtime_checks.installed_version("pytest")


def test_drift_is_reported_and_a_missing_test_tool_is_not():
    installed = {"uvicorn": "0.34.0", "sqloader": "0.2.15", "psycopg2-binary": "2.9.12"}

    problems = runtime_checks.pin_mismatches(runtime_checks.parse_pins(REQUIREMENTS), installed.get)

    assert problems == [{"package": "sqloader", "required": "0.2.17", "installed": "0.2.15", "critical": True}]


@pytest.mark.parametrize("package", ["sqloader", "sqlalchemy", "psycopg2-binary"])
def test_missing_critical_package_is_reported(package):
    problems = runtime_checks.pin_mismatches({package: "1.0"}, {}.get)

    assert problems == [{"package": package, "required": "1.0", "installed": None, "critical": True}]


def test_warn_policy_logs_an_error_and_lets_the_server_start(requirements):
    log = Log()
    lookup = {"sqloader": "0.2.15", "psycopg2-binary": "2.9.12", "uvicorn": "0.34.0"}

    problems = runtime_checks.check_dependency_pins(requirements=requirements, policy="warn", logger=log, lookup=lookup.get)

    assert len(problems) == 1
    level, message = log.lines[0]
    assert level == "error" and "sqloader required==0.2.17 installed=0.2.15 (critical)" in message


def test_fail_policy_refuses_critical_drift(requirements):
    lookup = {"sqloader": "0.2.15", "psycopg2-binary": "2.9.12"}

    with pytest.raises(runtime_checks.DependencyPinError) as caught:
        runtime_checks.check_dependency_pins(requirements=requirements, policy="fail", logger=Log(), lookup=lookup.get)

    assert "sqloader=0.2.15" in str(caught.value)


def test_fail_policy_refuses_a_missing_critical_package(requirements):
    with pytest.raises(runtime_checks.DependencyPinError):
        runtime_checks.check_dependency_pins(requirements=requirements, policy="fail", logger=Log(),
                                             lookup={"sqloader": "0.2.17"}.get)


def test_fail_policy_lets_non_critical_drift_through(requirements):
    lookup = {"sqloader": "0.2.17", "psycopg2-binary": "2.9.12", "uvicorn": "0.33.0"}

    problems = runtime_checks.check_dependency_pins(requirements=requirements, policy="fail", logger=Log(), lookup=lookup.get)

    assert [problem["package"] for problem in problems] == ["uvicorn"]


def test_off_policy_checks_nothing(requirements):
    log = Log()

    assert runtime_checks.check_dependency_pins(requirements=requirements, policy="off", logger=log, lookup={}.get) == []
    assert log.lines == []


def test_unreadable_requirements_skip_the_check_with_a_warning(tmp_path):
    log = Log()

    problems = runtime_checks.check_dependency_pins(requirements=tmp_path / "missing.txt", policy="fail", logger=log)

    assert problems == []
    assert log.lines[0][0] == "warning" and "requirements unreadable" in log.lines[0][1]


def test_policy_is_read_from_the_environment_and_unknown_values_warn(monkeypatch):
    assert runtime_checks.resolve_policy("bogus") == "warn"
    monkeypatch.setenv(runtime_checks.POLICY_ENV, "FAIL")
    assert runtime_checks.resolve_policy() == "fail"
    monkeypatch.delenv(runtime_checks.POLICY_ENV)
    assert runtime_checks.resolve_policy() == "warn"


def test_pool_built_with_other_sizes_than_configured_is_flagged():
    state = {"impl": "SimpleConnectionPool", "minconn": 1, "maxconn": 20, "max_parallel_queries": 20}

    problems = runtime_checks.pool_problems(state, pool_min=20, pool_max=24, max_parallel_queries=20)

    assert any("minconn=1 but DB_POOL_MIN=20" in problem for problem in problems)
    assert any("maxconn=20 but DB_POOL_MAX=24" in problem for problem in problems)
    assert any("open and close a connection" in problem for problem in problems)


def test_pool_that_matches_the_configuration_is_clean():
    assert runtime_checks.pool_problems(POOL, pool_min=20, pool_max=24, max_parallel_queries=20) == []
    assert runtime_checks.pool_problems(None, pool_min=20, pool_max=24, max_parallel_queries=20) == []


@pytest.mark.parametrize("pool_min, minconn, maxconn, differs", [
    (0, 0, None, False), (1, 1, 24, False), (24, 24, 24, False), (-3, 0, None, True)])
def test_edge_of_the_smallest_pool_size_differs_only_below_zero(pool_min, minconn, maxconn, differs):
    # With DB_POOL_MIN at 0 or below, the SQLAlchemy backend keeps no pool: no idle connection and no upper bound.
    state = {"impl": "Pool", "minconn": minconn, "maxconn": maxconn, "max_parallel_queries": 20}

    problems = runtime_checks.pool_problems(state, pool_min=pool_min, pool_max=24, max_parallel_queries=20)

    assert [problem for problem in problems if "but DB_" in problem] == (
        [f"pool minconn=0 but DB_POOL_MIN={pool_min}"] if differs else [])
    assert any("concurrent queries above minconn" in problem for problem in problems) is (minconn < 20)


def test_parallel_query_limit_that_differs_from_the_built_one_is_flagged():
    state = {**POOL, "max_parallel_queries": 10}

    problems = runtime_checks.pool_problems(state, pool_min=20, pool_max=24, max_parallel_queries=20)

    assert problems == ["max_parallel_queries=10 but DB_MAX_PARALLEL_QUERIES=20"]


def test_pool_state_is_read_from_the_driver_object():
    db = SimpleNamespace(pool=SimpleNamespace(minconn=2, maxconn=4), max_parallel_queries=3)

    assert runtime_checks.pool_state(db) == {"impl": "SimpleNamespace", "minconn": 2, "maxconn": 4, "max_parallel_queries": 3}
    assert runtime_checks.pool_state(object()) is None


@pytest.mark.parametrize("processes,ok", [(2, True), (3, True), (4, False)])
def test_connection_budget_is_demand_against_the_free_connections(processes, ok):
    budget = runtime_checks.connection_budget(max_connections=100, superuser_reserved=3, reserved_other=20,
                                              processes=processes, pool_max=24)

    assert budget["budget"] == 77 and budget["demand"] == processes * 24 and budget["ok"] is ok


class Database:
    """Answers ``SHOW <name>`` from a table; a name it does not know raises."""

    def __init__(self, shown, pool=SimpleNamespace(minconn=20, maxconn=24)):
        self.pool, self.max_parallel_queries, self._shown = pool, 20, shown

    def fetch_one(self, query):
        return {"setting": self._shown[query]}


SETTINGS = SimpleNamespace(DB_POOL_MIN=20, DB_POOL_MAX=24, DB_MAX_PARALLEL_QUERIES=20,
                           DB_RESERVED_CONNECTIONS=20, DB_SERVER_PROCESSES=3)


def test_pool_check_reports_an_over_budget_without_raising():
    db = Database({"SHOW max_connections": "60", "SHOW superuser_reserved_connections": "3"})
    log = Log()

    report = runtime_checks.check_database_pool(SETTINGS, db, logger=log)

    assert report["pool_problems"] == []
    assert (report["budget"]["budget"], report["budget"]["demand"], report["budget"]["ok"]) == (37, 72, False)
    assert any(level == "error" and "OVER BUDGET" in message for level, message in log.lines)


def test_pool_check_logs_info_when_the_budget_fits():
    db = Database({"SHOW max_connections": "200", "SHOW superuser_reserved_connections": "3"})
    log = Log()

    report = runtime_checks.check_database_pool(SETTINGS, db, logger=log)

    assert report["budget"]["ok"] is True
    assert [level for level, _message in log.lines] == ["info", "info"]


@pytest.mark.parametrize("fields, backend", [
    ({}, "sqlalchemy"), ({"DB_BACKEND": DBBackend.SQLOADER}, "sqloader"), ({"DB_BACKEND": DBBackend.SQLALCHEMY}, "sqlalchemy")])
def test_pool_line_names_the_backend_and_the_version_of_its_package(fields, backend):
    log = Log()

    runtime_checks.check_database_pool(SimpleNamespace(**vars(SETTINGS), **fields), Database({}), logger=log)

    assert log.lines[0][1].endswith(f"backend={backend} {backend}={runtime_checks.installed_version(backend)}")


def test_pool_check_without_the_server_numbers_reports_the_pool_only():
    log = Log()

    report = runtime_checks.check_database_pool(SETTINGS, Database({}), logger=log)

    assert "budget" not in report and report["pool"]["maxconn"] == 24


def test_pool_check_is_silent_for_a_database_without_a_pool():
    log = Log()

    assert runtime_checks.check_database_pool(SimpleNamespace(), object(), logger=log) == {"pool": None}
    assert log.lines == []


def test_pool_check_that_fails_inside_only_warns():
    log = Log()

    report = runtime_checks.check_database_pool(SimpleNamespace(), Database({}), logger=log)

    assert report["pool"]["impl"] == "SimpleNamespace"
    assert log.lines[-1][0] == "warning" and "db pool check failed" in log.lines[-1][1]
