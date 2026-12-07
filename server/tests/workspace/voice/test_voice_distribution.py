"""Offline distribution: legacy cleanup, local-install policy, notice checks, bundle export, safe paths, install lock."""
from pathlib import PurePosixPath
from types import SimpleNamespace

import pytest

from flowgate.workspace.voice import distribution, sanitized
from flowgate.workspace.voice.errors import VoiceError
from flowgate.workspace.voice.lock import installation_lock
from testkit.fakes.workspace_voice import artifact_spec

KOREAN_ARCHIVE = "sherpa-onnx-streaming-zipformer-korean-2024-06-16.tar.bz2"


@pytest.fixture
def bundle(tmp_path):
    """A reviewed engine and model; their files and notices sit in ``source`` the way an offline bundle carries them."""
    source = tmp_path / "source"
    (source / "licenses").mkdir(parents=True)

    def part(name, data, **extra):
        notice = artifact_spec(name + "-LICENSE.txt", f"license of {name}".encode())
        (source / "licenses" / notice["filename"]).write_bytes(f"license of {name}".encode())
        (source / name).write_bytes(data)
        return artifact_spec(name, data, redistribution_allowed=True, notices=[notice], **extra)

    engine, model = part("engine.bin", b"engine-bytes", component_type="engine"), part("model.bin", b"model-bytes")
    ffmpeg = artifact_spec("ffmpeg", b"ff", component_type="ffmpeg")
    return SimpleNamespace(entry={"artifacts": [engine, ffmpeg]}, model=model, source=source, engine=engine, ffmpeg=ffmpeg)


def failure(call, *args, **kwargs) -> VoiceError:
    with pytest.raises(VoiceError) as caught:
        call(*args, **kwargs)
    return caught.value


# ── cleanup_legacy_samples ──────────────────────────────────────────────────

def test_cleanup_removes_only_the_known_application_samples_and_is_repeatable(tmp_path):
    gone = [tmp_path / "services" / "vosk" / "korean-sample.wav", tmp_path / "downloads" / "sherpa-onnx" / "korean-sample.wav.part",
            tmp_path / "downloads" / "sherpa-onnx" / KOREAN_ARCHIVE, tmp_path / "staging" / "job1" / "korean-sample.wav",
            tmp_path / "services" / "sherpa-onnx" / "models" / "zipformer-ko" / "a" / "test_wavs" / "x.wav",
            tmp_path / "staging" / "job1" / "models" / "zipformer-ko" / "test_wavs" / "y.wav"]
    kept = [tmp_path / "services" / "vosk" / "Recording_1.m4a", tmp_path / "services" / "sherpa-onnx" / "models" / "zipformer-ko" / "weights.bin"]
    for path in gone + kept:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"data")

    distribution.cleanup_legacy_samples(tmp_path)
    distribution.cleanup_legacy_samples(tmp_path)

    assert not any(path.exists() for path in gone) and all(path.exists() for path in kept)


