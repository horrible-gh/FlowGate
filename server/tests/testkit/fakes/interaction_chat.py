"""Live chat runs for the interaction/chat tests.

A chat AI run is started the way a user starts it: ``POST /api/v1/ai-invoke/start`` with ``action_scope=chat``.
The provider is a registered one whose executor is the ``ai_executor`` stand-in that keeps the run live until
``finish``. The worker token of the run is the one the executor receives with the run record.

Run numbers restart at ``..._000001`` in every test database, while the chat command service and the chat gate keep
their closed-run marks for the life of the process, keyed by run id. So each test gets its own block of run numbers:
the fixture burns the daily counter up to the block's start through the public allocator, and no mark of an earlier
test can name a run of a later one. Nothing of the server's state is cleared.

Only the hold limit of ``ai_executor`` is raised here, so that a held run outlives a slow test. The command queue's
controller runs while a live run exists, so that an approved command is executed.

For the restart recovery of edit-once calls: ``db_lease_recovery`` keeps group leases on the test database with no
remote Job holds and no waits between restore tries; ``instant_command_stop`` stops a cancelled chat run's commands at
once; ``scripted_lease_stamps(stamps)`` gives the lease table's next stamps; ``failing_restore`` makes the stored
restore of edit-once raise; ``failing_cancel_mark()`` makes recording a cancel on the lease raise.
"""
from __future__ import annotations

import itertools

import pytest

HOLD_SECONDS = 60
RUN_BLOCK = 20
_turns = itertools.count(1)
_blocks = itertools.count(1)


def isolate_run_ids() -> None:
    """Move the daily run counter of this test's database to the start of a block no earlier test used."""
    from flowgate.ai.invoke.repository import ai_run_identity

    floor = next(_blocks) * RUN_BLOCK
    serial = 0
    while serial < floor:
        serial = int(ai_run_identity.allocate().rsplit("_", 1)[1])


class LiveChatRun:
    """One running chat AI run: ``run_id``, ``token`` (the worker's bearer), ``record``, ``finish()``, ``cancel()``."""

    def __init__(self, client, executor, runtime, run_id: str, token: str, doc_id: str, record: dict):
        self._client, self._executor, self._runtime = client, executor, runtime
        self.run_id, self.token, self.doc_id, self.record = run_id, token, doc_id, record

    @property
    def live(self) -> bool:
        return bool(self._runtime.is_run_live(self.run_id))

    def finish(self, outcome: str = "done") -> None:
        """Let the provider execution return: ``done`` ends the run as a finished AI answer does; ``failed`` as a
        provider that could not run (``spawn_failed``); ``timed_out`` as the watchdog's time-limit kill."""
        from testkit import wait

        if outcome == "failed":
            self._executor.answer("spawn_failed", "no command")
        elif outcome == "timed_out":
            self.record["timed_out"] = True
        self._executor.release()
        wait.until(lambda: not self.live, timeout=30, message=f"run {self.run_id} did not finish")

    def cancel(self):
        """The user's cancel request of the run; returns the response."""
        return self._client.post(f"/api/v1/ai-invoke/{self.run_id}/cancel")

    def detail(self) -> dict:
        """The run as the public run read answers it (``GET /api/v1/ai-invoke/{run_id}``)."""
        response = self._client.get(f"/api/v1/ai-invoke/{self.run_id}")
        assert response.status_code == 200, response.text
        return response.json()

    def ended(self) -> dict:
        """The public run read once the run is finished: ``status`` ``finished`` with its ``end_reason``."""
        from testkit import wait

        def read():
            body = self.detail()
            return body if body["status"] == "finished" else None

        return wait.until(read, timeout=30, message=f"run {self.run_id} did not end")

    def with_budget(self, seconds: int) -> dict:
        """A copy of the run record whose hard ceiling is ``seconds`` away (the budget a command may use is that
        minus the safety margin): what the command service sees of a run that has used most of its time."""
        return {**self.record, "chat_timeout_policy": True, "chat_timeout_sec": seconds}


@pytest.fixture
def short_approval_wait(monkeypatch):
    """The longest an API-provider command waits for the user's approval is one second instead of fifteen minutes."""
    from flowgate.interaction.chat.session import contracts

    monkeypatch.setattr(contracts, "APPROVAL_WAIT_MAX_SEC", 1)


@pytest.fixture
def live_chat(client, ai_executor, storage_root, command_controller):
    """Factory ``live_chat(flow, chat, mode="edit", policy="user_approval")`` -> ``LiveChatRun``.

    ``mode`` is the user's source access of the chat (``read_only``, ``execute``, ``edit``); ``policy`` the command
    policy; ``keep_settings`` starts a further run under the settings the first run saved. Every run stays live until ``finish``; the fixture finishes the rest at the end of the test.
    """
    from flowgate.ai.invoke.engine import runtime
    from testkit import seed, wait
    from testkit.fakes import ai

    held_before = ai.HOLD_LIMIT_SECONDS
    ai.HOLD_LIMIT_SECONDS = HOLD_SECONDS
    isolate_run_ids()
    runs: list[LiveChatRun] = []

    def start(flow: dict, chat: dict, *, mode: str = "edit", policy: str = "user_approval",
              keep_settings: bool = False) -> LiveChatRun:
        if not keep_settings:  # the group refuses a settings change while one of its runs is live
            scope = {"project_id": flow["project_id"], "group_id": flow["group_id"]}
            saved = client.patch("/api/v1/me/chat-settings", params=scope,
                                 json={"source_access_mode": mode, "command_policy": policy})
            assert saved.status_code == 200, saved.text
        turn = client.post(f"/api/v1/documents/{chat['doc_id']}/conversation/turn",
                           json={"body": "Please look at the repository.", "idempotency_key": f"turn-key-{next(_turns):06d}"})
        assert turn.status_code == 201, turn.text
        provider = seed.providers.register_provider()
        calls_before = len(ai_executor.calls)
        ai_executor.hold()
        _, module, number = flow["group_id"].split(".")
        started = client.post("/api/v1/ai-invoke/start", json={
            "project": flow["project_id"], "module": module, "group": number, "doc_ref": chat["doc_id"],
            "action_scope": "chat", "mode": "single", "provider_id": provider["id"]})
        assert started.status_code == 200, started.text
        body = started.json()
        run_id = (body.get("run") or body).get("run_id")
        assert run_id, body
        wait.until(lambda: len(ai_executor.calls) > calls_before, timeout=30, message=f"no provider call: {body}")
        record = ai_executor.calls[-1]["run"]
        run = LiveChatRun(client, ai_executor, runtime, run_id, record["raw_token"], chat["doc_id"], record)
        runs.append(run)
        return run

    yield start
    ai_executor.release()
    for run in runs:
        try:
            wait.until(lambda: not run.live, timeout=30)
        except AssertionError:
            pass
    ai.HOLD_LIMIT_SECONDS = held_before


