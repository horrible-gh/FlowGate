"""Verified downloads, local-folder fetches and bounded archive extraction (voice.download)."""
import os
import threading

import pytest

from flowgate.workspace.voice import download
from flowgate.workspace.voice.errors import VoiceError
from testkit.fakes.workspace_voice import artifact_spec, tar_archive, zip_archive

DATA = bytes(range(256)) * 4   # 1 KiB


@pytest.fixture
def cancel():
    return threading.Event()


@pytest.fixture
def served(voice):
    """The pinned spec of ``DATA`` with its bytes available from the fake download source."""
    spec = artifact_spec("model.bin", DATA)
    voice.served[spec["url"]] = DATA
    return spec


def fetch(spec, folder, cancel, **kwargs):
    calls = []
    path = download.fetch(spec, folder, cancel, lambda done, size: calls.append((done, size)), **kwargs)
    return path, calls


def failure(call, *args, **kwargs) -> VoiceError:
    with pytest.raises(VoiceError) as caught:
        call(*args, **kwargs)
    return caught.value


# ── verify and check_cancel ─────────────────────────────────────────────────

def test_verify_accepts_only_a_file_with_the_pinned_size_and_digest(tmp_path):
    spec, path = artifact_spec("a.bin", DATA), tmp_path / "a.bin"
    assert download.verify(path, spec) is False

    path.write_bytes(DATA)
    assert download.verify(path, spec) is True
    assert download.verify(path, {**spec, "size_bytes": len(DATA) + 1}) is False
    assert download.verify(path, {**spec, "sha256": "0" * 64}) is False
    path.write_bytes(b"X" * len(DATA))
    assert download.verify(path, spec) is False


def test_verify_rejects_a_symbolic_link_and_a_file_below_one(tmp_path):
    spec = artifact_spec("a.bin", DATA)
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "a.bin").write_bytes(DATA)
    (tmp_path / "link.bin").symlink_to(tmp_path / "real" / "a.bin")
    (tmp_path / "linked").symlink_to(tmp_path / "real")

    assert download.verify(tmp_path / "real" / "a.bin", spec) is True
    assert download.verify(tmp_path / "link.bin", spec) is False
    assert download.verify(tmp_path / "linked" / "a.bin", spec) is False


def test_check_cancel_raises_only_once_cancellation_was_requested(cancel):
    assert download.check_cancel(cancel) is None
    cancel.set()

    error = failure(download.check_cancel, cancel)

    assert (error.code, error.status_code) == ("voice_install_cancelled", 409)


# ── fetch from the network ──────────────────────────────────────────────────

def test_fetch_downloads_verifies_and_publishes_the_file(voice, served, cancel, tmp_path):
    path, calls = fetch(served, tmp_path, cancel)

    assert path == tmp_path / "model.bin" and path.read_bytes() == DATA
    assert not (tmp_path / "model.bin.part").exists() and calls[-1] == (len(DATA), len(DATA))
    assert voice.requests == [(served["url"], None)]


def test_fetch_reuses_a_verified_cached_file_without_the_network(voice, served, cancel, tmp_path):
    (tmp_path / "model.bin").write_bytes(DATA)

    path, calls = fetch(served, tmp_path, cancel)

    assert path.read_bytes() == DATA and calls == [(len(DATA), len(DATA))] and voice.requests == []


def test_fetch_resumes_a_partial_file_with_a_range_request(voice, served, cancel, tmp_path):
    (tmp_path / "model.bin.part").write_bytes(DATA[:300])

    path, _ = fetch(served, tmp_path, cancel)

    assert voice.requests == [(served["url"], "bytes=300-")]
    assert path.read_bytes() == DATA and not (tmp_path / "model.bin.part").exists()


def test_fetch_restarts_instead_of_appending_when_the_server_ignores_the_range(voice, served, cancel, tmp_path):
    (tmp_path / "model.bin.part").write_bytes(DATA[:300])
    voice.ignore_range = True

    path, _ = fetch(served, tmp_path, cancel)

    assert path.read_bytes() == DATA


def test_fetch_refuses_a_range_answer_that_does_not_match_the_request(voice, served, cancel, tmp_path):
    (tmp_path / "model.bin.part").write_bytes(DATA[:300])
    voice.content_range = "bytes 0-1/99"

    error = failure(fetch, served, tmp_path, cancel)

    assert (error.code, error.status_code) == ("voice_download_range_invalid", 502)


