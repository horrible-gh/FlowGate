"""The help site is built by the server itself when it starts, and the download says why there is none."""
import io
import sys
import zipfile

import pytest

from flowgate.account.settings.system import help_build
from flowgate.app import lifecycle

DOWNLOAD = "/api/v1/system/help/download"
BUILDS = "mkdir -p dist && echo built > dist/index.html\n"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the build script of the test is a shell script")


def refusal(client):
    response = client.get(DOWNLOAD)
    assert response.status_code == 404
    return response.json()["detail"]


def test_a_start_alone_makes_the_help_that_is_then_downloaded(client, help_sources):
    help_sources.build_with(BUILDS)
    assert refusal(client) == {"code": "help_not_built"}

    help_build.start().join(30)

    response = client.get(DOWNLOAD)
    assert response.status_code == 200
    assert zipfile.ZipFile(io.BytesIO(response.content)).read("index.html") == b"built\n"


def test_the_download_says_so_while_the_help_is_being_made(client, help_sources):
    help_sources.build_with("until [ -e go ]; do sleep 0.05; done\n" + BUILDS)

    thread = help_build.start()
    try:
        assert refusal(client) == {"code": "help_building"}
    finally:
        (help_sources.folder / "go").touch()
        thread.join(30)

    assert client.get(DOWNLOAD).status_code == 200


@pytest.mark.parametrize("script, reason", [
    ("echo start\necho 'npm error code ENOTFOUND' >&2\necho 'see the log' >&2\nexit 1\n", "npm error code ENOTFOUND"),
    ("echo stopped here\nexit 3\n", "stopped here"),
    ("exit 1\n", "no output"),
])
def test_the_download_gives_the_reason_of_a_failed_build(client, help_sources, script, reason):
    help_sources.build_with(script)

    help_build.start().join(30)

    assert refusal(client) == {"code": "help_not_built", "reason": reason}


def test_a_failed_build_leaves_the_help_of_the_previous_start(client, help_sources):
    help_sources.build_with(BUILDS)
    help_build.start().join(30)

    help_sources.build_with("exit 1\n")
    help_build.start().join(30)

    assert client.get(DOWNLOAD).status_code == 200


def test_nothing_is_built_without_the_sources_or_when_switched_off(help_sources, set_env):
    assert help_build.start() is None

    help_sources.build_with(BUILDS)
    set_env("FLOWGATE_HELP_BUILD", "off")

    assert help_build.start() is None
    assert not (help_sources.folder / "dist").exists()


def test_the_start_sequence_builds_the_help():
    assert "help_build" in lifecycle.run_all.__code__.co_names
