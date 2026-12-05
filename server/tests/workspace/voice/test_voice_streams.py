"""Live transcription: POST /voice/streams, POST /voice/streams/{id}/chunks, DELETE /voice/streams/{id}."""
import pytest

from flowgate.workspace.voice import streams

PCM = b"\0" * 3200            # 0.1 second of mono PCM16 at 16 kHz
FIVE_SECONDS = b"\0" * 160000
NO_SUCH_STREAM = "vs_" + "0" * 32


def code(response):
    return response.json()["error"]["code"]


def begin(client):
    response = client.post("/api/v1/voice/streams", json={})
    assert response.status_code == 200, response.json()
    return response.json()["stream_id"]


def send(client, stream_id, index, data=PCM, **params):
    return client.post(f"/api/v1/voice/streams/{stream_id}/chunks", params={"index": index, **params},
                       files={"file": ("chunk.pcm", data, "application/octet-stream")})


@pytest.fixture
def live(voice):
    """An installed, switched-on model that can stream."""
    voice.ready("sherpa-onnx", "stream-ko")
    return voice


# ── POST /voice/streams ─────────────────────────────────────────────────────

def test_start_opens_a_session_on_the_default_model(client, live):
    response = client.post("/api/v1/voice/streams", json={})

    body = response.json()
    assert response.status_code == 200 and body["ok"] is True and body["stream_id"].startswith("vs_")
    assert {key: body[key] for key in ("sample_rate", "channels", "format", "max_seconds", "service", "model")} == {
        "sample_rate": 16000, "channels": 1, "format": "pcm_s16le", "max_seconds": 120,
        "service": "sherpa-onnx", "model": "stream-ko"}
    assert live.stream_runtimes[0].started == ("sherpa-onnx", "stream-ko")
    assert live.stream_runtimes[0].requests == [("/start", 0)] and len(live.timers) == 1


def test_start_uses_the_model_named_in_the_request(client, live):
    live.mark_installed("sherpa-onnx", "stream-load")

    response = client.post("/api/v1/voice/streams", json={"service": "sherpa-onnx", "model": "stream-load"})

    assert response.status_code == 200 and response.json()["model"] == "stream-load"
    assert live.stream_runtimes[0].started == ("sherpa-onnx", "stream-load.bin")


def test_start_without_credentials_is_refused(api_client, live):
    assert api_client().post("/api/v1/voice/streams", json={}).status_code == 401


@pytest.mark.parametrize("body", [{"extra": 1}, {"service": 1}, {"model": ["x"]}])
def test_start_with_a_malformed_body_is_rejected(client, live, body):
    response = client.post("/api/v1/voice/streams", json=body)

    assert response.status_code == 422


def test_start_while_voice_is_off_is_refused(client, voice):
    voice.mark_installed("sherpa-onnx", "stream-ko")
    voice.configure(default=("sherpa-onnx", "stream-ko"))

    response = client.post("/api/v1/voice/streams", json={})

    assert response.status_code == 409 and code(response) == "voice_disabled"


def test_start_without_a_default_model_is_refused(client, voice):
    voice.configure(enabled=True)

    response = client.post("/api/v1/voice/streams", json={})

    assert response.status_code == 409 and code(response) == "voice_not_installed"


def test_start_with_a_model_that_cannot_stream_is_refused(client, voice):
    voice.ready("fake-whisper", "base")

    response = client.post("/api/v1/voice/streams", json={})

    assert response.status_code == 422 and code(response) == "voice_realtime_unsupported"


def test_start_while_an_install_runs_is_refused(client, live):
    live.hold_downloads()
    install_id = client.post("/api/v1/voice/installs", json={"service": "fake-whisper", "model": "tiny"}).json()["install_id"]

    response = client.post("/api/v1/voice/streams", json={})
    live.release_downloads()
    live.finish(client, install_id)

    assert response.status_code == 409 and code(response) == "voice_install_in_progress"


