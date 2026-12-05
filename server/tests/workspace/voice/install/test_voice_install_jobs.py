"""Voice installs: a running job (progress, conflict, cancel) and GET /voice/installs/{id}."""
import pytest

from testkit import wait

BASE = {"service": "fake-whisper", "model": "base"}
UNKNOWN_ID = "vi_" + "0" * 32


# ── running installs: progress, conflict and cancel ─────────────────────────

def test_a_second_install_while_one_runs_is_refused_and_the_first_reports_progress(client, voice):
    voice.hold_downloads()
    first = client.post("/api/v1/voice/installs", json=BASE)
    install_id = first.json()["install_id"]
    running = client.get(f"/api/v1/voice/installs/{install_id}")
    second = client.post("/api/v1/voice/installs", json={"service": "fake-whisper", "model": "tiny"})
    status = client.get("/api/v1/voice/status")
    voice.release_downloads()

    job = voice.finish(client, install_id)

    assert running.status_code == 200 and running.json()["done"] is False
    assert second.status_code == 409 and second.json()["error"]["code"] == "voice_install_in_progress"
    assert status.json()["state"] == "installing" and job["step"] == "complete"


def test_cancelling_an_install_stops_it_and_installs_nothing(client, voice):
    voice.hold_downloads()
    install_id = client.post("/api/v1/voice/installs", json=BASE).json()["install_id"]
    wait.until(lambda: voice.requests, message="the download did not start")

    response = client.delete(f"/api/v1/voice/installs/{install_id}")
    voice.release_downloads()
    job = voice.finish(client, install_id)

    assert response.status_code == 200 and response.json()["step"] == "cancelling"
    assert (job["step"], job["error"]["code"]) == ("cancelled", "voice_install_cancelled")
    assert not voice.model_file("fake-whisper", "base").exists() and voice.config()["default"] is None


def test_cancelling_a_finished_install_returns_it_unchanged(client, voice):
    job = voice.install(client, "fake-whisper", "base")

    response = client.delete(f"/api/v1/voice/installs/{job['install_id']}")

    assert response.status_code == 200 and (response.json()["step"], response.json()["done"]) == ("complete", True)


def test_cancel_by_an_ordinary_user_or_of_an_unknown_install_is_refused(client, worker_client, voice):
    refused = worker_client.delete(f"/api/v1/voice/installs/{UNKNOWN_ID}")
    missing = client.delete(f"/api/v1/voice/installs/{UNKNOWN_ID}")

    assert refused.status_code == 403 and refused.json()["error"]["code"] == "voice_admin_required"
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "voice_install_not_found"


# ── GET /voice/installs/{id} ────────────────────────────────────────────────

@pytest.mark.parametrize("install_id", ["nope", "vi_zz", UNKNOWN_ID])
def test_unknown_install_is_not_found(client, voice, install_id):
    response = client.get(f"/api/v1/voice/installs/{install_id}")

    assert response.status_code == 404 and response.json()["error"]["code"] == "voice_install_not_found"


def test_install_status_for_an_ordinary_user_is_refused(worker_client, voice):
    response = worker_client.get(f"/api/v1/voice/installs/{UNKNOWN_ID}")

    assert response.status_code == 403 and response.json()["error"]["code"] == "voice_admin_required"


def test_jobs_left_on_disk_by_an_earlier_server_are_read_back(client, voice):
    unfinished, finished = "vi_" + "a" * 32, "vi_" + "b" * 32
    voice.write_job_file(unfinished)
    voice.write_job_file(finished, done=True, step="complete")

    interrupted = client.get(f"/api/v1/voice/installs/{unfinished}")
    kept = client.get(f"/api/v1/voice/installs/{finished}")

    assert (interrupted.json()["done"], interrupted.json()["step"]) == (True, "interrupted")
    assert interrupted.json()["error"]["code"] == "voice_install_interrupted"
    assert (kept.status_code, kept.json()["step"], kept.json()["error"]) == (200, "complete", None)
