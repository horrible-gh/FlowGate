"""Voice installation lifecycle. Artifacts live outside the source tree."""
from __future__ import annotations

import copy
import filecmp
import json
import logging
import os
from pathlib import Path
import platform
import re
import shutil
import tempfile
import threading
import time
import uuid

from flowgate.account.settings.repository import system_settings
from flowgate.delivery.gate import run_folders
from flowgate.infra.storage.paths import get_storage_root
from flowgate.workspace.voice.errors import VoiceError
from flowgate.workspace.voice import download
from flowgate.workspace.voice.runtime import Runtime, convert

log = logging.getLogger(__name__)
CATALOG = json.loads(Path(__file__).with_name("voice_catalog.json").read_text(encoding="utf-8"))
# Models removed from the product. They are never installed, selected or
# activated again; files already on a user's disk are reported, never deleted here.
RETIRED_MODELS = {
    ("sherpa-onnx", "sensevoice-small-int8"): {
        "name": "SenseVoiceSmall int8",
        "filename": "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2",
    },
}


def _prune(path, keep):
    """Delete ``path`` except the ``keep`` paths and the directories leading to them."""
    if not (path.exists() or path.is_symlink()):
        return
    if path in keep:
        return
    if path.is_dir() and not path.is_symlink() and any(path in k.parents for k in keep):
        for child in list(path.iterdir()):
            _prune(child, keep)
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def root() -> Path:
    override = os.environ.get("FLOWGATE_VOICE_DIR", "").strip()
    return Path(override).resolve() if override else get_storage_root().resolve() / "voice"


def platform_key():
    return platform.system() + "-" + platform.machine()


def resolve(entry):
    """A catalog service with the build (version, files, notices) for this server.

    Each build lists the platforms its upstream files run on. A service without a
    build for this server resolves with no platforms and no files: it is unavailable.
    """
    key = platform_key()
    build = next((b for b in entry.get("builds", []) if key in b["platforms"]), None)
    service = {k: v for k, v in entry.items() if k != "builds"}
    return service | (build or {"platforms": [], "version": None, "artifacts": [], "native_notices": [], "notice_keys": []})


def services():
    return [resolve(entry) for entry in CATALOG["services"]]


def specification(service, model=None):
    entry = next((s for s in CATALOG["services"] if s["id"] == service), None)
    if entry is None:
        raise VoiceError("voice_unknown_service", "Unknown service", 404)
    if model is None:
        return resolve(entry)
    if (service, model) in RETIRED_MODELS:
        raise VoiceError("voice_model_retired", "Model is no longer supported", 410)
    item = next((m for m in entry["models"] if m["id"] == model), None)
    if item is None:
        raise VoiceError("voice_unknown_model", "Unknown model", 404)
    return item


def available(entry):
    """True when ``entry`` (a resolved service) has upstream files for this server."""
    return platform_key() in entry.get("platforms", ())


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def configuration():
    raw = system_settings.get_value("voice.configuration")
    value = json.loads(raw) if raw else {"enabled": False, "default": None}
    selected = value.get("default")
    if selected and (selected.get("service"), selected.get("model")) in RETIRED_MODELS:
        # A stored retired default stays off; status() reports it as retired.
        value.update(enabled=False, default=None, retired_default=selected)
    elif selected and not specification(**selected).get("default_eligible", True):
        value.update(enabled=False, default=None)
    return value


def save_configuration(value):
    value = {k: v for k, v in value.items() if k != "retired_default"}
    system_settings.set_value("voice.configuration", json.dumps(value), value_type="json")