def test_start_stops_the_worker_when_it_does_not_come_up(client, live):
    live.fail_stream_start()

    response = client.post("/api/v1/voice/streams", json={})

    assert response.status_code == 503 and code(response) == "voice_module_unavailable"
    assert live.stream_runtimes[0].stopped is True


def test_start_waits_for_an_idle_session_to_expire_and_then_takes_its_place(client, live):
    first = begin(client)

    second = client.post("/api/v1/voice/streams", json={})
    stale = send(client, first, 0)

    assert second.status_code == 200 and second.json()["stream_id"] != first
    assert live.stream_runtimes[0].stopped is True and stale.status_code == 404


def test_start_is_refused_as_busy_when_the_active_session_is_still_in_use_after_130_seconds(client, live):
    first = begin(client)
    user_id, sent = client.user["user_id"], []

    def keep_alive():
        sent.append(streams.chunk(first, user_id, PCM, len(sent))["next_chunk"])   # every wait touches the session

    live.on_wait = keep_alive
    response = client.post("/api/v1/voice/streams", json={})
    live.on_wait = None

    assert response.status_code == 409 and code(response) == "voice_busy"
    assert len(sent) >= 130 and len(live.stream_runtimes) == 1 and live.stream_runtimes[0].stopped is False
    assert send(client, first, len(sent)).status_code == 200


def test_start_is_refused_once_the_server_began_shutting_down(client, live):
    begin(client)

    streams.shutdown()
    response = client.post("/api/v1/voice/streams", json={})

    assert response.status_code == 409 and code(response) == "voice_disabled"
    assert live.stream_runtimes[0].stopped is True


# ── POST /voice/streams/{id}/chunks ─────────────────────────────────────────

def test_chunks_are_fed_in_order_and_answered_with_the_partial_text(client, live):
    stream_id = begin(client)

    first = client.post(f"/api/v1/voice/streams/{stream_id}/chunks", params={"index": 0},
                        files={"file": ("chunk.pcm", PCM, "application/octet-stream")})
    second = client.post(f"/api/v1/voice/streams/{stream_id}/chunks", params={"index": 1},
                         files={"file": ("chunk.pcm", PCM, "application/octet-stream")})

    assert first.status_code == 200 and second.status_code == 200
    assert (first.json()["text"], first.json()["final"], first.json()["next_chunk"]) == ("partial text", False, 1)
    assert (second.json()["next_chunk"], second.json()["service"], second.json()["model"]) == (2, "sherpa-onnx", "stream-ko")
    assert isinstance(first.json()["elapsed_ms"], int)
    assert live.stream_runtimes[0].requests == [("/start", 0), ("/chunk", 3200), ("/chunk", 3200)]


def test_the_final_chunk_returns_the_final_text_and_ends_the_session(client, live):
    stream_id = begin(client)

    response = send(client, stream_id, 0, final="true")
    after = send(client, stream_id, 1)

    assert response.status_code == 200 and (response.json()["text"], response.json()["final"]) == ("final text", True)
    assert live.stream_runtimes[0].requests[-1] == ("/finish", 3200) and live.stream_runtimes[0].stopped is True
    assert after.status_code == 404


def test_a_chunk_out_of_order_is_a_conflict_and_keeps_the_session(client, live):
    stream_id = begin(client)

    skipped = send(client, stream_id, 1)
    assert send(client, stream_id, 0).status_code == 200
    repeated = send(client, stream_id, 0)

    assert skipped.status_code == repeated.status_code == 409
    assert code(skipped) == code(repeated) == "voice_chunk_out_of_order"


@pytest.mark.parametrize("data", [b"\0" * 3, b"\0" * 160002], ids=["odd-length", "over-five-seconds"])
def test_a_chunk_that_is_not_mono_pcm16_within_five_seconds_is_refused(client, live, data):
    stream_id = begin(client)

    response = send(client, stream_id, 0, data)

    assert response.status_code == 422 and code(response) == "voice_invalid_pcm"
    assert send(client, stream_id, 0).status_code == 200


