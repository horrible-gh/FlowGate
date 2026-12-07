"""Stand-ins for the voice tests: a synthetic catalog, a download source, engine runtimes and a clock for live streams.

Nothing here starts a real engine, runs ffmpeg or opens the network. The ``voice`` fixture swaps these
server attributes for the length of one test and puts them back afterwards:

* ``service.CATALOG``: three small services instead of the pinned production catalog;
* ``download.urllib``: serves the catalog files from memory, with ``Range``, a hold gate and failure switches;
* ``service.manager.runtime`` / ``service.Runtime`` / ``streams.SherpaRuntime``: engines that only record calls;
* ``runtime.subprocess``: the ffmpeg step writes a WAV header of a chosen length (or fails);
* ``service.shutil``: ``disk_usage`` reports the free space the test sets (everything else is the real module);
* ``streams.time`` / ``streams._condition`` / ``streams.threading``: a monotonic clock the test moves by hand.
"""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import struct
import subprocess
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest


def wav_bytes(seconds: float = 0.1, *, with_data: bool = True) -> bytes:
    """A 16 kHz mono PCM16 WAV. ``with_data=False`` keeps only a header that claims ``seconds`` of audio."""
    size = int(seconds * 16000) * 2
    header = (b"RIFF" + struct.pack("<I", 36 + size) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16)
              + b"data" + struct.pack("<I", size))
    return header + (b"\0" * size if with_data else b"")


WAV = wav_bytes(0.1)
TRANSCRIPT = "ask not what your country can do for you hello world"


def artifact_spec(filename: str, data: bytes, **extra) -> dict:
    """The catalog fields that pin one file: name, url, size and SHA-256."""
    return {"filename": filename, "url": "https://voice.test/" + filename, "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), **extra}


def zip_archive(members: dict, *, raw_names: bool = False) -> bytes:
    """A ZIP of ``{name: bytes}``; ``raw_names`` keeps names such as ``../x`` as they are."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            archive.writestr(zipfile.ZipInfo(name) if raw_names else name, data)
    return buffer.getvalue()


def tar_archive(entries: list, mode: str = "w:gz") -> bytes:
    """A tar of ``(name, data)`` files and ``(name, None, "dir" | "sym" | "hard", linkname)`` entries."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode=mode) as archive:
        for entry in entries:
            name = entry[0]
            data, kind, link = (entry[1] if len(entry) > 1 else b""), (entry[2] if len(entry) > 2 else "file"), (entry[3] if len(entry) > 3 else "")
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                archive.addfile(info)
            elif kind in ("sym", "hard"):
                info.type = tarfile.SYMTYPE if kind == "sym" else tarfile.LNKTYPE
                info.linkname = link
                archive.addfile(info)
            else:
                info.size, info.mode = len(data), 0o755
                archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _entry(service_id: str, name: str, artifacts: list, models: list, platform: str) -> dict:
    return {"id": service_id, "name": name, "license": "MIT",
            "builds": [{"platforms": [platform], "version": "1.0", "artifacts": artifacts,
                        "native_notices": [], "notice_keys": []}],
            "models": models}


def build_catalog(platform: str) -> tuple[dict, dict]:
    """``(catalog, served)``: the synthetic services and ``{url: bytes}`` for every file they name."""
    served: dict[str, bytes] = {}

    def file(filename, data, **extra):
        spec = artifact_spec(filename, data, **extra)
        served[spec["url"]] = data
        return spec

    def tool(filename, data, kind, **extra):
        return file(filename, data, component_type=kind, license="MIT", distribution="downloaded", **extra)

    ffmpeg = tool("ffmpeg", b"#!/bin/sh\n# fake ffmpeg\n", "ffmpeg")
    engine = tool("fake-engine.zip", zip_archive({"bin/engine-server": b"engine", "docs/readme.txt": b"docs"}),
                  "engine", unused_paths=["docs"])
    sample = tool("jfk.wav", WAV, "sample")

    def model(model_id, filename, data, **extra):
        fields = {"realtime": False, **extra}
        return file(filename, data, id=model_id, name=model_id.title(), **fields)

    stream_archive = tar_archive([("check.wav", WAV), ("weights.bin", b"weights")])
    catalog = {"services": [
        _entry("fake-whisper", "Fake Whisper", [engine, ffmpeg, sample], [
            model("base", "base.bin", b"base-model"),
            model("tiny", "tiny.bin", b"tiny-model"),
            model("pending", "pending.bin", b"pending-model", default_eligible=False)], platform),
        _entry("sherpa-onnx", "Fake Sherpa", [ffmpeg], [
            model("stream-ko", "stream-ko.tar.gz", stream_archive, archive=True, realtime=True,
                  self_test={"sample": "check.wav", "expect": "hello world"}),
            model("stream-load", "stream-load.bin", b"stream-load", realtime=True,
                  self_test={"mode": "load_only"})], platform),
        _entry("fake-elsewhere", "Fake Elsewhere", [], [
            {"id": "elsewhere-model", "name": "Elsewhere", "filename": "e.bin", "realtime": False}], "Plan9-none"),
    ]}
    return catalog, served


class FakeRuntime:
    """The engine the manager drives: records starts and stops, answers with the harness transcript."""

    def __init__(self, world: "VoiceHarness", trial: bool = False):
        self.world, self.trial = world, trial
        self.alive, self.model, self.cancel_event = False, None, None

    def healthy(self) -> bool:
        return self.alive and self.world.engine_healthy

    def start(self, service_dir, model) -> None:
        if self.world.start_error is not None and not self.trial:
            raise self.world.start_error
        self.alive, self.model = True, model
        (self.world.trial_starts if self.trial else self.world.starts).append((Path(service_dir).name, Path(model).name))

    def stop(self) -> None:
        self.alive, self.model = False, None
        if not self.trial:
            self.world.stops += 1

    def transcribe(self, wav) -> str:
        if self.world.transcribe_error is not None:
            raise self.world.transcribe_error
        self.world.transcriptions.append(Path(wav).name)
        return self.world.transcript


class FakeStreamRuntime:
    """One live-session worker: records the requests it receives."""

    def __init__(self, world: "VoiceHarness"):
        self.world = world
        self.requests, self.started, self.stopped = [], None, False
        world.stream_runtimes.append(self)

    def start(self, directory, model) -> None:
        if self.world.stream_start_error is not None:
            raise self.world.stream_start_error
        self.started = (Path(directory).name, Path(model).name)

    def request(self, path, data=None, timeout=600):
        self.requests.append((path, len(data or b"")))
        if self.world.stream_broken and path != "/start":
            raise OSError("worker died")
        return {"text": "final text" if path == "/finish" else "partial text"}

    def stop(self) -> None:
        self.stopped = True


class FakeResponse:
    def __init__(self, status: int, data: bytes, headers: dict, gate: threading.Event):
        self.status, self.headers, self._data, self._gate = status, headers, data, gate

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size: int = -1) -> bytes:
        self._gate.wait(10)
        size = len(self._data) if size < 0 else size
        chunk, self._data = self._data[:size], self._data[size:]
        return chunk