@pytest.mark.parametrize("damage, code", [("same-size", "voice_sha256_mismatch"), ("longer", "voice_download_size_mismatch")])
def test_fetch_never_publishes_a_download_that_differs_from_the_catalog(voice, served, cancel, tmp_path, damage, code):
    voice.corrupt[served["url"]] = b"X" * len(DATA) if damage == "same-size" else DATA + b"!"

    error = failure(fetch, served, tmp_path, cancel)

    assert error.code == code and not (tmp_path / "model.bin").exists()
    assert code != "voice_sha256_mismatch" or not (tmp_path / "model.bin.part").exists()


def test_fetch_reports_an_unexpected_http_status(voice, served, cancel, tmp_path):
    voice.response_status = 404

    error = failure(fetch, served, tmp_path, cancel)

    assert (error.code, error.status_code) == ("voice_download_failed", 502)


def test_fetch_discards_a_complete_but_wrong_partial_file_and_downloads_again(voice, served, cancel, tmp_path):
    (tmp_path / "model.bin.part").write_bytes(b"X" * len(DATA))

    path, _ = fetch(served, tmp_path, cancel)

    assert path.read_bytes() == DATA and voice.requests == [(served["url"], None)]


def test_fetch_publishes_a_complete_correct_partial_file_without_the_network(voice, served, cancel, tmp_path):
    (tmp_path / "model.bin.part").write_bytes(DATA)

    path, _ = fetch(served, tmp_path, cancel)

    assert path.read_bytes() == DATA and voice.requests == []


def test_fetch_after_cancellation_does_not_touch_the_network(voice, served, cancel, tmp_path):
    cancel.set()

    error = failure(fetch, served, tmp_path, cancel)

    assert error.code == "voice_install_cancelled" and voice.requests == []


def test_fetch_cancelled_mid_download_keeps_the_partial_file_for_a_later_resume(voice, cancel, tmp_path):
    big = bytes(range(256)) * 6144   # 1.5 MiB: two chunks
    spec = artifact_spec("big.bin", big)
    voice.served[spec["url"]] = big

    error = failure(download.fetch, spec, tmp_path, cancel, lambda done, size: cancel.set())

    partial = tmp_path / "big.bin.part"
    assert error.code == "voice_install_cancelled" and partial.stat().st_size == 1024 * 1024
    path, _ = fetch(spec, tmp_path, threading.Event())
    assert voice.requests[-1][1] == "bytes=1048576-" and path.read_bytes() == big


# ── fetch from a local folder ───────────────────────────────────────────────

def test_local_fetch_copies_a_verified_file_and_never_uses_the_network(voice, served, cancel, tmp_path):
    source = tmp_path / "bundle" / "sub" / "model.bin"
    source.parent.mkdir(parents=True)
    source.write_bytes(DATA)

    path, calls = fetch(served, tmp_path / "cache", cancel, from_dir=tmp_path / "bundle")

    assert path.read_bytes() == DATA and source.read_bytes() == DATA and voice.requests == []
    assert calls[-1] == (len(DATA), len(DATA))


@pytest.mark.parametrize("content", [None, b"X" * len(DATA)], ids=["missing", "tampered"])
def test_local_fetch_refuses_a_missing_or_changed_file(voice, served, cancel, tmp_path, content):
    (tmp_path / "bundle").mkdir()
    if content is not None:
        (tmp_path / "bundle" / "model.bin").write_bytes(content)

    error = failure(fetch, served, tmp_path / "cache", cancel, from_dir=tmp_path / "bundle")

    assert (error.code, error.status_code) == ("voice_offline_file_invalid", 422) and voice.requests == []


def test_local_fetch_rebuilds_an_unpacked_bundle_from_its_pinned_members(cancel, tmp_path):
    exe = artifact_spec("engine.exe", b"exe-bytes", relative_path="Release/engine.exe", executable=True)
    dll = artifact_spec("engine.dll", b"dll-bytes", relative_path="Release/engine.dll")
    spec = artifact_spec("bundle.zip", b"the archive itself is not supplied", expanded=[exe, dll])
    (tmp_path / "bundle").mkdir()
    (tmp_path / "bundle" / "engine.exe").write_bytes(b"exe-bytes")
    (tmp_path / "bundle" / "engine.dll").write_bytes(b"dll-bytes")

    path, _ = fetch(spec, tmp_path / "cache", cancel, from_dir=tmp_path / "bundle")

    assert path == tmp_path / "cache" / "bundle.zip.expanded"
    assert (path / "Release" / "engine.dll").read_bytes() == b"dll-bytes"
    assert os.access(path / "Release" / "engine.exe", os.X_OK) and not os.access(path / "Release" / "engine.dll", os.X_OK)