def test_cleanup_unlinks_a_sample_folder_that_is_a_link_without_touching_its_target(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.wav").write_bytes(b"user recording")
    model = tmp_path / "services" / "sherpa-onnx" / "models" / "zipformer-ko"
    model.mkdir(parents=True)
    (model / "test_wavs").symlink_to(outside)

    distribution.cleanup_legacy_samples(tmp_path)

    assert not (model / "test_wavs").exists() and (outside / "keep.wav").read_bytes() == b"user recording"


# ── local install policy and reviewed components ────────────────────────────

@pytest.mark.parametrize("extra, refused", [
    ({}, False),
    ({"default_eligible": False}, True),
    ({"excluded_paths": ["samples"]}, True),
    ({"excluded_paths": ["samples"], "sanitized": {"filename": "clean.tar"}}, False),
])
def test_local_install_refuses_restricted_originals(bundle, extra, refused):
    model = {**bundle.model, **extra}

    if refused:
        assert failure(distribution.validate_local_install, bundle.entry, model).code == "voice_redistribution_pending"
    else:
        assert distribution.validate_local_install(bundle.entry, model) is None


def test_redistribution_components_are_the_reviewed_engine_and_model_without_ffmpeg(bundle):
    components = distribution.redistribution_components(bundle.entry, bundle.model)

    assert [component["filename"] for component in components] == ["engine.bin", "model.bin"]


@pytest.mark.parametrize("change", [{"redistribution_allowed": False}, {"notices": []}], ids=["not-allowed", "no-notices"])
def test_a_component_without_review_blocks_redistribution(bundle, change):
    error = failure(distribution.redistribution_components, bundle.entry, {**bundle.model, **change})

    assert (error.code, error.status_code) == ("voice_redistribution_pending", 422) and "model.bin" in error.message


# ── validate_bundle and export_bundle ───────────────────────────────────────

def test_validate_bundle_accepts_supplied_notices_that_match_the_catalog(bundle):
    components = distribution.validate_bundle(bundle.entry, bundle.model, bundle.source)

    assert len(components) == 2


@pytest.mark.parametrize("damage", ["tampered", "missing"])
def test_validate_bundle_refuses_a_changed_or_missing_notice(bundle, damage):
    notice = bundle.source / "licenses" / "model.bin-LICENSE.txt"
    notice.write_bytes(b"changed") if damage == "tampered" else notice.unlink()

    assert failure(distribution.validate_bundle, bundle.entry, bundle.model, bundle.source).code == "voice_offline_notice_invalid"


def test_export_publishes_only_reviewed_files_and_their_notices(bundle, tmp_path):
    destination = distribution.export_bundle(bundle.entry, bundle.model, bundle.source, tmp_path / "out")

    assert destination == tmp_path / "out"
    assert sorted(path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file()) == [
        "engine.bin", "licenses/engine.bin-LICENSE.txt", "licenses/model.bin-LICENSE.txt", "model.bin"]
    assert (destination / "model.bin").read_bytes() == b"model-bytes"


def test_export_never_writes_into_an_existing_folder(bundle, tmp_path):
    (tmp_path / "out").mkdir()

    with pytest.raises(FileExistsError):
        distribution.export_bundle(bundle.entry, bundle.model, bundle.source, tmp_path / "out")


def test_export_refuses_a_component_that_does_not_match_the_catalog_and_creates_no_folder(bundle, tmp_path):
    (bundle.source / "model.bin").write_bytes(b"tampered-bytes")

    error = failure(distribution.export_bundle, bundle.entry, bundle.model, bundle.source, tmp_path / "out")

    assert error.code == "voice_offline_file_invalid" and not (tmp_path / "out").exists()


def test_export_of_an_expanded_engine_publishes_its_reviewed_members_only(bundle, tmp_path):
    member = artifact_spec("run.exe", b"run-bytes", relative_path="Release/run.exe")
    (bundle.source / "run.exe").write_bytes(b"run-bytes")
    engine = {**bundle.engine, "redistribution_layout": "expanded", "expanded": [member]}

    destination = distribution.export_bundle({"artifacts": [engine, bundle.ffmpeg]}, bundle.model, bundle.source, tmp_path / "out")

    assert (destination / "Release" / "run.exe").read_bytes() == b"run-bytes" and not (destination / "engine.bin").exists()
    assert (destination / "licenses" / "engine.bin-LICENSE.txt").is_file()


# ── notice_path, safe_relative, local_model ─────────────────────────────────

def test_notice_path_prefers_the_supplied_file_and_falls_back_to_the_repository_copy(tmp_path):
    notice = {"filename": "x-LICENSE.txt"}
    assert distribution.notice_path(tmp_path, notice).parts[-3:] == ("third_party", "licenses", "x-LICENSE.txt")

    (tmp_path / "licenses").mkdir()
    (tmp_path / "licenses" / "x-LICENSE.txt").write_bytes(b"supplied")

    assert distribution.notice_path(tmp_path, notice) == tmp_path / "licenses" / "x-LICENSE.txt"


@pytest.mark.parametrize("name", ["../x", "/abs", "a/../b", "a:b", "dir /x", "x.", ""])
def test_safe_relative_refuses_paths_that_could_escape(name):
    error = failure(sanitized.safe_relative, name)

    assert (error.code, error.status_code) == ("voice_archive_invalid", 422)


@pytest.mark.parametrize("name", ["ok.txt", "sub/ok.txt", "sub\\ok.txt"])
def test_safe_relative_returns_the_normalised_relative_path(name):
    assert sanitized.safe_relative(name) == PurePosixPath(name.replace("\\", "/"))


def test_local_model_uses_the_reviewed_sanitized_package_of_a_restricted_model():
    plain = {"filename": "m.tar", "sha256": "aa", "size_bytes": 9}
    clean = {"filename": "clean.tar", "size_bytes": 5, "sha256": "bb", "members": [{"filename": "w"}]}
    restricted = {**plain, "excluded_paths": ["samples"], "sanitized": clean}

    local = sanitized.local_model(restricted)

    assert sanitized.local_model(plain) is plain
    assert (local["filename"], local["size_bytes"], local["sha256"], local["excluded_paths"]) == ("clean.tar", 5, "bb", [])
    assert local["sanitized_from"] == "aa"
    assert failure(sanitized.local_model, {**plain, "excluded_paths": ["samples"]}).code == "voice_redistribution_pending"


# ── installation_lock ───────────────────────────────────────────────────────

def test_the_installation_lock_admits_one_installer_at_a_time(tmp_path):
    with installation_lock(tmp_path):
        with pytest.raises(VoiceError) as caught:
            with installation_lock(tmp_path):
                pytest.fail("a second installer got the lock")
    assert (caught.value.code, caught.value.status_code) == ("voice_install_in_progress", 409)

    with installation_lock(tmp_path):
        pass