def _drop(db_path, tables: tuple[str, ...], triggers: tuple[str, ...]) -> None:
    """Remove tables (and the triggers other tables keep on them) from the test's own copy of the migrated database."""
    import sqlite3

    connection = sqlite3.connect(str(db_path))
    try:
        for name in triggers:
            connection.execute(f"DROP TRIGGER IF EXISTS {name}")
        for name in tables:
            connection.execute(f"DROP TABLE IF EXISTS {name}")
        connection.commit()
    finally:
        connection.close()


@pytest.fixture
def no_chat_role_record(db_path):
    """A test database as a server that has not applied the chat card-role migration (190) leaves it: the chat's own
    role record is missing. Prepared with the database, before any server code runs."""
    _drop(db_path, ("chat_card_role_audit",), ("trg_chat_card_role_audit_group_deleted",))


@pytest.fixture
def no_ai_role_tables(db_path):
    """A test database as a server that has not applied the AI role migration (163) leaves it: the card role init
    table is missing, so the role feature is off."""
    _drop(db_path, ("graph_node_role_init",), ("trg_graph_node_role_init_group_deleted",))


LOCKED = "database is locked"


def _locked(*args):
    raise RuntimeError(LOCKED)


@pytest.fixture
def db_lease_recovery(monkeypatch):
    """Group leases on the test database (not the per-phase memory store), no remote Job holds, no waits between
    restore tries of the startup recovery."""
    from flowgate.ai.invoke.engine import admission_recovery
    from flowgate.ai.invoke.engine.providers import remote_supervisor
    from flowgate.ai.invoke.repository import group_ai_leases

    monkeypatch.setattr(group_ai_leases, "_using_memory", lambda: False)
    monkeypatch.setattr(remote_supervisor, "held_run_ids", lambda: set())
    monkeypatch.setattr(admission_recovery, "_RESTORE_RETRY_DELAYS_SEC", (0, 0))


@pytest.fixture
def instant_command_stop(monkeypatch):
    """A cancelled chat run's commands stop at once: ``chat_run_cancel`` announces the stop and reports it done."""
    from flowgate.ai.invoke import chat_run_hooks

    def stop_commands(run, announce):
        announce()
        return True

    monkeypatch.setattr(chat_run_hooks, "chat_run_cancel", stop_commands)


@pytest.fixture
def scripted_lease_stamps(monkeypatch):
    """``scripted_lease_stamps(stamps)``: the group lease table's next microsecond stamps (``stamp_us``) are
    ``stamps``, in order; a call past the last one raises ``IndexError``."""
    from flowgate.ai.invoke.repository import group_ai_leases

    def script(stamps):
        queue = list(stamps)
        monkeypatch.setattr(group_ai_leases, "stamp_us", lambda: queue.pop(0))

    return script


class FailingRestore:
    """The stored restore of edit-once (``user_chat_source_access.restore_once``) raising as a locked database does.

    ``fail(times=None)`` makes the next ``times`` calls raise (``None``: every call until ``heal()``); calls past them
    go to the real function. ``heal()`` puts the real function back. ``failures`` counts the calls that raised.
    """

    def __init__(self, monkeypatch, module):
        self._monkeypatch, self._module = monkeypatch, module
        self._real = module.restore_once
        self._left: "int | None" = None
        self.failures = 0

    def fail(self, times: "int | None" = None) -> None:
        self._left = times
        self._monkeypatch.setattr(self._module, "restore_once", self._call)

    def heal(self) -> None:
        self._monkeypatch.setattr(self._module, "restore_once", self._real)

    def _call(self, *args):
        if self._left is None or self._left > 0:
            if self._left is not None:
                self._left -= 1
            self.failures += 1
            raise RuntimeError(LOCKED)
        return self._real(*args)


@pytest.fixture
def failing_restore(monkeypatch):
    """A ``FailingRestore``; the restore stays real until ``fail()``."""
    from flowgate.interaction.chat.repository import user_chat_source_access

    return FailingRestore(monkeypatch, user_chat_source_access)


@pytest.fixture
def failing_cancel_mark(monkeypatch):
    """``failing_cancel_mark()``: from then on, recording a cancel on the group lease (``mark_cancel_requested``)
    raises as a locked database does."""
    from flowgate.ai.invoke.repository import group_ai_leases

    def fail():
        monkeypatch.setattr(group_ai_leases, "mark_cancel_requested", _locked)

    return fail
