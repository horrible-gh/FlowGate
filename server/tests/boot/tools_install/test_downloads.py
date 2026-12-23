"""Downloads of the tool installer: verified, continued after an interruption, never half used; and the archives it refuses."""
import os
import tarfile

import pytest

import tools_install
from testkit import wait
from testkit.fakes.tools_install import tar_bytes, zip_bytes

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")


def partial_file(installer):
    return next(iter((installer.tools_dir / ".downloads").glob("*.part")), None)


def test_cut_download_is_continued_from_the_received_bytes(installer):
    installer.server.cut_at = 100
    assert installer.install("node")["node"]["error"] == "download_failed"
    assert partial_file(installer).stat().st_size == 100

    installer.server.cut_at = None
    assert installer.install("node")["node"]["state"] == "done"

    assert [wanted for _path, wanted in installer.server.requests] == [None, "bytes=100-"]
    assert list((installer.tools_dir / ".downloads").iterdir()) == []


def test_server_that_ignores_the_range_starts_the_file_over(installer):
    installer.server.cut_at = 100
    installer.install("node")
    installer.server.cut_at, installer.server.ignore_range = None, True

    assert installer.install("node")["node"]["state"] == "done"


def test_wrong_checksum_is_refused_and_the_file_dropped(installer):
    name, data = next(iter(installer.server.files.items()))
    installer.server.files[name] = data[:-1] + bytes([data[-1] ^ 1])

    item = installer.install("node")["node"]

    assert (item["error"], item["stage"]) == ("checksum_mismatch", "verify")
    assert partial_file(installer) is None
    assert installer.view("node")["state"] == "failed"
    installer.server.files[name] = data
    assert installer.install("node")["node"]["state"] == "done"


def test_cancelled_download_is_kept_and_continued(installer):
    installer.server.hold_at, installer.server.cut_at = 60, 80
    job = tools_install.start_install(installer.data_dir, ["node", "claude"])
    running = wait.until(lambda: (view := tools_install.get_install(installer.data_dir, job["id"]))["items"][0]["received"]
                         == 60 and view, timeout=20)
    assert (running["state"], running["cancellable"], running["items"][0]["stage"]) == ("running", True, "download")

    tools_install.cancel_install(job["id"])
    installer.server.gate.set()

    done = installer.finish(job)
    assert done["state"] == "cancelled"
    assert [(item["state"], item["error"]) for item in done["items"]] == [("cancelled", None), ("cancelled", None)]
    received = partial_file(installer).stat().st_size
    assert received in (60, 80)
    assert installer.view("node")["state"] == "missing"
    installer.server.hold_at = installer.server.cut_at = None
    assert installer.install("node")["node"]["state"] == "done"
    assert installer.server.requests[-1][1] == f"bytes={received}-"


@pytest.mark.parametrize("silence", ["no answer", "no more data", "closed connection"])
def test_cancel_wins_when_the_waiting_download_then_fails(installer, silence):
    name, data = next(iter(installer.server.files.items()))
    downloads = installer.tools_dir / ".downloads"
    downloads.mkdir(parents=True)
    (downloads / (name + ".part")).write_bytes(data[:60])
    server, received = installer.server, 60 if silence == "no answer" else 100
    server.hold_answer = silence == "no answer"
    server.hold_at = server.cut_at = 40
    if silence != "closed connection":
        installer.network_timeout(3)
    job = tools_install.start_install(installer.data_dir, ["node"])
    wait.until(lambda: server.requests and tools_install.get_install(
        installer.data_dir, job["id"])["items"][0]["received"] == (100 if received == 100 else 0), timeout=20)

    assert tools_install.cancel_install(job["id"])["cancellable"] is False
    if silence == "closed connection":
        server.gate.set()

    done = installer.finish(job)
    assert (done["state"], done["items"][0]["state"], done["items"][0]["error"]) == ("cancelled", "cancelled", None)
    assert installer.installed_json()["tools"]["node"]["error"] is None
    assert installer.view("node")["state"] == "missing"
    assert partial_file(installer).read_bytes() == data[:received]
    server.hold_answer, server.hold_at, server.cut_at = False, None, None
    assert installer.install("node")["node"]["state"] == "done"
    assert server.requests[-1][1] == f"bytes={received}-"