class FakeProcesses:
    """Stands in for ``subprocess`` inside ``voice.runtime``: the ffmpeg commands write small files."""
    TimeoutExpired, DEVNULL, PIPE = subprocess.TimeoutExpired, subprocess.DEVNULL, subprocess.PIPE

    def __init__(self, world: "VoiceHarness"):
        self.world = world

    def run(self, command, **kwargs):
        world = self.world
        world.commands.append([str(part) for part in command])
        target = Path(command[-1])
        if "aac" in command:
            if world.encode_fails:
                return SimpleNamespace(returncode=1)
            target.write_bytes(b"m4a")
            return SimpleNamespace(returncode=0)
        if world.convert_times_out:
            raise subprocess.TimeoutExpired(command, 60)
        if world.convert_fails:
            return SimpleNamespace(returncode=1)
        target.write_bytes(wav_bytes(world.decoded_seconds, with_data=False))
        return SimpleNamespace(returncode=0)


class FakeShutil:
    """``shutil`` for ``voice.service``: ``disk_usage`` answers with the free space of the harness when one is set."""

    def __init__(self, world: "VoiceHarness"):
        self.world = world

    def disk_usage(self, path):
        real = shutil.disk_usage(path)
        if self.world.free_bytes is None:
            return real
        return SimpleNamespace(total=real.total, used=real.total - self.world.free_bytes, free=self.world.free_bytes)

    def __getattr__(self, name):
        return getattr(shutil, name)


class FakeTime:
    """``time`` for ``voice.streams``: ``monotonic`` is the harness clock, everything else is real."""

    def __init__(self, world: "VoiceHarness"):
        self.world = world

    def monotonic(self) -> float:
        return self.world.monotonic

    def __getattr__(self, name):
        return getattr(time, name)


class FakeCondition:
    """The streams condition, except that waiting moves the harness clock instead of blocking."""

    def __init__(self, real, world: "VoiceHarness"):
        self.real, self.world = real, world

    def __enter__(self):
        return self.real.__enter__()

    def __exit__(self, *exc):
        return self.real.__exit__(*exc)

    def wait(self, timeout=None):
        self.world.monotonic += timeout or 1
        if self.world.on_wait is not None:
            self.world.on_wait()   # e.g. keeps the session that is being waited for alive
        return True

    def notify_all(self):
        self.real.notify_all()


