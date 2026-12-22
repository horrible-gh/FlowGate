"""worker_guard: a start with more than one worker is refused, every other start is left alone.

The starts are real processes (``stg.py`` and uvicorn) around a stand-in app; see ``testkit.guarded_server``.
"""
import multiprocessing
from types import SimpleNamespace

import pytest
from uvicorn import Config

import worker_guard
from testkit.guarded_server import UVICORN_REFUSED_EXIT, GuardedServer

IGNORED = "[stg] ignoring invalid FLOWGATE_WORKERS"


@pytest.fixture
def server(tmp_path):
    instance = GuardedServer(tmp_path)
    yield instance
    instance.stop()


def spawned(config) -> SimpleNamespace:
    return SimpleNamespace(_kwargs={"config": config})


def uvicorn_config(**options) -> Config:
    return Config("routers.main:app", log_config=None, **options)


def test_only_a_process_of_several_uvicorn_workers_counts_more_than_one():
    assert worker_guard.worker_count(spawned(uvicorn_config(workers=2))) == 2
    assert worker_guard.worker_count(spawned(uvicorn_config(workers=1))) == 1
    assert worker_guard.worker_count(spawned(uvicorn_config(workers=2, reload=True))) == 1
    assert worker_guard.worker_count(spawned(SimpleNamespace(workers=2, should_reload=False))) == 1
    assert worker_guard.worker_count(SimpleNamespace(_kwargs={})) == 1
    assert worker_guard.worker_count(SimpleNamespace()) == 1
    assert worker_guard.worker_count(multiprocessing.current_process()) == 1


@pytest.mark.parametrize("value", ["2", " 2 "])
def test_stg_refuses_several_workers_before_the_install_check(server, value):
    server.stg(FLOWGATE_WORKERS=value)

    server.assert_refused(worker_guard.EXIT_CODE)
    assert not (server.root / "install_checked").exists()
    assert server.started() == {}


@pytest.mark.parametrize("args,env", [
    (["--workers", "2"], {}),
    ([], {"WEB_CONCURRENCY": "2"}),
    ([], {"UVICORN_WORKERS": "2"}),
], ids=["option", "web-concurrency", "uvicorn-workers"])
def test_uvicorn_start_with_several_workers_is_refused(server, args, env):
    server.uvicorn(*args, **env)

    server.assert_refused(UVICORN_REFUSED_EXIT)


@pytest.fixture
def env_file(tmp_path) -> str:
    path = tmp_path / "uvicorn.env"
    path.write_text("WEB_CONCURRENCY=2\n", encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("through", ["option", "environment"])
def test_uvicorn_env_file_with_several_workers_is_refused(server, env_file, through):
    if through == "option":
        server.uvicorn("--env-file", env_file)
    else:
        server.uvicorn(UVICORN_ENV_FILE=env_file)

    server.assert_refused(UVICORN_REFUSED_EXIT)


@pytest.mark.parametrize("args,env", [([], {"WEB_CONCURRENCY": "1"}), (["--workers", "1"], {})],
                         ids=["environment", "option"])
def test_uvicorn_env_file_overruled_to_one_worker_serves(server, env_file, args, env):
    server.uvicorn("--env-file", env_file, *args, **env)

    server.assert_serves()


@pytest.mark.parametrize("env", [
    {},
    {"FLOWGATE_WORKERS": "1"},
    {"FLOWGATE_WORKERS": "0"},
    {"FLOWGATE_WORKERS": "-1"},
    {"FLOWGATE_WORKERS": ""},
    {"FLOWGATE_WORKERS": "2", "FLOWGATE_RELOAD": "true"},
    {"WEB_CONCURRENCY": "2"},
], ids=["unset", "one", "zero", "negative", "blank", "reload", "web-concurrency"])
def test_stg_start_that_runs_one_worker_serves(server, env):
    server.stg(**env)

    server.assert_serves()
    assert "[stg] ignoring" not in server.output()


@pytest.mark.parametrize("value", ["two", "2.0"])
def test_stg_falls_back_to_one_worker_for_a_value_that_is_no_integer(server, value):
    server.stg(FLOWGATE_WORKERS=value)

    server.assert_serves()
    assert server.output().count(IGNORED) == 1


def test_stg_reports_a_failed_startup_when_the_worker_value_is_negative(server):
    server.stg(FLOWGATE_WORKERS="-1", STUB_STARTUP_FAILS="1")

    assert server.wait_exit() == 3, server.output()