def test_finished_or_unknown_job_cannot_be_cancelled(installer):
    job = installer.finish(tools_install.start_install(installer.data_dir, ["node"]))

    for install_id, code, status in ((job["id"], "not_cancellable", 409), ("other", "install_not_found", 404)):
        with pytest.raises(tools_install.ToolsError) as refused:
            tools_install.cancel_install(install_id)
        assert (refused.value.code, refused.value.status) == (code, status)


NODE = ("n/bin/node", b"#!/bin/sh\necho v20.1.0\n")
BAD_ARCHIVES = {
    "parent folder": ("a.tar.gz", tar_bytes([NODE, ("n/../../evil", b"x")])),
    "absolute path": ("a.tar.gz", tar_bytes([NODE, ("/evil", b"x")])),
    "absolute link": ("a.tar.gz", tar_bytes([NODE, ("n/link", None, tarfile.SYMTYPE, "/etc/passwd")])),
    "link out of the archive": ("a.tar.gz", tar_bytes([NODE, ("n/link", None, tarfile.SYMTYPE, "../../evil")])),
    "link to nothing": ("a.tar.gz", tar_bytes([NODE, ("n/link", None, tarfile.SYMTYPE, "gone")])),
    "link in a loop": ("a.tar.gz", tar_bytes([NODE, ("n/link", None, tarfile.SYMTYPE, "link")])),
    "link below a link": ("a.tar.gz", tar_bytes([
        NODE, ("n/a/b/up", None, tarfile.SYMTYPE, "../../.."), ("n/a/b/up/x/evil", None, tarfile.SYMTYPE, "../../../n")])),
    "link chain that climbs": ("a.tar.gz", tar_bytes([
        NODE, ("n/a/b/up", None, tarfile.SYMTYPE, "../../.."), ("out", None, tarfile.SYMTYPE, "n/a/b/up/../..")])),
    "file at the place of a link": ("a.tar.gz", tar_bytes([
        NODE, ("n/link", None, tarfile.SYMTYPE, "bin"), ("n/link/evil", b"x")])),
    "hard link": ("a.tar.gz", tar_bytes([NODE, ("n/hard", None, tarfile.LNKTYPE, "n/bin/node")])),
    "device": ("a.tar.gz", tar_bytes([NODE, ("n/pipe", None, tarfile.FIFOTYPE, "")])),
    "zip with a parent folder": ("a.zip", zip_bytes([NODE, ("../evil", b"x")])),
    "zip with a link out": ("a.zip", zip_bytes([NODE, ("n/link", b"../../evil", "link")])),
    "not an archive": ("a.tar.gz", b"plain text"),
}


@pytest.mark.parametrize("case", sorted(BAD_ARCHIVES))
def test_dangerous_archive_is_refused(installer, case):
    filename, data = BAD_ARCHIVES[case]
    installer.offer("node", "20.1.0", filename, data, "n")

    item = installer.install("node")["node"]

    assert (item["stage"], item["error"]) == ("extract", "archive_invalid")
    assert not (installer.tools_dir / "node").exists()
    assert list(installer.folder.rglob("evil")) == []


def test_archive_that_unpacks_to_too_much_is_refused(installer):
    installer.limit_archives(1000)
    installer.offer("node", "20.1.0", "a.tar.gz", tar_bytes([NODE, ("n/big", b"0" * 2000)]), "n")

    assert installer.install("node")["node"]["error"] == "archive_invalid"


def test_links_inside_the_archive_stay_links(installer):
    installer.offer("node", "20.1.0", "a.zip", zip_bytes([NODE, ("n/bin/nodejs", b"node", "link")]), "n")

    assert installer.install("node")["node"]["state"] == "done"
    assert os.readlink(installer.tools_dir / "node" / "bin" / "nodejs") == "node"