def test_local_fetch_refuses_an_unpacked_bundle_with_a_member_missing(cancel, tmp_path):
    exe = artifact_spec("engine.exe", b"exe-bytes", relative_path="Release/engine.exe")
    spec = artifact_spec("bundle.zip", b"x", expanded=[exe])
    (tmp_path / "bundle").mkdir()

    error = failure(fetch, spec, tmp_path / "cache", cancel, from_dir=tmp_path / "bundle")

    assert error.code == "voice_offline_file_invalid"


# ── extract ─────────────────────────────────────────────────────────────────

def archive_file(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_extract_unpacks_a_tar_keeps_execute_bits_and_skips_excluded_parts(cancel, tmp_path):
    entries = [("app/bin/run", b"#!run"), ("app/readme.txt", b"hi"), ("skipme/x.txt", b"no"), ("app/empty", None, "dir")]
    archive = archive_file(tmp_path, "a.tar.gz", tar_archive(entries))

    download.extract(archive, tmp_path / "out", cancel, excluded_parts=("skipme",))

    assert (tmp_path / "out" / "app" / "readme.txt").read_bytes() == b"hi" and (tmp_path / "out" / "app" / "empty").is_dir()
    assert os.access(tmp_path / "out" / "app" / "bin" / "run", os.X_OK) and not (tmp_path / "out" / "skipme").exists()


def test_extract_unpacks_a_zip_and_skips_excluded_parts(cancel, tmp_path):
    archive = archive_file(tmp_path, "a.zip", zip_archive({"a/b.txt": b"1", "docs/c.txt": b"2"}))

    download.extract(archive, tmp_path / "out", cancel, excluded_parts=("docs",))

    assert (tmp_path / "out" / "a" / "b.txt").read_bytes() == b"1" and not (tmp_path / "out" / "docs").exists()


@pytest.mark.parametrize("kind", ["tar", "zip"])
@pytest.mark.parametrize("name", ["../evil.txt", "/abs.txt", "a/../../b.txt", "C:evil.txt"])
def test_extract_rejects_members_that_could_leave_the_folder(cancel, tmp_path, kind, name):
    if kind == "tar":
        archive = archive_file(tmp_path, "a.tar.gz", tar_archive([(name, b"x")]))
    else:
        archive = archive_file(tmp_path, "a.zip", zip_archive({name: b"x"}, raw_names=True))

    error = failure(download.extract, archive, tmp_path / "out", cancel)

    assert (error.code, error.status_code) == ("voice_archive_invalid", 422) and not (tmp_path / "evil.txt").exists()


def test_extract_turns_a_link_to_a_member_of_the_same_archive_into_a_copy(cancel, tmp_path):
    entries = [("lib/libx.so.1", b"elf"), ("lib/libx.so", None, "sym", "libx.so.1")]
    archive = archive_file(tmp_path, "a.tar.gz", tar_archive(entries))

    download.extract(archive, tmp_path / "out", cancel)

    link = tmp_path / "out" / "lib" / "libx.so"
    assert link.read_bytes() == b"elf" and not link.is_symlink()


@pytest.mark.parametrize("entries", [
    [("a", b"x"), ("lnk", None, "sym", "../../etc/passwd")],
    [("a", b"x"), ("lnk", None, "sym", "nothere")],
    [("p", None, "sym", "q"), ("q", None, "sym", "p")],
], ids=["outside", "missing-target", "circular"])
def test_extract_rejects_links_that_do_not_resolve_inside_the_archive(cancel, tmp_path, entries):
    archive = archive_file(tmp_path, "a.tar.gz", tar_archive(entries))

    error = failure(download.extract, archive, tmp_path / "out", cancel)

    assert error.code == "voice_archive_invalid"


def test_extract_stops_when_cancelled(cancel, tmp_path):
    archive = archive_file(tmp_path, "a.zip", zip_archive({"a.txt": b"1"}))
    cancel.set()

    error = failure(download.extract, archive, tmp_path / "out", cancel)

    assert error.code == "voice_install_cancelled"


@pytest.mark.parametrize("name, expected", [("a.zip", True), ("a.tar", True), ("a.tar.bz2", True), ("a.tgz", True),
                                            ("a.tar.xz", True), ("a.bin", False), ("a.zip.part", False)])
def test_is_archive_goes_by_the_file_name(tmp_path, name, expected):
    assert download.is_archive(tmp_path / name) is expected