class Manager:
    def __init__(self):
        self.lock = threading.RLock()
        self.inference = threading.RLock()
        self.runtime = Runtime()
        self.jobs = {}
        self.cancel_events = {}
        self.threads = {}
        self.trials = {}
        self.error = None
        self.stopping = False

    def service_dir(self, service):
        specification(service)
        return root() / "services" / service

    def model_path(self, service, model):
        spec = specification(service, model)
        return self.service_dir(service) / "models" / (model if spec.get("archive") else spec["filename"])

    def installed(self, service, model):
        return (self.service_dir(service) / (model + ".installed.json")).is_file() and self.model_path(service, model).exists()

    def retired_models(self, config):
        """Retired models still on disk or stored as the default: shown as retired, not activated."""
        rows = []
        for (service, model), info in RETIRED_MODELS.items():
            on_disk = (root() / "services" / service / (model + ".installed.json")).is_file()
            was_default = config.get("retired_default") == {"service": service, "model": model}
            if on_disk or was_default:
                rows.append({"service": service, "model": model, "name": info["name"], "status": "retired",
                             "installed": on_disk, "was_default": was_default})
        return rows

    def retired_files(self, service):
        """Files of retired models of ``service`` still on disk; service cleanup must keep them."""
        base, cache = root() / "services" / service, root() / "downloads" / service
        paths = []
        for (owner, model), info in RETIRED_MODELS.items():
            if owner != service:
                continue
            paths += [base / (model + ".installed.json"), base / "models" / model,
                      cache / info["filename"], cache / (info["filename"] + ".part")]
        return {p for p in paths if p.exists() or p.is_symlink()}

    def busy(self, service=None, model=None):
        return any(not j["done"] and (service is None or j["service"] == service)
                   and (model is None or j["model"] == model) for j in self.jobs.values())

    def catalog(self, can_manage):
        config = configuration()
        rows = []
        for entry in services():
            # Engines without upstream files for this server are left out entirely.
            if not available(entry):
                continue
            models = []
            for spec in entry["models"]:
                installed = self.installed(entry["id"], spec["id"])
                if not can_manage and not installed:
                    continue
                models.append({k: copy.deepcopy(v) for k, v in spec.items() if k not in ("url", "sha256", "filename", "self_test")} | {
                    "installed": installed, "available": True, "unavailable_reason": None,
                    "is_default": config["default"] == {"service": entry["id"], "model": spec["id"]}})
            if can_manage or models:
                rows.append({"id": entry["id"], "name": entry["name"], "version": entry["version"],
                             "components": [{"filename": a["filename"], "component_type": a["component_type"],
                                             "license": a["license"], "license_url": a.get("license_url"),
                                             "distribution": a["distribution"],
                                             "url": a["url"]} for a in entry["artifacts"]],
                             "native_notices": entry.get("native_notices", []),
                             "notice_keys": entry.get("notice_keys", []),
                             "license": entry["license"], "installed": any(m["installed"] for m in models),
                             "available": True, "unavailable_reason": None,
                             "models": models})
        return {"ok": True, "services": rows}

    def status(self, can_manage=False):
        config = configuration()
        healthy = self.runtime.healthy()
        has_models = any(self.installed(s["id"], m["id"]) for s in CATALOG["services"] for m in s["models"])
        enabled = bool(config["enabled"] and healthy)
        state = "on" if enabled else "off" if has_models else "not_installed"
        with self.lock:
            if self.busy():
                state = "installing"
            elif self.error or (config["enabled"] and not healthy):
                state = "error"
        error = self.error or ({"code": "voice_module_unavailable", "message": "Voice module is not responding"} if config["enabled"] and not healthy else None)
        return {"ok": True, "enabled": enabled, "state": state, "default": config["default"], "error": error, "can_manage": can_manage,
                "retired": self.retired_models(config) if can_manage else []}

    def _update_job(self, job_id, **values):
        with self.lock:
            self.jobs[job_id].update(values)
            atomic_json(root() / "jobs" / (job_id + ".json"), self.jobs[job_id])

    def job(self, job_id):
        if not re.fullmatch(r"vi_[0-9a-f]{32}", job_id):
            raise VoiceError("voice_install_not_found", "Unknown install", 404)
        with self.lock:
            row = self.jobs.get(job_id)
            if row is None:
                path = root() / "jobs" / (job_id + ".json")
                if not path.is_file():
                    raise VoiceError("voice_install_not_found", "Unknown install", 404)
                row = json.loads(path.read_text(encoding="utf-8"))
                if not row["done"]:
                    row.update(done=True, step="interrupted", error={"code": "voice_install_interrupted", "message": "Retry to resume verified partial downloads"})
            return {"ok": True, **copy.deepcopy(row)}

    def install(self, service, model, from_dir=None, ffmpeg_from_dir=None, reinstall=False):
        """Start an install job. ``reinstall`` re-fetches, re-verifies and re-tests an installed
        model with its engine and tools, then overwrites them; the previous files and settings
        stay when it fails or is cancelled."""
        from flowgate.workspace.voice import streams as voice_streams
        if voice_streams.active(service):
            raise VoiceError("voice_busy", "Finish live transcription before installing", 409)
        entry = specification(service)
        spec = specification(service, model)
        # The platform decides first: an engine this server has no build for is
        # unsupported, whichever source (download or local files) was asked for.
        if not available(entry):
            raise VoiceError("voice_platform_unsupported", "Not available on this server", 422)
        if from_dir is not None:
            from flowgate.workspace.voice.distribution import validate_local_install
            validate_local_install(entry, spec)
        with voice_streams._condition, self.lock:
            if voice_streams.active(service):
                raise VoiceError("voice_busy", "Live transcription is active", 409)
            if self.stopping:
                raise VoiceError("voice_stopping", "Server is stopping", 503)
            if self.busy():
                raise VoiceError("voice_install_in_progress", "Another installation is in progress", 409)
            if reinstall:
                if not self.installed(service, model):
                    raise VoiceError("voice_not_installed", "Model is not installed", 404)
            elif self.installed(service, model):
                raise VoiceError("voice_already_installed", "Model already installed", 409)
            job_id = "vi_" + uuid.uuid4().hex
            self.jobs[job_id] = dict(install_id=job_id, service=service, model=model, step="queued", received_bytes=0,
                                     total_bytes=0, done=False, error=None)
            if reinstall:
                self.jobs[job_id]["reinstall"] = True
            self.cancel_events[job_id] = threading.Event()
            self._update_job(job_id)
            worker = threading.Thread(target=self._install_worker, args=((job_id, from_dir, ffmpeg_from_dir) if ffmpeg_from_dir is not None else (job_id, from_dir)), name=job_id, daemon=True)
            self.threads[job_id] = worker
            worker.start()
            return {"ok": True, "install_id": job_id}

    def cancel(self, job_id):
        row = self.job(job_id)
        with self.lock:
            # Re-read under the lock: a job that committed meanwhile is no longer cancellable.
            current = self.jobs.get(job_id)
            if current is not None and not current["done"] and job_id in self.cancel_events:
                self.cancel_events[job_id].set()
                trial = self.trials.get(job_id)
                if trial is not None:
                    trial.stop()
                self._update_job(job_id, step="cancelling")
        return self.job(job_id)

    def _install_worker(self, job_id, from_dir, ffmpeg_from_dir=None):
        job = self.jobs[job_id]
        service, model = job["service"], job["model"]
        entry, spec = specification(service), specification(service, model)
        if from_dir:
            from flowgate.workspace.voice.sanitized import local_model
            spec = local_model(spec)
        cancel = self.cancel_events[job_id]
        staging = root() / "staging" / job_id
        reinstall = bool(job.get("reinstall"))
        # Reinstall keeps a copy of every file it overwrites until the job commits as complete.
        backup = root() / "backup" / job_id
        promoted = False
        try:
            # All installs, CLI included, claim the same disk lock. Never remove a
            # lock owned by somebody else; OS locks are released after a crash.
            from flowgate.workspace.voice.lock import installation_lock
            with installation_lock(root()):
                from flowgate.workspace.voice.distribution import cleanup_legacy_samples
                cleanup_legacy_samples(root())
                destination = self.service_dir(service)
                load_only = bool(from_dir) or spec.get("self_test", {}).get("mode") == "load_only"
                artifacts = [a for a in entry["artifacts"]
                             if not (load_only and a.get("component_type") == "sample")] + [spec]
                offline_sample = None
                if from_dir and not load_only and not list(Path(from_dir).rglob("jfk.wav")):
                    samples = list(Path(from_dir).rglob("Recording_1.m4a"))
                    if not samples:
                        raise VoiceError("voice_offline_file_invalid", "Offline bundle needs jfk.wav or Recording_1.m4a", 422)
                    offline_sample = samples[0]
                    artifacts = [a for a in artifacts if a["filename"] != "jfk.wav"]
                total = sum(a["size_bytes"] for a in artifacts)
                root().mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(root()).free < total * 2 + 1024 * 1024 * 1024:
                    raise VoiceError("voice_disk_full", "Insufficient disk space for download and extraction", 507)
                self._update_job(job_id, total_bytes=total, step="downloading")
                files = []
                completed = 0
                for artifact in artifacts:
                    base = completed
                    last = [0.0]
                    def progress(done, size):
                        now = time.monotonic()
                        if done == size or now - last[0] >= 0.5:
                            self._update_job(job_id, received_bytes=base + done)
                            last[0] = now
                    files.append(download.fetch(artifact, root() / "downloads" / service, cancel, progress,
                                                (Path(ffmpeg_from_dir if artifact.get("component_type") == "ffmpeg" and ffmpeg_from_dir else from_dir).resolve() if from_dir else None)))
                    completed += artifact["size_bytes"]
                self._update_job(job_id, step="extracting", received_bytes=total)
                staging.mkdir(parents=True, exist_ok=True)
                for item, artifact in zip(files[:-1], artifacts[:-1]):
                    if item.is_dir():
                        shutil.copytree(item, staging, dirs_exist_ok=True)
                    elif download.is_archive(item):
                        # unused_paths: upstream extras the runtime never runs (e.g. ffplay, docs).
                        download.extract(item, staging, cancel, excluded_parts=tuple(artifact.get("unused_paths", ())))
                    else:
                        shutil.copyfile(item, staging / item.name)
                if from_dir:
                    # Offline users obtain FFmpeg independently. Verification in fetch
                    # must succeed locally; no hidden network fallback is permitted.
                    import subprocess
                    from flowgate.workspace.voice.runtime import executable
                    result = subprocess.run([str(executable(staging, "ffmpeg")), "-version"],
                                            capture_output=True, timeout=15)
                    if result.returncode:
                        raise VoiceError("voice_offline_file_invalid", "Offline FFmpeg cannot run", 422)
                from flowgate.workspace.voice.distribution import notice_path
                for component in artifacts:
                    for notice in component.get("notices", []):
                        source_notice = notice_path(Path(from_dir) if from_dir else staging, notice)
                        if not download.verify(source_notice, notice):
                            raise VoiceError("voice_offline_notice_invalid", "Missing or changed installed notice", 422)
                        target_notice = staging / "licenses" / notice["filename"]
                        target_notice.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(source_notice, target_notice)
                (staging / "models").mkdir(exist_ok=True)
                staged_model = staging / "models" / (model if spec.get("archive") else spec["filename"])
                if spec.get("archive"):
                    download.extract(files[-1], staged_model, cancel,
                                     excluded_parts=tuple(path.strip("/") for path in spec.get("excluded_paths", ())))
                    if spec.get("excluded_paths"):
                        # The original upstream archive itself contains KSS audio.
                        files[-1].unlink(missing_ok=True)
                else:
                    shutil.copyfile(files[-1], staged_model)
                download.check_cancel(cancel)
                self._update_job(job_id, step="testing")
                # Test in isolation before making a failed model visible to users.
                trial = Runtime()
                trial.cancel_event = cancel
                with self.lock:
                    self.trials[job_id] = trial
                try:
                    trial.start(staging, staged_model)
                    if load_only:
                        passed = trial.healthy()
                    elif offline_sample:
                        from flowgate.workspace.voice.runtime import MAX_AUDIO_BYTES
                        with offline_sample.open("rb") as stream:
                            sample_data = stream.read(MAX_AUDIO_BYTES + 1)
                        with tempfile.TemporaryDirectory(prefix="flowgate-voice-test-") as temporary:
                            wav = convert(staging, sample_data, Path(temporary))
                            transcript = trial.transcribe(wav)
                        passed = bool(transcript.strip())
                    elif spec.get("self_test"):
                        # Models that cannot read the English sample name their own:
                        # a file inside the model archive or a pinned service artifact.
                        test = spec["self_test"]
                        sample = next((p for base in (staged_model, staging) if base.is_dir()
                                       for p in sorted(base.rglob(test["sample"]))), None)
                        if sample is None:
                            raise VoiceError("voice_self_test_failed", "Self-test sample is missing", 422)
                        with tempfile.TemporaryDirectory(prefix="flowgate-voice-test-") as temporary:
                            transcript = trial.transcribe(convert(staging, sample.read_bytes(), Path(temporary)))
                        # Spacing differs between engines; compare without whitespace.
                        passed = "".join(test["expect"].split()) in "".join(transcript.split())
                    else:
                        transcript = trial.transcribe(staging / "jfk.wav")
                        passed = "country" in transcript.lower()
                    if not passed:
                        raise VoiceError("voice_self_test_failed", "Sample transcription did not match", 422)
                finally:
                    trial.stop()
                    with self.lock:
                        self.trials.pop(job_id, None)
                download.check_cancel(cancel)
                with self.inference:
                    destination.mkdir(parents=True, exist_ok=True)
                    # Stop before replacing DLLs on Windows; existing model markers
                    # survive and all models continue to share one runtime.
                    self.runtime.stop()
                    if reinstall:
                        # Restores the previous files on any failure or cancel before the
                        # job is committed as complete; the configuration is never saved.
                        self._promote_reinstall(job_id, cancel, staging, destination, backup,
                                                destination / (model + ".installed.json"),
                                                {"sha256": spec["sha256"], "version": entry["version"]})
                        return
                    for source in staging.rglob("*"):
                        if not source.is_file():
                            continue
                        target = destination / source.relative_to(staging)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        # Skip byte-identical loaded DLLs on Windows, but repair
                        # incomplete files left by a failed promotion before publishing.
                        if not target.exists() or not filecmp.cmp(source, target, shallow=False):
                            temporary_target = target.with_name(target.name + ".installing")
                            shutil.copyfile(source, temporary_target)
                            if os.name != "nt":
                                shutil.copymode(source, temporary_target)  # Keep execute bits.
                            os.replace(temporary_target, target)
                        elif os.name != "nt":
                            shutil.copymode(source, target)
                    atomic_json(destination / (model + ".installed.json"), {"sha256": spec["sha256"], "version": entry["version"]})
                    promoted = True
                    config = configuration()
                    if config["default"] is None and spec.get("default_eligible", True):
                        config["default"] = {"service": service, "model": model}
                    selected = config["default"]
                    if selected:
                        self.runtime.start(self.service_dir(selected["service"]), self.model_path(**selected))
                        config["enabled"] = True
                    else:
                        config["enabled"] = False
                    save_configuration(config)
                    self.error = None
                self._update_job(job_id, step="complete", done=True)
        except Exception as exc:
            err = exc if isinstance(exc, VoiceError) else VoiceError("voice_install_failed", "Installation failed: " + type(exc).__name__, 500)
            if cancel.is_set():
                err = VoiceError("voice_install_cancelled", "Installation cancelled", 409)
            # A promoted, verified model remains installed when activation fails.
            # The error state is visible; it can be retried with /voice/restart.
            if promoted:
                self.error = {"code": err.code, "message": err.message}
            self._update_job(job_id, done=True, step="cancelled" if err.code == "voice_install_cancelled" else "error", error=err.response()["error"])
            if not isinstance(exc, VoiceError):
                log.exception("Voice installation failed")
        finally:
            shutil.rmtree(staging, ignore_errors=True)
            if spec.get("excluded_paths"):
                # Also discard partial/error downloads containing restricted samples.
                archive = root() / "downloads" / service / spec["filename"]
                archive.unlink(missing_ok=True)
                archive.with_name(archive.name + ".part").unlink(missing_ok=True)

    def _promote_reinstall(self, job_id, cancel, staging, destination, backup, marker, marker_data):
        """Overwrite an installed model, its engine and tools with verified staging files.

        The caller holds ``self.inference`` and has stopped the runtime. Every overwritten file,
        the installed marker included, is copied to ``backup`` first. Any failure (copy, marker,
        restarting voice that was on) or a cancel request before the job is committed as
        complete puts the previous files back and restarts the previous voice module."""
        replaced = []
        try:
            for source in sorted(staging.rglob("*")):
                if not source.is_file():
                    continue
                download.check_cancel(cancel)
                relative = source.relative_to(staging)
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                # Skip byte-identical loaded DLLs on Windows.
                if target.exists() and filecmp.cmp(source, target, shallow=False):
                    continue
                self._overwrite(target, backup / "files" / relative, replaced,
                                lambda target=target, source=source: self._copy_into(source, target, ".installing", shutil.copyfile))
            download.check_cancel(cancel)
            self._overwrite(marker, backup / "markers" / marker.name, replaced,
                            lambda: atomic_json(marker, marker_data))
            # Reinstall keeps the default model and the on/off switch as they were;
            # voice that was on comes back on with the reinstalled files.
            config = configuration()
            selected = config["default"] if config["enabled"] else None
            if selected:
                self.runtime.start(self.service_dir(selected["service"]), self.model_path(**selected))
            # Commit point. cancel() checks ``done`` under the same lock, so a cancel accepted
            # before this point is honoured here and one arriving after it is refused.
            with self.lock:
                download.check_cancel(cancel)
                self.error = None
                self._update_job(job_id, step="complete", done=True)
        except BaseException:
            self._restore(replaced, backup)
            raise
        shutil.rmtree(backup, ignore_errors=True)

    @staticmethod
    def _copy_into(source, target, suffix, copy):
        """Replace ``target`` atomically through a temporary file next to it."""
        temporary_target = target.with_name(target.name + suffix)
        try:
            copy(source, temporary_target)
            os.replace(temporary_target, target)
        finally:
            temporary_target.unlink(missing_ok=True)

    @staticmethod
    def _overwrite(target, saved, replaced, write):
        """Back up ``target`` to ``saved`` and run ``write`` to replace it atomically. The pair is
        recorded only after ``write`` succeeded, so a rollback never touches an unchanged file."""
        existed = target.is_file()
        if existed:
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, saved)
        write()
        replaced.append((target, saved if existed else None))

    def _restore(self, replaced, backup):
        """Put back the files a failed or cancelled reinstall overwrote and restart the previous
        voice module. Every file is tried; the backup is kept when any of them failed."""
        try:
            self.runtime.stop()
        except Exception:
            log.exception("Voice module did not stop before restoring a failed reinstall")
        failed = False
        for target, saved in reversed(replaced):
            try:
                if saved is None:
                    target.unlink(missing_ok=True)
                else:
                    self._copy_into(saved, target, ".restoring", shutil.copy2)
            except Exception:
                failed = True
                log.exception("Voice reinstall could not restore %s", target)
        if failed:
            # Keep the backup for manual recovery when a file could not be copied back.
            log.error("Voice reinstall restore incomplete; backup kept at %s", backup)
        else:
            shutil.rmtree(backup, ignore_errors=True)
        try:
            config = configuration()
            if config["enabled"] and config["default"]:
                self.runtime.start(self.service_dir(config["default"]["service"]), self.model_path(**config["default"]))
        except Exception:
            log.exception("Voice module did not restart after a failed reinstall")

    def select(self, service=None, model=None, user_id=None):
        if bool(service) != bool(model):
            raise VoiceError("voice_invalid_selection", "Specify service and model together", 422)
        if service and model:
            specification(service, model)
            if not self.installed(service, model):
                raise VoiceError("voice_not_installed", "Selected model is not installed", 409)
            return {"service": service, "model": model}
        if user_id:
            from flowgate.workspace.voice.preferences import resolve
            prefs = resolve(user_id)
            s, m = prefs["voice_service"], prefs["voice_model"]
            if s and m:
                try:
                    if self.installed(s, m):
                        return {"service": s, "model": m}
                except VoiceError:
                    pass
        selected = configuration()["default"]
        if not selected or not self.installed(**selected):
            raise VoiceError("voice_not_installed", "No default model installed", 409)
        return selected

    def transcribe(self, data, service=None, model=None, user_id=None, testing=False, flow=None):
        """``flow``: the (project_id, group_id) whose work folder holds the audio files; else the host's temp folder."""
        started = time.monotonic()
        with self.inference:
            if not testing and not configuration()["enabled"]:
                raise VoiceError("voice_disabled", "Voice input is off", 409)
            selected = self.select(service, model, user_id)
            directory = self.service_dir(selected["service"])
            with (run_folders.temporary(*flow, "voice") if flow
                  else tempfile.TemporaryDirectory(prefix="flowgate-voice-")) as temporary:
                wav = convert(directory, data, Path(temporary))
                self.runtime.start(directory, self.model_path(**selected))
                text = self.runtime.transcribe(wav)
            self.error = None
            return {"ok": True, "text": text, "elapsed_ms": round((time.monotonic() - started) * 1000), **selected}

    def set_default(self, service, model):
        if not specification(service, model).get("default_eligible", True):
            raise VoiceError("voice_default_restricted", "Model license scope is pending; choose another default", 422)
        with self.inference:
            selected = self.select(service, model)
            config = configuration()
            if config["enabled"]:
                self.runtime.start(self.service_dir(service), self.model_path(service, model))
            config["default"] = selected
            save_configuration(config)
        return self.status(True)

    def enable(self, enabled):
        from flowgate.workspace.voice import streams as voice_streams
        with voice_streams._condition, self.inference:
            if not enabled:
                voice_streams.stop_all()
            config = configuration()
            if enabled:
                selected = self.select()
                self.runtime.start(self.service_dir(selected["service"]), self.model_path(**selected))
            else:
                self.runtime.stop()
            config["enabled"] = enabled
            save_configuration(config)
            self.error = None
        return self.status(True)

    def restart(self):
        from flowgate.workspace.voice import streams as voice_streams
        with voice_streams._condition, self.inference:
            self.runtime.stop()
            return self.enable(configuration()["enabled"])

    def remove(self, service, model):
        from flowgate.workspace.voice import streams as voice_streams
        if voice_streams.active(service):
            raise VoiceError("voice_busy", "Finish live transcription before removing the service", 409)
        specification(service, model)
        from flowgate.workspace.voice.lock import installation_lock
        with voice_streams._condition, self.inference, self.lock, installation_lock(root()):
            if voice_streams.active(service):
                raise VoiceError("voice_busy", "Live transcription is active", 409)
            if self.busy(service, model):
                raise VoiceError("voice_install_in_progress", "Cancel installation before deleting", 409)
            if not self.installed(service, model):
                raise VoiceError("voice_not_installed", "Model is not installed", 404)
            self.runtime.stop()
            config = configuration()
            disabled = config["default"] == {"service": service, "model": model}
            if disabled:
                config.update(enabled=False, default=None)
                save_configuration(config)
            directory = self.service_dir(service)
            (directory / (model + ".installed.json")).unlink()
            model_path = self.model_path(service, model)
            if model_path.is_dir():
                shutil.rmtree(model_path)
            else:
                model_path.unlink(missing_ok=True)
            cached = root() / "downloads" / service / specification(service, model)["filename"]
            cached.unlink(missing_ok=True)
            remaining = any(self.installed(service, m["id"]) for m in specification(service)["models"])
            if not remaining:
                # Removing the last catalog model removes the engine and cache, but files of a
                # retired model (weights, installed marker, cached archive) are user files the
                # user did not ask to delete: they stay on disk and keep showing as retired.
                keep = self.retired_files(service)
                if keep:
                    _prune(directory, keep)
                    _prune(root() / "downloads" / service, keep)
                else:
                    shutil.rmtree(directory)
                    shutil.rmtree(root() / "downloads" / service, ignore_errors=True)
            if config["enabled"]:
                selected = self.select()
                self.runtime.start(self.service_dir(selected["service"]), self.model_path(**selected))
            return {"ok": True, "service_removed": not remaining, "voice_disabled": disabled}

    def startup(self):
        try:
            from flowgate.workspace.voice.distribution import cleanup_legacy_samples
            from flowgate.workspace.voice.lock import installation_lock
            with installation_lock(root()):
                cleanup_legacy_samples(root())
            if configuration()["enabled"]:
                self.enable(True)
        except Exception:
            self.error = {"code": "voice_module_unavailable", "message": "Voice module failed to start"}
            log.exception("Voice startup failed")

    def shutdown(self):
        with self.lock:
            self.stopping = True
            for event in self.cancel_events.values():
                event.set()
            for trial in self.trials.values():
                trial.stop()
        # Do not block the server's event loop on an inference in progress.
        self.runtime.stop()


manager = Manager()