def test_a_chunk_request_with_missing_or_invalid_fields_is_rejected(client, live):
    stream_id = begin(client)
    file = {"file": ("chunk.pcm", PCM, "application/octet-stream")}

    no_index = client.post(f"/api/v1/voice/streams/{stream_id}/chunks", files=file)
    negative = client.post(f"/api/v1/voice/streams/{stream_id}/chunks", params={"index": -1}, files=file)
    no_file = client.post(f"/api/v1/voice/streams/{stream_id}/chunks", params={"index": 0})

    assert no_index.status_code == negative.status_code == no_file.status_code == 422


def test_a_chunk_for_another_users_or_an_unknown_stream_is_not_found(client, other_client, live):
    stream_id = begin(client)

    foreign = send(other_client, stream_id, 0)
    unknown = send(client, NO_SUCH_STREAM, 0)

    assert foreign.status_code == unknown.status_code == 404
    assert code(foreign) == code(unknown) == "voice_stream_not_found"
    assert send(client, stream_id, 0).status_code == 200


def test_a_chunk_without_credentials_is_refused(api_client, live):
    response = send(api_client(), NO_SUCH_STREAM, 0)

    assert response.status_code == 401


def test_two_minutes_of_audio_are_accepted_and_the_next_chunk_ends_the_session(client, live):
    stream_id = begin(client)
    for index in range(24):
        assert send(client, stream_id, index, FIVE_SECONDS).status_code == 200

    response = send(client, stream_id, 24, FIVE_SECONDS)

    assert response.status_code == 422 and code(response) == "voice_duration_exceeded"
    assert live.stream_runtimes[0].stopped is True and send(client, stream_id, 24).status_code == 404


def test_a_worker_that_dies_mid_stream_ends_the_session(client, live):
    stream_id = begin(client)
    live.stream_broken = True

    response = send(client, stream_id, 0)

    assert response.status_code == 503 and code(response) == "voice_module_unavailable"
    assert live.stream_runtimes[0].stopped is True and send(client, stream_id, 0).status_code == 404


def test_a_session_idle_for_over_thirty_seconds_expires(client, live):
    stream_id = begin(client)

    live.advance(31)
    response = send(client, stream_id, 0)

    assert response.status_code == 404 and live.stream_runtimes[0].stopped is True


def test_a_session_expires_after_150_seconds_even_when_it_is_used(client, live):
    stream_id = begin(client)
    for index in range(5):
        live.advance(29)
        assert send(client, stream_id, index).status_code == 200

    live.advance(29)
    response = send(client, stream_id, 5)

    assert response.status_code == 404 and live.stream_runtimes[0].stopped is True


def test_the_expiry_timer_discards_an_abandoned_session_without_any_request(client, live):
    begin(client)
    live.advance(31)

    live.timers[0].fire()

    assert live.stream_runtimes[0].stopped is True


# ── DELETE /voice/streams/{id} ──────────────────────────────────────────────

def test_cancel_ends_the_session_and_stops_its_worker(client, live):
    stream_id = begin(client)

    response = client.delete(f"/api/v1/voice/streams/{stream_id}")

    assert response.status_code == 200 and response.json() == {"ok": True}
    assert live.stream_runtimes[0].stopped is True and send(client, stream_id, 0).status_code == 404


def test_cancel_by_another_user_or_of_an_unknown_stream_is_not_found(client, other_client, live):
    stream_id = begin(client)

    foreign = other_client.delete(f"/api/v1/voice/streams/{stream_id}")
    unknown = client.delete(f"/api/v1/voice/streams/{NO_SUCH_STREAM}")

    assert foreign.status_code == unknown.status_code == 404
    assert code(foreign) == code(unknown) == "voice_stream_not_found"
    assert send(client, stream_id, 0).status_code == 200


def test_cancel_without_credentials_is_refused(api_client, live):
    assert api_client().delete(f"/api/v1/voice/streams/{NO_SUCH_STREAM}").status_code == 401
