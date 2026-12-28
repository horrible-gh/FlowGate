"""The version and build ID: where they come from and who may read them."""
import json
from pathlib import Path

import pytest

SERVER_DIR = Path(__file__).resolve().parents[3]
CLIENT_DIR = SERVER_DIR.parent / "client_gui"
MANUAL_DIR = SERVER_DIR.parent / "manual"
VERSION_URL = "/api/v1/system/version"


@pytest.fixture(autouse=True)
def no_build_env(set_env):
    """Values of the machine that runs the tests do not decide the result."""
    set_env("APP_VERSION")
    set_env("APP_BUILD_ID")


def test_the_version_comes_from_the_version_file(user_client):
    assert user_client.get(VERSION_URL).json()["app_version"] == "0.2.1"


def test_the_version_file_is_found_from_any_working_directory(monkeypatch, tmp_path):
    from flowgate.account.settings.system import service

    monkeypatch.chdir(tmp_path)

    assert service.get_version()["app_version"] == "0.2.1"


@pytest.mark.parametrize("value, expected", [("9.9.9-test", "9.9.9-test"), ("", "0.2.1"), ("  ", "0.2.1")])
def test_app_version_overrides_the_file_unless_it_is_blank(user_client, set_env, value, expected):
    set_env("APP_VERSION", value)

    assert user_client.get(VERSION_URL).json()["app_version"] == expected


@pytest.mark.parametrize("content", [None, b"", b" \n", b"\xff\xfe\x00"], ids=["missing", "empty", "blank", "not-text"])
def test_a_version_file_without_a_readable_version_reads_as_dev(tmp_path, content):
    from flowgate.account.settings.system import service

    path = tmp_path / "VERSION"
    if content is not None:
        path.write_bytes(content)

    assert service.read_version_file(path) == "dev"


def test_a_version_path_that_cannot_be_opened_as_a_file_reads_as_dev(tmp_path):
    from flowgate.account.settings.system import service

    assert service.read_version_file(tmp_path) == "dev"


def test_app_build_id_is_reported_as_the_build_id(user_client, set_env):
    set_env("APP_BUILD_ID", "abc1234")

    assert user_client.get(VERSION_URL).json()["build_id"] == "abc1234"


def test_a_blank_app_build_id_counts_as_unset(user_client, set_env):
    unset = user_client.get(VERSION_URL).json()["build_id"]
    set_env("APP_BUILD_ID", "")

    assert unset and user_client.get(VERSION_URL).json()["build_id"] == unset


def test_a_build_id_that_git_cannot_tell_is_unknown(monkeypatch, set_env, tmp_path):
    from flowgate.account.settings.system import service

    monkeypatch.chdir(tmp_path)
    set_env("GIT_DIR", tmp_path / "no-repository")

    assert service.get_version()["build_id"] == "(unknown)"


def test_a_user_without_system_rights_reads_only_the_version_and_the_build_id(user_client):
    response = user_client.get("/api/v1/system/version")

    assert response.status_code == 200
    assert set(response.json()) == {"app_version", "build_id"}


def test_the_same_user_is_still_refused_the_server_information(user_client):
    assert user_client.get(VERSION_URL).status_code == 200
    assert user_client.get("/api/v1/system/info").status_code == 403


def test_reading_the_version_requires_signing_in(anon_client, api_client):
    assert anon_client.get(VERSION_URL).status_code == 401
    assert api_client(token="not-a-token").get(VERSION_URL).status_code == 401


@pytest.mark.parametrize("package_dir", [CLIENT_DIR, MANUAL_DIR], ids=["client", "manual"])
def test_the_server_and_its_node_packages_carry_the_same_version(package_dir):
    package = json.loads((package_dir / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((package_dir / "package-lock.json").read_text(encoding="utf-8"))
    version = (SERVER_DIR / "VERSION").read_text(encoding="utf-8").strip()

    assert version
    assert {
        "package.json": package["version"],
        "package-lock.json": lock["version"],
        "package-lock.json packages['']": lock["packages"][""]["version"],
    } == dict.fromkeys(("package.json", "package-lock.json", "package-lock.json packages['']"), version)
