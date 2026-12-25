"""Gemini from Google's release list: which release is taken, how it is verified and continued, and its version."""
import os

import pytest

import tools_install
from testkit import wait
from testkit.fakes.tools_install import tar_bytes

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")


def downloads(installer) -> list:
    folder = installer.tools_dir / ".downloads"
    return sorted(folder.iterdir()) if folder.exists() else []


def archive_requests(installer) -> list:
    """The ``Range`` header of every request for an archive."""
    return [wanted for path, wanted in installer.server.requests if not path.endswith(".json")]


def test_newest_release_is_installed_under_the_name_flowgate_calls(installer):
    data = installer.offer_gemini("1.7.0")

    item = installer.install("gemini")["gemini"]

    assert (item["state"], item["received"], item["total"]) == ("done", len(data), len(data))
    view = installer.view("gemini")
    assert (view["state"], view["version"], view["managed"], view["can_remove"], view["update_version"]) == (
        "installed", "1.7.0", True, True, None)
    assert view["path"] == str(installer.tools_dir / "gemini" / "agy")
    assert os.listdir(installer.tools_dir / "gemini") == ["agy"] and downloads(installer) == []
    assert os.environ["PATH"].split(os.pathsep)[-1] == str(installer.tools_dir / "gemini")
    # Not "install", which would change the shell settings of the user.
    assert set(installer.gemini_calls()) == {"--version"}


def test_version_after_an_update_of_its_own_is_the_one_the_program_tells(installer):
    installer.install("gemini")
    program = installer.tools_dir / "gemini" / "agy"

    program.write_text("#!/bin/sh\necho 1.10.12\n", encoding="utf-8")

    assert installer.view("gemini")["version"] == "1.10.12"
    assert installer.installed_json()["tools"]["gemini"]["version"] == "1.6.3"


def test_release_for_windows_is_a_program_without_an_archive(installer):
    installer.computer("Windows", "ARM64")
    installer.offer_gemini("1.6.3")

    assert installer.install("gemini")["gemini"]["state"] == "done"
    assert installer.server.requests[0][0] == "/manifests/windows_arm64.json"
    assert installer.view("gemini")["version"] == "1.6.3"


@pytest.mark.parametrize("entry", [
    {"url": "https://example.test/public/agy.tar.gz"}, {"url": None}, {"sha512": "abc"}, {"sha512": None}])
def test_unusable_entry_of_the_release_list_is_refused(installer, entry):
    installer.offer_gemini("1.6.3", **entry)

    assert installer.install("gemini")["gemini"]["error"] == "download_failed"
    assert archive_requests(installer) == [] and installer.view("gemini")["state"] == "failed"


def test_address_that_climbs_out_of_the_download_folder_is_refused(installer):
    installer.offer_gemini("1.6.3", url=installer.server.url("public/../other/agy.tar.gz"))

    assert installer.install("gemini")["gemini"]["error"] == "download_failed"
    assert archive_requests(installer) == []


def test_wrong_checksum_is_refused_and_the_file_dropped(installer):
    installer.offer_gemini("1.6.3", sha512="0" * 128)

    item = installer.install("gemini")["gemini"]

    assert (item["stage"], item["error"]) == ("verify", "checksum_mismatch")
    assert downloads(installer) == [] and not (installer.tools_dir / "gemini").exists()


def test_archive_without_the_program_is_refused(installer):
    installer.offer_gemini("1.6.3", tar_bytes([("readme", b"x")]))

    assert installer.install("gemini")["gemini"]["error"] == "archive_invalid"


def test_archive_over_the_size_limit_is_not_downloaded(installer):
    installer.limit_archives(20)

    assert installer.install("gemini")["gemini"]["error"] == "download_failed"
    assert downloads(installer) == []


def test_cut_download_is_continued_from_the_received_bytes(installer):
    installer.server.cut_at = 60
    assert installer.install("gemini")["gemini"]["error"] == "download_failed"
    installer.server.cut_at = None

    item = installer.install("gemini")["gemini"]

    assert (item["state"], item["received"]) == ("done", item["total"])
    assert archive_requests(installer) == [None, "bytes=60-"]


def test_download_that_was_complete_already_is_not_asked_for_again(installer):
    data = installer.offer_gemini("1.6.3")
    installer.server.cut_at = 60
    installer.install("gemini")
    downloads(installer)[0].write_bytes(data)

    assert installer.install("gemini")["gemini"]["state"] == "done"
    assert archive_requests(installer) == [None]


def test_rest_of_an_earlier_release_is_dropped(installer):
    installer.server.cut_at = 60
    installer.install("gemini")
    installer.offer_gemini("1.7.0")
    installer.install("gemini")

    assert len(downloads(installer)) == 1 and archive_requests(installer) == [None, None]


def test_cancelled_download_is_kept_and_continued(installer):
    installer.server.hold_at = 60
    job = tools_install.start_install(installer.data_dir, ["gemini"])
    wait.until(lambda: tools_install.get_install(installer.data_dir, job["id"])["items"][0]["received"] == 60, timeout=20)

    tools_install.cancel_install(job["id"])
    installer.server.gate.set()

    assert installer.finish(job)["state"] == "cancelled" and installer.view("gemini")["state"] == "missing"
    assert downloads(installer)[0].stat().st_size >= 60
    installer.server.hold_at = None
    assert installer.install("gemini")["gemini"]["state"] == "done"


def test_gemini_of_the_computer_is_left_alone(installer):
    installer.system("agy", "1.4.2")

    assert installer.install("gemini", reinstall=True)["gemini"]["state"] == "done"

    view = installer.view("gemini")
    assert (view["state"], view["version"], view["can_install"], view["can_remove"]) == ("system", "1.4.2", False, False)
    with pytest.raises(tools_install.ToolsError) as refused:
        tools_install.remove_tool(installer.data_dir, "gemini")
    assert refused.value.code == "not_managed" and installer.server.requests == []
