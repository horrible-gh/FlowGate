"""Lifecycle for the private sherpa/Vosk HTTP worker, bound only to 127.0.0.1."""
import json
import logging
import tempfile
import os
from pathlib import Path
import platform
import secrets
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from flowgate.infra.storage import temp_root
from flowgate.workspace.voice.errors import VoiceError

# Loopback worker script per engine, tried in this order for a service directory.
WORKERS = (("sherpa-onnx", "sherpa_worker.py"), ("vosk", "vosk_worker.py"))
# Upstream file names of the native worker hosts by OS naming convention, used when
# the server's catalog build does not name its library (``worker_library``).
CONVENTIONAL_LIBRARIES = {
    "Windows": {"sherpa-onnx": "sherpa-onnx-c-api.dll", "vosk": "libvosk.dll"},
    "Darwin": {"sherpa-onnx": "libsherpa-onnx-c-api.dylib", "vosk": "libvosk.dylib"},
}
POSIX_LIBRARIES = {"sherpa-onnx": "libsherpa-onnx-c-api.so", "vosk": "libvosk.so"}


def library_name(service):
    """File name of the native library that hosts ``service``'s worker on this server.

    The catalog build resolved for this server may name it (``worker_library``), so a
    new platform is supported by its build entry alone; otherwise the OS convention applies.
    """
    from flowgate.workspace.voice import service as voice_service
    try:
        declared = voice_service.specification(service).get("worker_library")
    except VoiceError:
        declared = None
    return declared or CONVENTIONAL_LIBRARIES.get(platform.system(), POSIX_LIBRARIES)[service]


class SherpaRuntime:
    def __init__(self):
        self.process = None
        self.model = None
        self.port = None
        self.diagnostics = None
        self.diagnostics_folder = None
        self.cancel_event = None
        self.secret = secrets.token_hex(32)
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, path, data=None, timeout=600):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}" + path, data=data, headers={"X-Voice-Secret": self.secret})
        with self.http.open(req, timeout=timeout) as response:
            return json.load(response)

    def healthy(self):
        if self.process is None or self.process.poll() is not None:
            return False
        try:
            return self.request("/health", timeout=1).get("status") == "ok"
        except Exception:
            return False

    def start(self, directory, model):
        if self.model == model and self.healthy():
            return
        self.stop()
        # One loopback worker contract (/health, /inference, /start, /chunk, /finish);
        # the service directory decides which native library hosts it.
        worker, libraries = None, []
        for service, script in WORKERS:
            libraries = sorted(p for p in directory.rglob(library_name(service)) if p.is_file())
            if libraries:
                worker = script
                break
        if not libraries:
            raise VoiceError("voice_not_installed", "Voice runtime is not installed", 409)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        environment = {**os.environ, "FLOWGATE_VOICE_WORKER_SECRET": self.secret}
        command = [sys.executable, str(Path(__file__).with_name(worker)),
                   "--library", str(libraries[0]), "--model", str(model), "--port", str(self.port)]
        try:
            self._launch(command, directory, environment, model)
        except BaseException:
            self.stop()  # a start that fails leaves no process, open file or folder behind
            raise

    def _launch(self, command, directory, environment, model):
        """Start the worker and wait until it answers; ``start`` cleans up whatever this leaves when it raises."""
        try:
            # An unnamed file in a folder of its own; ``stop`` closes the one and removes the other.
            self.diagnostics_folder = temp_root.make_in(temp_root.run_root(), "diag", uuid.uuid4().hex)
            self.diagnostics = tempfile.TemporaryFile(dir=self.diagnostics_folder)
        except OSError as exc:
            logging.getLogger(__name__).error("Sherpa startup: the temporary folder could not be made", exc_info=True)
            raise VoiceError("voice_module_unavailable", "Sherpa worker did not become ready", 503) from exc
        self.process = subprocess.Popen(command, cwd=str(directory), env=environment, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=self.diagnostics)
        self.model = model
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if self.cancel_event is not None and self.cancel_event.is_set():
                raise VoiceError("voice_install_cancelled", "Installation cancelled", 409)
            if self.healthy():
                return
            if self.process.poll() is not None:
                break
            time.sleep(0.25)
        self.diagnostics.seek(0)
        logging.getLogger(__name__).error("Sherpa startup: %s", self.diagnostics.read(4096).decode("utf-8", "replace"))
        raise VoiceError("voice_module_unavailable", "Sherpa worker did not become ready", 503)

    def transcribe(self, wav):
        try:
            return self.request("/inference", wav.read_bytes())["text"]
        except Exception as exc:
            raise VoiceError("voice_module_unavailable", "Sherpa transcription failed", 503) from exc

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self.diagnostics is not None:
            self.diagnostics.close()
            self.diagnostics = None
        if self.diagnostics_folder is not None:
            temp_root.remove(self.diagnostics_folder)
            self.diagnostics_folder = None
        self.process = None
        self.model = None
