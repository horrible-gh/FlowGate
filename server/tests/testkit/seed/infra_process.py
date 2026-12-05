"""Command queue rows and server owners for the ``infra/process`` queue tests.

A claim is written through ``command_runs.claim`` (the controller's own step), so a test can put a
request in the state "a worker of some server took it" without starting a process, and give it a
lease that has already lapsed or still holds. Every builder needs the ``store`` fixture.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid

OWNER_KINDS = ("dead", "this", "live", "foreign", "unknown")


def python_argv(code: str, *args: str) -> list[str]:
    """A command that runs ``code`` with this interpreter."""
    return [sys.executable, "-c", code, *args]


def register_dead_instance(instance_id: str | None = None) -> str:
    """A server instance of this node whose process is gone (a finished child's pid)."""
    from flowgate.delivery.gate.repository import git_concurrency
    from flowgate.infra.git.locks import instance_registry

    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    instance_id = instance_id or "inst_" + uuid.uuid4().hex[:16]
    git_concurrency.insert_instance(instance_id, instance_registry.node_key(), child.pid, None)
    return instance_id


def register_live_instance() -> str:
    """Another server instance of this node whose process (this one) is alive."""
    from flowgate.delivery.gate.repository import git_concurrency
    from flowgate.delivery.report.self_check import executor
    from flowgate.infra.git.locks import instance_registry

    instance_id = "inst_" + uuid.uuid4().hex[:16]
    git_concurrency.insert_instance(instance_id, instance_registry.node_key(), os.getpid(),
                                    executor.start_identity(os.getpid()))
    return instance_id


def register_foreign_instance() -> str:
    """A server instance of another node: no OS view of it, so its death cannot be proved."""
    from flowgate.delivery.gate.repository import git_concurrency

    instance_id = "inst_" + uuid.uuid4().hex[:16]
    git_concurrency.insert_instance(instance_id, "other-node-" + uuid.uuid4().hex[:8], os.getpid(), None)
    return instance_id


def this_server_owner(worker: str = "w1") -> str:
    """The claim a worker of this server holds (instance id, or ``proc:<pid>`` before registration)."""
    from flowgate.infra.git.locks import instance_registry

    return f"{instance_registry.current_instance_id() or f'proc:{os.getpid()}'}#{worker}"


def owner(kind: str, worker: str = "w1") -> str:
    """A claim owner string of one of ``OWNER_KINDS``: a dead server, this server (its worker
    thread is not running), a live other server, a server of another node, a server nobody knows."""
    if kind == "dead":
        return f"{register_dead_instance()}#{worker}"
    if kind == "this":
        return this_server_owner(worker)
    if kind == "live":
        return f"{register_live_instance()}#{worker}"
    if kind == "foreign":
        return f"{register_foreign_instance()}#{worker}"
    if kind == "unknown":
        return f"inst_ghost_{uuid.uuid4().hex[:8]}#{worker}"
    raise ValueError(f"unknown owner kind: {kind!r}")


def claimed_run(line: str, claim_owner: str, cwd, *, argv: list[str] | None = None, lease_offset: float = -120,
                ram_mb: int = 0, **enqueue_kwargs) -> dict:
    """Register a request and claim it as ``claim_owner`` (queued -> running) without a worker.

    ``lease_offset`` is the lease end relative to now in seconds: negative = already lapsed.
    """
    from flowgate.infra.process import command_queue, command_runs

    row = command_queue.enqueue(line, argv or ["unused"], cwd, **enqueue_kwargs)
    if not command_runs.claim(row["run_id"], claim_owner, command_runs.stamp(lease_offset), ram_mb):
        raise RuntimeError(f"request {row['run_id']} could not be claimed")
    return command_runs.get(row["run_id"])