class FakeTimer:
    def __init__(self, world: "VoiceHarness", interval, function):
        self.interval, self.function, self.daemon = interval, function, True
        world.timers.append(self)

    def start(self) -> None:
        pass

    def fire(self) -> None:
        self.function()


class VoiceHarness:
    """Everything a voice test sets up or inspects. Server calls go through the HTTP routes or public functions."""

    def __init__(self, root: Path, catalog: dict, served: dict):
        from flowgate.workspace.voice import service

        self.root, self.catalog, self.served, self.manager = root, catalog, served, service.manager
        self.runtime = FakeRuntime(self)
        self.starts, self.trial_starts, self.stops, self.transcriptions = [], [], 0, []
        self.transcript, self.engine_healthy = TRANSCRIPT, True
        self.start_error = self.transcribe_error = None
        self.requests, self.corrupt, self.gate = [], {}, threading.Event()
        self.gate.set()
        self.ignore_range, self.content_range, self.response_status, self.network_down = False, None, None, False
        self.commands, self.decoded_seconds = [], 2.0
        self.convert_fails = self.convert_times_out = self.encode_fails = False
        self.stream_runtimes, self.stream_start_error, self.stream_broken = [], None, False
        self.monotonic, self.timers, self.on_wait = 1000.0, [], None
        self.job_writes: dict[str, list[str]] = {}
        self.free_bytes = None

    # -- fake download source -------------------------------------------------------------
    def urlopen(self, request, timeout=None):
        url, requested = request.full_url, request.get_header("Range")
        self.requests.append((url, requested))
        if self.network_down or url not in self.served:
            raise urllib.error.URLError("network is down")
        data, total = self.corrupt.get(url, self.served[url]), len(self.served[url])
        if self.response_status is not None:
            return FakeResponse(self.response_status, b"", {}, self.gate)
        if requested and not self.ignore_range:
            offset = int(requested.split("=")[1].rstrip("-"))
            headers = {"Content-Range": self.content_range or f"bytes {offset}-{total - 1}/{total}"}
            return FakeResponse(206, data[offset:], headers, self.gate)
        return FakeResponse(200, data, {}, self.gate)

    def hold_downloads(self) -> None:
        """Downloads block on their first read until ``release_downloads``."""
        self.gate.clear()

    def release_downloads(self) -> None:
        self.gate.set()

    # -- engine switches ---------------------------------------------------------------------
    def fail_start(self) -> None:
        from flowgate.workspace.voice.errors import VoiceError
        self.start_error = VoiceError("voice_module_unavailable", "Voice module did not become ready", 503)

    def break_engine(self) -> None:
        from flowgate.workspace.voice.errors import VoiceError
        self.transcribe_error = VoiceError("voice_module_unavailable", "Voice module failed to transcribe", 503)

    def fail_stream_start(self) -> None:
        from flowgate.workspace.voice.errors import VoiceError
        self.stream_start_error = VoiceError("voice_module_unavailable", "Voice module did not become ready", 503)

    def fill_disk(self, free_bytes: int = 0) -> None:
        """The disk holds only ``free_bytes`` more: an install needs twice its download plus 1 GiB."""
        self.free_bytes = free_bytes

    def advance(self, seconds: float) -> None:
        """Move the live-stream clock."""
        self.monotonic += seconds

    # -- installed state without running an install -------------------------------------------
    def spec(self, service: str, model: str) -> dict:
        entry = next(s for s in self.catalog["services"] if s["id"] == service)
        return next(m for m in entry["models"] if m["id"] == model)

    def service_dir(self, service: str) -> Path:
        return self.root / "services" / service

    def model_file(self, service: str, model: str) -> Path:
        spec = self.spec(service, model)
        return self.service_dir(service) / "models" / (model if spec.get("archive") else spec["filename"])

    def mark_installed(self, service: str, model: str) -> Path:
        """Put the files of an installed model on disk, as a finished install leaves them."""
        directory = self.service_dir(service)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "ffmpeg").write_bytes(b"ffmpeg")
        (directory / (model + ".installed.json")).write_text(json.dumps({"sha256": self.spec(service, model)["sha256"], "version": "1.0"}))
        path = self.model_file(service, model)
        path.parent.mkdir(parents=True, exist_ok=True)
        if self.spec(service, model).get("archive"):
            path.mkdir(exist_ok=True)
            (path / "weights.bin").write_bytes(b"weights")
        else:
            path.write_bytes(b"model")
        return path

    def configure(self, *, enabled: bool = False, default: tuple | None = None, raw_default: dict | None = None) -> None:
        """Store the voice configuration (what the install, default and enabled routes keep)."""
        from flowgate.workspace.voice import service
        chosen = {"service": default[0], "model": default[1]} if default else raw_default
        service.save_configuration({"enabled": enabled, "default": chosen})

    def config(self) -> dict:
        from flowgate.workspace.voice import service
        return service.configuration()

    def ready(self, service: str = "fake-whisper", model: str = "base") -> Path:
        """An installed default model with voice switched on and the engine running."""
        path = self.mark_installed(service, model)
        self.configure(enabled=True, default=(service, model))
        self.runtime.alive = True
        return path

    def write_job_file(self, job_id: str, **row) -> None:
        folder = self.root / "jobs"
        folder.mkdir(parents=True, exist_ok=True)
        data = {"install_id": job_id, "service": "fake-whisper", "model": "base", "step": "downloading",
                "received_bytes": 0, "total_bytes": 10, "done": False, "error": None, **row}
        (folder / (job_id + ".json")).write_text(json.dumps(data))

    # -- install job steps ----------------------------------------------------------------------
    def record_job_write(self, path, row: dict) -> None:
        """Called for every job file the server writes (see ``voice``); remembers the step it holds."""
        if Path(path).parent.name == "jobs":
            self.job_writes.setdefault(row["install_id"], []).append(row["step"])

    def install_steps(self, install_id: str) -> list[str]:
        """The steps the job went through, in order, without repeats (progress updates keep the step)."""
        steps: list[str] = []
        for step in self.job_writes.get(install_id, []):
            if not steps or steps[-1] != step:
                steps.append(step)
        return steps

    # -- driving installs through the routes -----------------------------------------------------
    def finish(self, client, install_id: str, timeout: float = 10.0) -> dict:
        """Poll the install route until the job is done and return its row."""
        from testkit import wait
        rows = []

        def done():
            rows.append(client.get(f"/api/v1/voice/installs/{install_id}").json())
            return rows[-1]["done"]

        wait.until(done, timeout=timeout, message="install did not finish")
        worker = self.manager.threads.get(install_id)
        if worker is not None:
            worker.join(timeout)   # the cleanup after the last job update has run too
        return rows[-1]

    def install(self, client, service: str, model: str, **body) -> dict:
        response = client.post("/api/v1/voice/installs", json={"service": service, "model": model, **body})
        assert response.status_code == 202, response.json()
        return self.finish(client, response.json()["install_id"])


