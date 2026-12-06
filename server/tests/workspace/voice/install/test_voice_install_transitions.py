"""Voice installs: the state transitions of an install job, and a retry after an interruption."""
import pytest

from testkit import wait

BASE = {"service": "fake-whisper", "model": "base"}


# ── state transitions of an install job ─────────────────────────────────────
#
#   queued ─▶ downloading ─▶ extracting ─▶ testing ─▶ complete        (reinstall ends the same way)
#      │           │                              └────▶ error          (self-test failed, engine did not start)
#      │           ├──────────────────────────────────▶ error            (damaged file, no network)
#      │           └─ cancel ─▶ cancelling ─▶ cancelled
#      └─────────────────────────────────────────────▶ error            (no room on the disk: nothing is downloaded)
#   a job file left unfinished by an earlier server is read back as interrupted; it never continues.

def damage_download(voice):
    url = voice.spec("fake-whisper", "base")["url"]
    voice.corrupt[url] = b"x" * len(voice.served[url])


def fail_self_test(voice):
    voice.transcript = "silence"


def lose_network(voice):
    voice.network_down = True


def fail_engine_start(voice):
    voice.fail_start()


def run_out_of_disk(voice):
    voice.fill_disk()


@pytest.mark.parametrize("setup, steps", [
    (None, ["queued", "downloading", "extracting", "testing", "complete"]),
    (fail_self_test, ["queued", "downloading", "extracting", "testing", "error"]),
    (fail_engine_start, ["queued", "downloading", "extracting", "testing", "error"]),
    (damage_download, ["queued", "downloading", "error"]),
    (lose_network, ["queued", "downloading", "error"]),
    (run_out_of_disk, ["queued", "error"]),
], ids=["success", "self-test-fails", "engine-does-not-start", "damaged-download", "no-network", "no-room-on-disk"])
def test_an_install_goes_through_the_steps_of_the_transition_table(client, voice, setup, steps):
    if setup:
        setup(voice)

    job = voice.install(client, "fake-whisper", "base")

    assert voice.install_steps(job["install_id"]) == steps
    assert job["step"] == steps[-1] and job["done"] is True


def test_a_reinstall_goes_through_the_same_steps_and_a_failed_one_ends_in_error(client, voice):
    voice.install(client, "fake-whisper", "base")

    done = voice.install(client, "fake-whisper", "base", reinstall=True)
    voice.fail_start()
    failed = voice.install(client, "fake-whisper", "base", reinstall=True)

    assert voice.install_steps(done["install_id"]) == ["queued", "downloading", "extracting", "testing", "complete"]
    assert voice.install_steps(failed["install_id"]) == ["queued", "downloading", "extracting", "testing", "error"]


def test_a_cancelled_install_passes_through_cancelling(client, voice):
    voice.hold_downloads()
    install_id = client.post("/api/v1/voice/installs", json=BASE).json()["install_id"]
    wait.until(lambda: voice.requests, message="the download did not start")

    client.delete(f"/api/v1/voice/installs/{install_id}")
    voice.release_downloads()
    voice.finish(client, install_id)

    assert voice.install_steps(install_id) == ["queued", "downloading", "cancelling", "cancelled"]


@pytest.mark.parametrize("make_final", [damage_download, fail_self_test], ids=["error", "self-test-error"])
def test_a_finished_job_never_changes_again(client, voice, make_final):
    make_final(voice)
    job = voice.install(client, "fake-whisper", "base")

    cancelled = client.delete(f"/api/v1/voice/installs/{job['install_id']}")
    read_back = client.get(f"/api/v1/voice/installs/{job['install_id']}")

    assert cancelled.json() == read_back.json() == job
    assert voice.install_steps(job["install_id"])[-1] == "error"


def test_an_install_without_room_on_the_disk_fails_before_it_downloads_anything(client, voice):
    voice.fill_disk()

    job = voice.install(client, "fake-whisper", "base")

    assert (job["step"], job["done"], job["error"]["code"]) == ("error", True, "voice_disk_full")
    assert client.get(f"/api/v1/voice/installs/{job['install_id']}").json() == job
    assert voice.install_steps(job["install_id"]) == ["queued", "error"]
    assert voice.requests == [] and not voice.model_file("fake-whisper", "base").exists()
    assert voice.config() == {"enabled": False, "default": None}


# ── retry after an interruption ─────────────────────────────────────────────

def test_an_install_cancelled_midway_can_be_started_again_and_completes(client, voice):
    voice.hold_downloads()
    first = client.post("/api/v1/voice/installs", json=BASE).json()["install_id"]
    wait.until(lambda: voice.requests, message="the download did not start")
    client.delete(f"/api/v1/voice/installs/{first}")
    voice.release_downloads()
    cancelled = voice.finish(client, first)

    retried = voice.install(client, "fake-whisper", "base")

    assert cancelled["step"] == "cancelled" and retried["install_id"] != first
    assert voice.install_steps(retried["install_id"]) == ["queued", "downloading", "extracting", "testing", "complete"]
    assert voice.model_file("fake-whisper", "base").read_bytes() == b"base-model" and voice.config()["default"] == BASE
    assert client.get(f"/api/v1/voice/installs/{first}").json()["step"] == "cancelled"


def test_an_install_interrupted_by_a_restart_resumes_its_partial_download_when_it_is_retried(client, voice):
    unfinished = "vi_" + "a" * 32
    voice.write_job_file(unfinished)
    url = voice.spec("fake-whisper", "base")["url"]
    cache = voice.root / "downloads" / "fake-whisper"
    cache.mkdir(parents=True)
    (cache / "base.bin.part").write_bytes(voice.served[url][:4])

    interrupted = client.get(f"/api/v1/voice/installs/{unfinished}").json()
    retried = voice.install(client, "fake-whisper", "base")

    assert (interrupted["step"], interrupted["done"], interrupted["error"]["code"]) == ("interrupted", True, "voice_install_interrupted")
    assert (url, "bytes=4-") in voice.requests
    assert voice.install_steps(retried["install_id"]) == ["queued", "downloading", "extracting", "testing", "complete"]
    assert voice.model_file("fake-whisper", "base").read_bytes() == b"base-model" and not (cache / "base.bin.part").exists()
    assert voice.config() == {"enabled": True, "default": BASE}
    assert client.get(f"/api/v1/voice/installs/{unfinished}").json()["step"] == "interrupted"
