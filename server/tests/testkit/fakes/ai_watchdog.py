"""Controllable observations for the real local and remote progress watchdogs."""
import threading

import pytest


class LiveProcess:
    def poll(self):
        return None


class RemoteJobs:
    """A remote job first starts, then reaches the stall threshold, then ends."""

    def __init__(self, watchdog, terminal):
        self.watchdog = watchdog
        self.polls = iter([(0.0, "STARTED"), (500.0, "STARTED"), (500.0, terminal)])
        self.cancelled = []

    def advance_ai_jobs(self):
        pass

    def get_ai_job(self, job_id, attempt_id):
        self.watchdog.now, status = next(self.polls)
        return {"status": status}

    def cancel_ai_job(self, job_id, attempt_id):
        self.cancelled.append(job_id)


class Watchdog:
    """Drive time and external signals without replacing the decision to stop a run."""

    def __init__(self, monkeypatch):
        from flowgate.ai.invoke import service
        from flowgate.ai.invoke.engine.providers import cli, remote

        self.patch = monkeypatch
        self.now = 500.0
        self.document_seq = 1
        self.runs = {}
        self.process = LiveProcess()
        self.kills = []
        self.claims = []
        monkeypatch.setattr(service, "_runs", self.runs)
        monkeypatch.setattr(service, "_now_mono", lambda: self.now)
        monkeypatch.setattr(cli.process_runner, "kill_process_tree", self.kills.append)
        monkeypatch.setattr(cli.process_runner, "process_tree_snapshot", lambda proc: None)
        monkeypatch.setattr(cli.oracle, "_observe_group_max_seq", lambda run: self.document_seq)
        monkeypatch.setattr(cli.selfcheck_progress, "poll", lambda run, at: False)
        monkeypatch.setattr(remote, "REMOTE_POLL_SEC", 0.001)

    def claim(self, run):
        from flowgate.ai.invoke.engine.providers import cli

        return cli._claim_watchdog_kill(run, self.process, threading.Event(), "no_progress", self.now)

    def watch_cli(self, run, before_first_claim, next_tick):
        from flowgate.ai.invoke.engine.providers import cli

        claim = cli._claim_watchdog_kill

        def observed(record, proc, stop, kind, now):
            self.claims.append(now)
            if len(self.claims) == 1:
                before_first_claim()
            won = claim(record, proc, stop, kind, now)
            self.now = next_tick
            return won

        self.patch.setattr(cli, "_claim_watchdog_kill", observed)
        return cli._progress_watchdog_loop(run, self.process, threading.Event(), interval=0.001)

    def watch_remote(self, run, jobs, info, before_confirm=None):
        from flowgate.ai.invoke.engine.providers import remote

        run["cancel_event"] = threading.Event()
        if before_confirm:
            confirm = remote._confirm_no_progress

            def observed(record):
                before_confirm()
                return confirm(record)

            self.patch.setattr(remote, "_confirm_no_progress", observed)
        return remote._watch(jobs, run, "job-1", "att-1", info)

    @staticmethod
    def confirm_remote(run):
        from flowgate.ai.invoke.engine.providers import remote

        return remote._confirm_no_progress(run)

    @staticmethod
    def remote_sample(run, previous_seq):
        from flowgate.ai.invoke.engine.providers import remote

        progress = remote._RemoteProgress(run)
        progress.started, progress.doc_mark = True, previous_seq
        return progress.stalled("STARTED")


@pytest.fixture
def watchdog(monkeypatch):
    return Watchdog(monkeypatch)