@pytest.fixture
def voice(store, tmp_path, monkeypatch):
    """A ``VoiceHarness`` wired into the server for this test."""
    from flowgate.workspace.voice import download, service, streams
    from flowgate.workspace.voice import runtime as voice_runtime

    catalog, served = build_catalog(service.platform_key())
    world = VoiceHarness(tmp_path / "voice-files", catalog, served)
    monkeypatch.setenv("FLOWGATE_VOICE_DIR", str(world.root))
    monkeypatch.setattr(service, "CATALOG", catalog)
    real_atomic_json = service.atomic_json

    def recording_atomic_json(path, data):
        real_atomic_json(path, data)
        world.record_job_write(path, data)

    monkeypatch.setattr(service, "atomic_json", recording_atomic_json)
    for name, value in (("jobs", {}), ("cancel_events", {}), ("threads", {}), ("trials", {}), ("error", None),
                        ("stopping", False), ("runtime", world.runtime)):
        monkeypatch.setattr(world.manager, name, value)
    monkeypatch.setattr(service, "Runtime", lambda: FakeRuntime(world, trial=True))
    monkeypatch.setattr(download, "urllib", SimpleNamespace(
        request=SimpleNamespace(Request=urllib.request.Request, urlopen=world.urlopen)))
    monkeypatch.setattr(voice_runtime, "subprocess", FakeProcesses(world))
    monkeypatch.setattr(service, "shutil", FakeShutil(world))
    monkeypatch.setattr(streams, "SherpaRuntime", lambda: FakeStreamRuntime(world))
    monkeypatch.setattr(streams, "time", FakeTime(world))
    monkeypatch.setattr(streams, "_condition", FakeCondition(streams._condition, world))
    monkeypatch.setattr(streams, "threading", SimpleNamespace(Timer=lambda interval, function: FakeTimer(world, interval, function)))
    monkeypatch.setattr(streams, "_sessions", {})
    monkeypatch.setattr(streams, "_stopping", False)
    try:
        yield world
    finally:
        world.release_downloads()
        for event in list(world.manager.cancel_events.values()):
            event.set()
        for thread in list(world.manager.threads.values()):
            thread.join(10)
