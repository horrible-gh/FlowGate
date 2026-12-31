"""Stand-ins for the module rename tests: the moments between two steps of a rename or an upload that a plain HTTP
call cannot produce. Each one swaps single server attributes through ``monkeypatch``, which puts them back."""
from __future__ import annotations

import io
import os
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from testkit.seed import workspace_conversation as chats


def after_the_copy(monkeypatch, action):
    """``action()`` runs right after a rename copied the files."""
    from flowgate.workspace.document.core import module_rename

    real = module_rename._rewrite_attempt_markers

    def interrupted(*args, **kwargs):
        action()
        return real(*args, **kwargs)

    monkeypatch.setattr(module_rename, "_rewrite_attempt_markers", interrupted)


def database_write_fails(monkeypatch, action):
    """The database step of a rename runs ``action()`` and fails."""
    from flowgate.workspace.document.core import module_rename

    def fails(store, rw):
        action()
        raise RuntimeError("database write failed")

    monkeypatch.setattr(module_rename, "rewrite_database", fails)


def short_rename_lock_wait(monkeypatch):
    from flowgate.workspace.document.core import module_rename

    monkeypatch.setattr(module_rename, "lock_wait_sec", lambda: 0.5)


def short_flow_lock_wait(monkeypatch):
    from flowgate.flow.graph.canvas import flow_guard

    monkeypatch.setattr(flow_guard, "FLOW_LOCK_WAIT_SEC", 0.2)


def session_activity_is_due(monkeypatch):
    """The next request records the activity of its session again; returns the ids recorded from here on."""
    from flowgate.account.identity.auth import middleware, session_store

    stamped, real = [], session_store.touch_session
    monkeypatch.setattr(session_store, "touch_session", lambda sid: (real(sid), stamped.append(sid)))
    middleware._activity_seen.clear()
    return stamped


@pytest.fixture
def upload_of(monkeypatch, tmp_path):
    """``upload_of(kind, conversation, user)``: one upload through the server's function; the voice engine is faked."""
    from flowgate.workspace.conversation.media import audio, image, text

    def convert(directory, data, temporary, m4a=False):
        out = temporary / "out.m4a"
        out.write_bytes(data)
        return out

    monkeypatch.setattr(audio.manager, "transcribe",
                        lambda *args, **kwargs: {"text": "spoken", "service": "fake", "elapsed_ms": 1})
    monkeypatch.setattr(audio.manager, "service_dir", lambda service: tmp_path)
    monkeypatch.setattr(audio, "convert", convert)
    calls = {"images": (image, "image", "image_id", chats.png_bytes()),
             "texts": (text, "text", "text_id", b"pasted"),
             "audio": (audio, "audio", "audio_id", b"sound")}

    def upload(kind, conversation, user):
        service, key, id_key, data = calls[kind]
        answer = service.upload(conversation["group_id"], SimpleNamespace(file=io.BytesIO(data)), user)
        return SimpleNamespace(id=answer[key][id_key], data=data)

    upload.data = {kind: call[3] for kind, call in calls.items()}
    return upload


def hold_upload_half_written(monkeypatch):
    """``(half_written, go_on)``: an upload stops with half of its staged file on the disk."""
    from flowgate.workspace.conversation.media import folders

    half_written, go_on = threading.Event(), threading.Event()

    class PausedWrite:
        """The stream of the staged file: half of the bytes reach the disk, the rest wait for ``go_on``."""

        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.stream.close()

        def write(self, data):
            self.stream.write(data[:len(data) // 2])
            self.stream.flush()
            half_written.set()
            assert go_on.wait(10)
            self.stream.write(data[len(data) // 2:])

    def fdopen(fd, mode):
        return PausedWrite(os.fdopen(fd, mode))

    monkeypatch.setattr(folders, "os", SimpleNamespace(**{**vars(os), "fdopen": fdopen}))     # this module only
    return half_written, go_on


def hold_upload_inside_the_guard(monkeypatch):
    """``(inside, go_on)``: an upload stops as it moves its staged file into place, under the Flow guard."""
    inside, go_on = threading.Event(), threading.Event()
    real = os.replace

    def held(src, dst, *args, **kwargs):
        if "_message_upload_tmp" in str(src):
            inside.set()
            assert go_on.wait(10)
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", held)
    return inside, go_on


def commit_fails(monkeypatch):
    """Every transaction opened from here on rolls back where it would commit."""
    from flowgate.infra.db.connection import get_store

    store_class = type(get_store())
    real = store_class._transaction_frame

    @contextmanager
    def frame(self):
        with real(self):
            yield self
            raise RuntimeError("commit failed")

    monkeypatch.setattr(store_class, "_transaction_frame", frame)
