"""Subprocess/CLI transport (`provider_cli.py`).

Spawning a provider CLI in its own process group, the progress watchdog that kills a
run that has gone quiet past its threshold, exit-code and dying-message recovery, and
the shell/launch resolution each vendor CLI needs. No run state, no registry, no
judging -- exactly the CLI half of what `worker.py` orchestrates.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.infra.db.connection import now_iso
from flowgate.infra.process import process_runner
from flowgate.account.settings.ai import service as ai_settings_service
from flowgate.workspace.project.settings.command_template import (
    UnresolvedVariableError,
    no_mask,
    output_mask,
    resolve_for_run,
)

# Not a transport of `worker.py` itself (the review: transport must not import the
# orchestration it is transport FOR). The watchdog primitives this module used to reach
# there -- the absolute-ceiling clock and the progress probes -- are pure/constant-only,
# so they live in `runtime` (parameters) and `oracle` (progress probes).
from flowgate.delivery.report.self_check import progress as selfcheck_progress

from flowgate.ai.invoke.engine import oracle
from flowgate.ai.invoke.engine.providers import remote as provider_remote
from flowgate.ai.invoke.engine.runtime import (
    OUTPUT_TAIL_BYTES,
    PROBE_CANCELLED,
    PROBE_EXECUTION_FAILED,
    PROBE_LAUNCH_FAILED,
    PROBE_OK,
    PROBE_TIMEOUT,
    ProbeOutcome,
    STALL_POLL_INTERVAL_SEC,
    STALL_WATCHDOG_JOIN_SEC,
    _RUN_ID_RE,
    _absolute_cap_sec,
    _absolute_remaining_sec,
    _create_scratch,
    _delete_owned_scratch,
    _mark_scratch_completed,
    _next_run_id,
    _svc,
    no_progress_due,
    progress_window_lock,
    _validate_scratch_manifest,
    logger,
)


def _canonicalize_cli_prompt(prompt: str, operator_api_base: str) -> tuple[str, str]:
    """Rewrite only exact operator-base occurrences and return the exported base."""
    agent_api_base = _svc()._resolve_agent_api_base(operator_api_base)
    if agent_api_base and operator_api_base and agent_api_base != operator_api_base:
        prompt = prompt.replace(operator_api_base, agent_api_base)
    return prompt, agent_api_base or operator_api_base


# ── No-progress watchdog ─────────────────────────────────────
#
# `_cli_execute` waits for the worker with a single `communicate(timeout=...)`, so the
# only question it could ever ask was "has the clock run out?". the review measured both
# ways that goes wrong on a fixed hour: a 74-minute TR hop that was still registering
# documents got cut off, and a worker that died in its first minutes still held its
# group for the remaining 59. This watchdog asks the other question — "is anything
# still happening?" — beside that wait, on its own thread, and answers it from the two
# signals the run already carries: the group's document max-seq and `git status` on the
# group worktree. The stdin prompt is still handed to `communicate()` exactly once and
# the watchdog never touches the pipes.
_watchdog_kill_lock = threading.Lock()


def _claim_watchdog_kill(run: dict, proc, stop_event: threading.Event,
                         kind: str, now: float) -> bool:
    """Decide — once — whether the watchdog may end this process tree.

    Every other exit owns the same process, so the claim is taken under a lock and
    re-checks all of them: the run thread already past `communicate()` (`stop_event`), a
    user cancel (which outranks the clock in `_classify_end_reason` and must stay
    `cancelled`), an earlier tick's claim, and a child that exited on its own between the
    poll and here. Losing any of those races means doing nothing at all.

    A ``no_progress`` claim also re-reads the no-progress anchor: a progress record
    (``runtime.note_test_record_progress``) moves it from a request thread, so the tick's
    own verdict may already be stale. The re-check and the ``watchdog_kill`` mark happen
    under ``progress_window_lock()`` -- the lock that record takes -- so a record either
    lands first and wins (no kill) or lands after the mark and credits nothing.
    """
    with _watchdog_kill_lock, progress_window_lock():
        if stop_event.is_set():
            return False
        cancel_event = run.get("cancel_event")
        if cancel_event is not None and cancel_event.is_set():
            return False
        if run.get("watchdog_kill") is not None:
            return False
        if proc.poll() is not None:
            return False
        if kind == "no_progress" and not no_progress_due(run, now):
            return False
        anchor = run.get("stall_anchor_mono")
        if anchor is None:
            anchor = run["started_mono"]
        run["watchdog_kill"] = {
            "kind": kind,                       # "no_progress" | "absolute_cap"
            "stalled_sec": int(max(0.0, now - anchor)),
            "elapsed_sec": int(max(0.0, now - run["started_mono"])),
            "threshold_sec": int(run.get("timeout_sec") or 0),
            "absolute_cap_sec": run.get("chat_timeout_sec") if run.get("chat_timeout_policy") else _absolute_cap_sec(),
            "last_progress_at": run.get("last_progress_at"),
            "progress_observations": int(run.get("progress_observations") or 0),
            "attempt_no": int(run.get("attempt_no") or 0),
            "progress_evidence": {
                "document": run.get("last_document_progress"),
                "source": run.get("last_source_progress"),
                "self_check": run.get("last_self_check_progress"),
                # a test_run hop's own evidence upload / result record (runtime.note_test_record_progress)
                "test_record": run.get("last_test_record_progress"),
                "self_check_observation": run.get("self_check_observation", "none"),
                "stall_basis": run.get("stall_basis") or run.get("last_progress_signal") or "attempt_start",
            },
        }
        # The same flag an expired `communicate()` raises, so this ends as end_reason
        # "timeout" / stop_code "timeout" and NEVER as a provider spawn_failed or
        # fast_fail. `watchdog_kill` is the minimal in-memory mark that tells the
        # two kinds apart; the earlier implementation turns it into the durable sentence. No new stop code and
        # no new column here.
        run["timed_out"] = True
        claim = run["watchdog_kill"]
    logger.warning(
        "ai-invoke %s: %s — ending the worker (stalled %ss of %ss, elapsed %ss of %ss)",
        run.get("run_id"), kind, claim["stalled_sec"], claim["threshold_sec"],
        claim["elapsed_sec"], claim["absolute_cap_sec"],
    )
    try:
        process_runner.kill_process_tree(proc)
    except Exception:
        logger.warning("ai-invoke %s: watchdog kill failed", run.get("run_id"), exc_info=True)
    return True


def _progress_watchdog_loop(run: dict, proc, stop_event: threading.Event,
                            interval: float = STALL_POLL_INTERVAL_SEC) -> Optional[str]:
    """The poll body. Returns the kill kind, or None if it never killed anything."""
    source_root = Path(run["source_root"]) if run.get("source_root") else None
    # The run's OWN start snapshot is the first comparison point, and every tick
    # after that is compared with the previous SUCCESSFUL read. Comparing forever against
    # the baseline instead would count one early edit as progress on every later tick — a
    # worker that wrote a single file and then hung would look busy until the ceiling.
    git_watermark = run.get("dirty_baseline")
    # A run with no source tree at all (the scratch fallback) has no source signal to
    # fail: that is not an unreadable sample, and treating it as one would disable the
    # guard outright for those runs. The document signal alone speaks for them.
    git_enabled = source_root is not None and source_root.is_dir()
    doc_watermark = run.get("baseline_seq")  # document sequence baseline
    if not git_enabled:
        logger.info("ai-invoke %s: progress watchdog has no source tree — documents only",
                    run.get("run_id"))
    # subprocess liveness is a THIRD, weaker signal, read independently of the
    # two above -- its own first successful read is a baseline only (a run that already
    # has children when the watchdog starts must not look like it just spawned them), and
    # its failures never touch `readable` (an unsupported/unreadable process
    # snapshot must never fail the provider or the document/source progress gate).
    process_watermark = None

    while not stop_event.wait(interval):
        now = _svc()._now_mono()
        cancel_event = run.get("cancel_event")
        if cancel_event is not None and cancel_event.is_set():
            return None
        if proc.poll() is not None:
            return None
        # The ceiling is unconditional: it does not care how much progress there
        # has been, and it does not need a readable sample to be true.
        if _absolute_remaining_sec(run) <= 0:
            return "absolute_cap" if _claim_watchdog_kill(
                run, proc, stop_event, "absolute_cap", now) else None

        if run.get("chat_timeout_policy"):
            continue
        moved: list[str] = []
        # Independent optional observer: an error cannot disable document/Git guards.
        try:
            if selfcheck_progress.poll(run, now_iso()):
                moved.append("self_check")
        except Exception:
            run["self_check_observation"] = "unavailable"
        readable = True
        seq = oracle._observe_group_max_seq(run)
        if seq is None:
            readable = False
        elif doc_watermark is None:
            doc_watermark = seq                      # first reading: nothing to compare to
        elif seq > doc_watermark:
            doc_watermark = seq
            moved.append("document")
        if git_enabled:
            paths = _svc()._git_status_paths(source_root)
            if paths is None:
                readable = False
            elif git_watermark is None:
                git_watermark = paths
            elif paths != git_watermark:
                git_watermark = paths
                moved.append("source")               # added AND removed paths both count

        # process liveness never feeds `readable` or `moved` above -- a
        # snapshot failure here must not touch the no-progress gate, and a snapshot
        # CHANGE must not touch it either (a live/churning subprocess must never
        # reset `stall_anchor_mono` on its own). It only ever writes `last_activity_*`.
        process_moved = False
        try:
            snapshot = process_runner.process_tree_snapshot(proc)
        except Exception:
            snapshot = None
            logger.warning("ai-invoke %s: process snapshot raised — treating as unavailable",
                           run.get("run_id"), exc_info=True)
        if snapshot is not None:
            if process_watermark is None:
                process_watermark = snapshot          # first reading: baseline only
            elif snapshot != process_watermark:
                process_watermark = snapshot
                process_moved = True

        for signal in ("document", "source"):
            if signal in moved:
                run["last_" + signal + "_progress"] = {"at": now_iso(), "kind": signal}

        if moved or process_moved:
            # A document/source tick is strong progress AND weak activity at once;
            # a process-only tick is activity alone. Either way `last_activity_*` is the
            # one field both paths write.
            activity_signals = list(moved)
            if process_moved:
                activity_signals.append("process")
            run["last_activity_at"] = now_iso()
            run["last_activity_signal"] = ",".join(activity_signals)
            run["activity_observations"] = int(run.get("activity_observations") or 0) + 1

        if moved:
            # One signal actually moving is enough — the other one
            # standing still proves nothing about it. Under the progress record's lock and
            # never backwards: `now` was read before this tick's samples, and a record
            # that landed meanwhile already holds a later anchor.
            with progress_window_lock():
                anchor = run.get("stall_anchor_mono")
                run["stall_anchor_mono"] = now if anchor is None else max(anchor, now)
                run["last_progress_mono"] = now
                run["last_progress_at"] = now_iso()
                run["last_progress_signal"] = ",".join(moved)
                run["stall_basis"] = run["last_progress_signal"]
                run["progress_observations"] = int(run.get("progress_observations") or 0) + 1
            continue
        if not readable:
            # An unreadable sample means "unknown", not "nothing
            # happened". Warn and let the next tick decide. A permanently blind run is
            # still ended on time by the ceiling above.
            logger.warning("ai-invoke %s: progress watchdog sample was unreadable — retrying",
                           run.get("run_id"))
            continue
        if no_progress_due(run, now):
            if _claim_watchdog_kill(run, proc, stop_event, "no_progress", now):
                return "no_progress"
            if not no_progress_due(run, now):
                # A progress record landed between this tick's read and the claim
                # (the claim re-reads the anchor under the record's lock): the run is
                # moving again, so keep watching instead of giving the attempt up.
                continue
            return None
    return None


def _start_progress_watchdog(run: dict, proc,
                             interval: float = STALL_POLL_INTERVAL_SEC) -> tuple:
    """Start the watchdog for ONE attempt. Returns (stop_event, thread)."""
    stop_event = threading.Event()
    # Each attempt opens its own no-progress window — a fresh worker cannot be charged
    # for the silence of the one before it. The ABSOLUTE ceiling deliberately does NOT
    # reset: it is measured from started_mono, which `_reset_attempt_state` keeps.
    run["stall_anchor_mono"] = _svc()._now_mono()
    run["stall_basis"] = "attempt_start"
    run["watchdog_kill"] = None
    thread = threading.Thread(
        target=_progress_watchdog_loop, args=(run, proc, stop_event, interval),
        name=f"ai-invoke-watchdog-{run.get('run_id')}", daemon=True,
    )
    thread.start()
    return stop_event, thread


def _stop_progress_watchdog(stop_event: Optional[threading.Event], thread,
                            run_id: Optional[str] = None) -> None:
    """Stop and join the watchdog on EVERY exit of the attempt.

    Called from `_cli_execute`'s finally, so a natural exit, a TimeoutExpired, a broken
    stdin pipe, a user cancel and a fast-fail all come through here. The join matters as
    much as the event: a thread left running would still hold a `proc` the next attempt
    is about to replace.
    """
    if stop_event is None:
        return
    stop_event.set()
    if thread is None:
        return
    thread.join(timeout=STALL_WATCHDOG_JOIN_SEC)
    if thread.is_alive():
        # It can no longer kill anything — `_claim_watchdog_kill` re-reads stop_event
        # under the lock — but it should not have taken this long, so say so.
        logger.warning("ai-invoke %s: progress watchdog did not stop within %ss",
                       run_id, STALL_WATCHDOG_JOIN_SEC)


# ── CLI adapter ─────────────────────────────────────────────────

_CLI_LAUNCH_AUDIT_SCHEMA = "flowgate.external-cli-launch.v1"


def _shell_kind() -> str:
    return "windows_cmd" if os.name == "nt" else "posix_sh"


def _stable_provider_kind(provider: dict) -> str:
    kind = str(provider.get("kind") or "").lower()
    return kind if kind in {"codex", "claude"} else "other"


def _audit_cli_launch(decision: dict) -> None:
    """Emit exactly one secret-free, line-safe launch decision event."""
    allowed = {
        "schema", "event", "decision", "reason", "run_id", "provider_kind",
        "cwd_source", "spawn_cwd", "agent_cwd", "cwd_transition",
        "shell_kind", "is_unc",
    }
    event = {key: decision.get(key) for key in allowed}
    event["schema"] = _CLI_LAUNCH_AUDIT_SCHEMA
    event["event"] = "external_cli_launch_decision"
    try:
        logger.info("ai-invoke cli spawn decision %s", json.dumps(event, ensure_ascii=True))
    except Exception:
        pass  # logging must never affect the launch outcome


def _blocked_cli_launch(run: dict, provider: dict, reason: str) -> dict:
    return {
        "decision": "blocked", "reason": reason,
        "run_id": run.get("run_id") if _RUN_ID_RE.fullmatch(str(run.get("run_id") or "")) else "<invalid>",
        "provider_kind": _stable_provider_kind(provider),
        "cwd_source": None, "spawn_cwd": None, "agent_cwd": None,
        "cwd_transition": None, "shell_kind": _svc()._shell_kind(),
        "is_unc": None,
    }


def _resolve_cli_launch(provider: dict, run: dict, command: str) -> tuple[Optional[dict], str]:
    """Resolve the sole product CLI spawn contract, or fail closed with a fixed code.

    Product runs always carry project_id and therefore must prove the current run scratch
    manifest even when a group worktree is the agent cwd (the scratch is still the UNC
    bootstrap and temp/cache boundary). The project-less compatibility branch exists only
    for older isolated unit harnesses; start_run never creates such a run.
    """
    scratch = Path(run.get("scratch_dir") or "")
    project_id = run.get("project_id")
    run_id = str(run.get("run_id") or "")
    if project_id:
        from flowgate.ai.invoke.repository import ai_run_identity
        nonce = run.get("execution_nonce")
        try:
            if not ai_run_identity.scratch_owner(project_id, run_id, nonce):
                return None, "scratch_owner_mismatch"
        except Exception:
            return None, "scratch_owner_unconfirmed"
        manifest, reason = _validate_scratch_manifest(project_id, run_id, scratch, nonce)
        if manifest is None:
            return None, f"scratch_{reason}"
    try:
        scratch_abs = scratch.resolve(strict=True)
    except (OSError, RuntimeError):
        return None, "scratch_unavailable"
    if not scratch_abs.is_absolute() or not scratch_abs.is_dir() or _svc()._is_reparse_or_symlink(scratch):
        return None, "scratch_unavailable"

    source = Path(run["source_root"]) if run.get("source_root") else None
    agent_cwd = scratch_abs
    cwd_source = "run_scratch"
    if source is not None and source.is_dir() and not project_id:
        # Test-only legacy run shape; real runs are covered by the manifest branch above.
        agent_cwd = source.absolute() if str(source).startswith("\\\\") else source.resolve(strict=True)
        cwd_source = "group_worktree"

    effective_command, effective_cwd = process_runner.unc_safe_shell(command, agent_cwd)
    is_unc = str(agent_cwd).startswith("\\\\")
    if effective_cwd is None:
        if not scratch_abs.is_absolute() or str(scratch_abs).startswith("\\\\"):
            return None, "unc_bootstrap_unavailable"
        spawn_cwd = scratch_abs
        transition = "pushd"
    else:
        spawn_cwd = Path(effective_cwd).resolve(strict=True)
        transition = "none"
    if not spawn_cwd.is_absolute() or not spawn_cwd.is_dir():
        return None, "spawn_cwd_unavailable"
    return {
        "decision": "launch", "reason": None, "run_id": run_id,
        "provider_kind": _stable_provider_kind(provider), "cwd_source": cwd_source,
        "spawn_cwd": str(spawn_cwd), "agent_cwd": str(agent_cwd),
        "cwd_transition": transition,
        "shell_kind": _svc()._shell_kind(),
        "is_unc": is_unc, "effective_command": effective_command,
    }, "valid"


def _prepare_cli_command(kind: str, command: str, last_message_file: Path) -> str:
    """The stored CLI command as a launch actually runs it (run and probe share this).

    injects codex's --skip-git-repo-check when the stored command lacks
    it. The cwd resolved by _resolve_cli_launch is NOT guaranteed to be a git repo
    (scratch fallback, or a project mirror that is not a checkout), and codex exec exits 1
    immediately when it is not -- burning the provider as a fast_fail before it reads the
    prompt.
    """
    command = ai_settings_service.normalize_cli_command(kind, command)
    if kind == "codex":
        command = f'{command} --output-last-message "{last_message_file}"'
    return command


def _cli_scratch_env(scratch: Path) -> dict[str, str]:
    """Temp and cache locations confined to the scratch (never the OS temp directory)."""
    return {
        "TMP": str(scratch / "tmp"),
        "TEMP": str(scratch / "tmp"),
        "TMPDIR": str(scratch / "tmp"),
        "XDG_CACHE_HOME": str(scratch / "cache"),
        "PIP_CACHE_DIR": str(scratch / "cache" / "pip"),
        "NPM_CONFIG_CACHE": str(scratch / "cache" / "npm"),
    }


def _cli_popen_kwargs(decision: dict, env: dict[str, str]) -> dict:
    # Allowlisted inheritance: a CLI child gets the OS/home/locale/proxy
    # and vendor-login variables it needs plus `env`, never the server's secrets.
    kwargs = process_runner.popen_kwargs(Path(decision["agent_cwd"]), env,
                                         policy=process_runner.CHILD_ENV_POLICY_CLI)
    kwargs["cwd"] = decision["spawn_cwd"]
    kwargs["stdin"] = subprocess.PIPE
    return kwargs


class _CliProcess:
    """The one spawn / own / communicate / reap boundary of a CLI child.

    A run (_cli_execute) and a run-less Evaluation probe (probe_cli_completion) both go
    through it, so the Job Object / process-group ownership, the bounded pipe drain, the
    process-tree kill on timeout and the final reap exist exactly once.
    """

    def __init__(self, run_id: Optional[str]) -> None:
        self.run_id = run_id
        self.owner = process_runner.WindowsProcessOwner(run_id)
        self.proc = None

    def start(self, command: str, kwargs: dict) -> bool:
        """Spawn and attach. False when the process could not be started."""
        if os.name == "nt":
            kwargs["creationflags"] = self.owner.creationflags(kwargs.get("creationflags", 0))
        try:
            self.proc = subprocess.Popen(command, **kwargs)
        except Exception:
            return False
        self.owner.attach(self.proc)
        return True

    def terminate(self) -> None:
        if self.proc is not None:
            process_runner.kill_process_tree(self.proc)

    def communicate(self, data: bytes, timeout: float) -> tuple:
        """Feed stdin and collect output: (stdout, stderr, timed_out, error).

        A timeout kills the whole tree and still salvages what the child wrote; any other
        failure (e.g. a stdin pipe broken before the child read the prompt) is returned
        as error for the caller to classify.
        """
        proc = self.proc
        try:
            stdout, stderr = process_runner.communicate_with_cleanup(
                proc, self.owner, input=data, timeout=timeout
            )
            return stdout, stderr, False, None
        except subprocess.TimeoutExpired as exc:
            timed_out, error = True, None
            fallback = (getattr(exc, "output", None), getattr(exc, "stderr", None))
        except Exception as exc:
            timed_out, error = False, exc
            fallback = (None, None)
        process_runner.kill_process_tree(proc)
        try:
            stdout, stderr = process_runner.communicate_with_cleanup(proc, self.owner, timeout=5)
        except Exception:
            stdout, stderr = fallback
        return stdout, stderr, timed_out, error

    def close(self) -> None:
        """Kill anything still owned, reap the child and release the ownership handle."""
        proc = self.proc
        try:
            if proc is not None and (self.owner.active or proc.poll() is None):
                process_runner.kill_process_tree(proc)
            if proc is not None:
                try:
                    proc.wait(timeout=5)
                except Exception:
                    logger.warning("ai-invoke %s: process_reap_failed", self.run_id,
                                   exc_info=True)
        finally:
            self.owner.close()


def _cli_stdin(kind: str, prompt: str) -> str:
    if kind == "gemini":
        return json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"
    return prompt


def _agy_result(stdout_text: str) -> tuple[Optional[str], Optional[str]]:
    """Read the last terminal event from the agy NDJSON stream."""
    for line in reversed(stdout_text.splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("event") != "result":
            continue
        result = event.get("result")
        if not isinstance(result, dict):
            break
        status = result.get("status")
        if status == "SUCCESS":
            response = result.get("response")
            if isinstance(response, str):
                return response.strip() or None, None
            break
        error = result.get("error")
        if isinstance(error, str) and error.strip():
            return None, error.strip()
        return None, f"agy result status: {status or 'unknown'}"
    return None, "agy stream ended without a valid result"


def _agy_exit(stdout_text: str, stderr_text: str, exit_code: Optional[int]) -> tuple[Optional[int], str]:
    _, error = _agy_result(stdout_text)
    if error:
        stderr_text = "\n".join(part for part in (stderr_text, error) if part)
        if exit_code == 0:
            exit_code = 1
    return exit_code, stderr_text


def _execute_local(exec_id, cwd, prompt, env, *, command, run, decision, started, stopped):
    """Local execution boundary: acquire, Popen/Job Object, cancel handle and exit result.

    ``cwd`` is the already resolved process directory. Watchdog and output policy
    remain with _cli_execute; a probe does not pass through this boundary.
    """
    from flowgate.flow.graph.ports import graph_execution_hooks
    if exec_id != run.get("graph_exec_id"):
        raise ValueError("execution identity mismatch")
    if graph_execution_hooks.call("launch", run) is False:
        return None, None
    cli = _CliProcess(run.get("run_id"))
    try:
        kwargs = _cli_popen_kwargs(decision, env)
        kwargs["cwd"] = cwd
        _audit_cli_launch(decision)
        cli.launched_mono = time.monotonic()
        if not cli.start(command, kwargs):
            return cli, None
        run["proc"] = cli.proc
        # Cancellation may arrive between acquire and Popen.
        if run["cancel_event"].is_set():
            cli.terminate()
        started(cli.proc)
        return cli, cli.communicate(prompt.encode("utf-8"), None if run.get("chat_timeout_policy") and run.get("chat_timeout_sec") is None else max(1.0, _absolute_remaining_sec(run)))
    finally:
        try:
            stopped()
        finally:
            try:
                cli.close()
            finally:
                if run.get("proc") is cli.proc:
                    run["proc"] = None


def _cli_execute(provider: dict, prompt: str, run: dict) -> tuple[str, Optional[str]]:
    """stdin-injected CLI run (claude/copilot/codex; args are forbidden — cp932
    truncation). Returns (classification, failure_detail)."""
    if provider_remote.is_remote_cli(provider):
        # a remote CLI connection runs only as a Job on its target
        # Agent -- never through the local process boundary below.
        return provider_remote.execute(provider, prompt, run)
    cmd = (provider.get("cli_command") or "").strip()
    if not cmd:
        return "spawn_failed", "cli_command not set"
    # ${NAME} substitution before anything runs; an unknown variable stops the launch.
    # FLOWGATE_SCRATCH resolves to the same value the process env below exports.
    try:
        resolved_cmd, variable_mask = resolve_for_run(
            cmd, {"FLOWGATE_SCRATCH": run.get("token_scratch_dir") or ""})
    except UnresolvedVariableError as exc:
        return "spawn_failed", str(exc)
    # a registered variable may carry a secret: every recorded output of this run is masked
    # with the secret values captured at resolution plus those current when masking
    mask = output_mask(variable_mask)
    cmd = resolved_cmd
    kind = provider.get("kind") or ""
    scratch = Path(run["scratch_dir"])
    last_message_file = scratch / "last_message.txt"
    cmd = _prepare_cli_command(kind, cmd, last_message_file)
    # Only attachments prepared for this concrete local Codex attempt may cross
    # the process boundary. The prompt itself continues to travel over stdin.
    image_input = run.get("message_image_cli_args") or {}
    if kind == "codex" and image_input.get("provider_id") == provider.get("id"):
        image_args = image_input.get("args") or []
        if image_args:
            cmd += " " + " ".join(image_args)

    # cwd is selected once below by _resolve_cli_launch. No caller cwd, HOME,
    # installation directory, base checkout, or OS temp fallback is permitted.
    # Group 0235: the external agent runs on THIS host and
    # must post results to an address it can actually reach. The mention was built
    # with the operator-facing base; rewrite it (and export it) to an agent-reachable
    # base (configured setting -> same-host loopback -> operator base).
    operator_api_base = run.get("api_base_url") or ""
    prompt, agent_api_base = _canonicalize_cli_prompt(prompt, operator_api_base)
    # CLI providers authenticate themselves; a configured api_key is deliberately
    # NOT exported (leak prevention).
    env = {
        "FLOWGATE_TOKEN": run["raw_token"],
        # the CLI worker's file-submission contract
        # (FLOWGATE_SCRATCH/verdict.json -> POST /inbox doc_path) is validated against
        # the TOKEN's own scratch, not the run-internal one -- they must be the same
        # issue result as FLOWGATE_TOKEN above, or inbox's path jail rejects a file the
        # worker wrote exactly where it was told to. run-internal scratch (TMP/TEMP/
        # TMPDIR, provider output, retained diagnostics below) is untouched.
        "FLOWGATE_SCRATCH": run["token_scratch_dir"],
        **_cli_scratch_env(scratch),
        "FLOWGATE_API_BASE": agent_api_base or operator_api_base,
    }
    decision, reason = _resolve_cli_launch(provider, run, cmd)
    if decision is None:
        blocked = _blocked_cli_launch(run, provider, reason)
        _audit_cli_launch(blocked)
        return "spawn_failed", f"CLI launch blocked: {reason}"
    from flowgate.ai.roles import invocations as role_invocations
    role_invocations.cli_prepared(run, provider, decision.get("shell_kind"))
    eff_cmd = decision.pop("effective_command")
    watchdog_stop = watchdog_thread = None
    def started(proc):
        nonlocal watchdog_stop, watchdog_thread
        watchdog_stop, watchdog_thread = _start_progress_watchdog(run, proc)

    def stopped():
        _stop_progress_watchdog(watchdog_stop, watchdog_thread, run.get("run_id"))

    handle, result = _execute_local(
        run.get("graph_exec_id"), decision["spawn_cwd"], _cli_stdin(kind, prompt), env,
        command=eff_cmd, run=run, decision=decision, started=started, stopped=stopped,
    )
    if result is None:
        return "spawn_failed", "Graph execution lease refused" if handle is None else "unable to start CLI process"
    stdout, stderr, timed_out, error = result
    proc = handle.proc
    launched = handle.launched_mono
    if error is not None:
        elapsed = time.monotonic() - launched
        if (elapsed < _svc().FAST_FAIL_WINDOW_SEC and not oracle._work_landed(run)
                and run.get("watchdog_kill") is None):
            return "spawn_failed", mask(str(error))[:500]

    # a watchdog kill ends `communicate()` NORMALLY — the child is
    # already gone, so there is no TimeoutExpired to catch and the local flag above is
    # still False. Merge the verdict in before anything reads it: the exit code of a
    # killed worker is not a verdict (it stays None, as on any other timeout) and a
    # killed worker is not a fast_fail candidate. `watchdog_kill` — not `run["timed_out"]`
    # — is the source here, because it is re-armed per attempt by the watchdog itself.
    timed_out = timed_out or run.get("watchdog_kill") is not None
    elapsed = time.monotonic() - launched
    out_text = mask(process_runner.safe_decode(stdout))
    err_text = mask(process_runner.safe_decode(stderr))
    cancelled = run["cancel_event"].is_set()
    exit_code = proc.returncode
    if kind == "gemini" and not timed_out and not cancelled:
        exit_code, err_text = _agy_exit(out_text, err_text, exit_code)
        # _agy_exit appends the error decoded from the JSON: mask the decoded text again
        err_text = mask(err_text)
    run["stdout_tail"] = out_text[-OUTPUT_TAIL_BYTES:]
    run["stderr_tail"] = err_text[-OUTPUT_TAIL_BYTES:]
    run["exit_code"] = exit_code if not timed_out else None
    if timed_out:
        run["timed_out"] = True

    role_invocations.cli_outcome(run, stdout_full=out_text,
        exit_code=exit_code if not timed_out and not cancelled else None, timed_out=timed_out,
        process_exited_itself=not timed_out and not cancelled and not run.get("user_paused"))
    # Fast-fail: startup failure ⇒ fallback candidate. A user cancel or timeout is
    # never a provider startup failure.
    if (
        not cancelled
        and not timed_out
        and exit_code not in (None, 0)
        and elapsed < _svc().FAST_FAIL_WINDOW_SEC
        and not oracle._work_landed(run)
    ):
        detail = (err_text or out_text).strip()[-500:] or f"exit {exit_code} within {int(elapsed)}s"
        return "fast_fail", detail

    _recover_cli_last_message(run, kind, out_text, last_message_file, mask)
    return "started_ok", None


def probe_cli_completion(*, project_id: str, kind: str, command: Optional[str], prompt: str,
                         timeout: float, handle, scratch: Optional[Path] = None,
                         run_id: Optional[str] = None,
                         execution_nonce: Optional[str] = None) -> ProbeOutcome:
    """One run-less prompt/response round trip (AI connection test / AI Evaluation), on the
    product CLI boundary.

    Same command normalisation (_prepare_cli_command), manifest-bound run scratch
    (_create_scratch), launch policy (_resolve_cli_launch), scratch-confined env and
    _CliProcess ownership/timeout/reap as _cli_execute. Only the run-bound parts are left
    out: no Source Bundle prompt, no FlowGate token or API base (blanked, never inherited),
    no group watchdog. A handle abort kills the whole process tree.

    Without `scratch` the probe owns a fresh scratch and deletes it afterwards. With
    `scratch`/`run_id` (an AI Evaluation's judge and target share one
    evaluation Scratch) the caller owns that manifest-bound scratch: the CLI runs inside it
    and it is left in place for the caller to settle.
    """
    command = (command or "").strip()
    if not command or not project_id:
        return ProbeOutcome(PROBE_LAUNCH_FAILED)
    owned = scratch is None
    from uuid import uuid4
    from flowgate.ai.invoke.repository import ai_run_identity
    if owned:
        try:
            run_id = _next_run_id()
            execution_nonce = str(uuid4())
            ai_run_identity.claim({"run_id": run_id, "execution_nonce": execution_nonce,
                                   "project_id": project_id, "group_id": "", "started_at": now_iso()})
            scratch = _create_scratch(project_id, run_id, execution_nonce)
        except Exception:
            return ProbeOutcome(PROBE_LAUNCH_FAILED)
    elif not run_id or not ai_run_identity.scratch_owner(project_id, run_id, execution_nonce):
        return ProbeOutcome(PROBE_LAUNCH_FAILED)
    from flowgate.ai.invoke.engine.runtime import _validate_scratch_manifest
    if _validate_scratch_manifest(project_id, run_id, scratch, execution_nonce)[0] is None:
        return ProbeOutcome(PROBE_LAUNCH_FAILED)
    try:
        provider = {"kind": kind}
        run = {"run_id": run_id, "project_id": project_id, "scratch_dir": str(scratch),
               "execution_nonce": execution_nonce}
        last_message_file = (scratch / "last_message.txt" if owned else
                             scratch / "tmp" / f"last_message_{time.monotonic_ns()}.txt")
        try:
            command, variable_mask = resolve_for_run(command, {"FLOWGATE_SCRATCH": str(scratch)})
        except UnresolvedVariableError as exc:
            return ProbeOutcome(PROBE_LAUNCH_FAILED, str(exc))
        mask = output_mask(variable_mask)
        decision, reason = _resolve_cli_launch(
            provider, run, _prepare_cli_command(kind, command, last_message_file))
        if decision is None:
            _audit_cli_launch(_blocked_cli_launch(run, provider, reason))
            return ProbeOutcome(PROBE_LAUNCH_FAILED)
        eff_cmd = decision.pop("effective_command")
        env = {
            **_cli_scratch_env(scratch),
            "FLOWGATE_TOKEN": "", "FLOWGATE_API_BASE": "", "FLOWGATE_BUNDLE_API": "",
            "FLOWGATE_SCRATCH": str(scratch),
        }
        cli = _CliProcess(run_id)
        try:
            kwargs = _cli_popen_kwargs(decision, env)
            _audit_cli_launch(decision)
            if not cli.start(eff_cmd, kwargs):
                return ProbeOutcome(PROBE_LAUNCH_FAILED)
            if not handle.bind(cli.terminate):
                return ProbeOutcome(PROBE_CANCELLED)
            stdout, _stderr, timed_out, error = cli.communicate(_cli_stdin(kind, prompt).encode("utf-8"), timeout)
            returncode = cli.proc.returncode
        finally:
            cli.close()
        if handle.cancelled:
            return ProbeOutcome(PROBE_CANCELLED)
        if timed_out:
            return ProbeOutcome(PROBE_TIMEOUT)
        if error is not None or returncode != 0:
            return ProbeOutcome(PROBE_EXECUTION_FAILED)
        # The whole answer, not the run's front-truncated last_message: a caller parses it
        # (an AI Evaluation judge replies with one JSON object), and cutting the front of a
        # reply past LAST_MESSAGE_MAX_BYTES drops its opening brace.
        out_text = process_runner.safe_decode(stdout)
        if kind == "gemini" and _agy_result(out_text)[1]:
            return ProbeOutcome(PROBE_EXECUTION_FAILED)
        return ProbeOutcome(PROBE_OK, mask(_cli_last_message(kind, out_text, last_message_file) or ""))
    finally:
        if owned:
            _mark_scratch_completed(project_id, run_id, scratch, now_iso(), execution_nonce)
            deleted, why = _delete_owned_scratch(project_id, run_id, scratch, execution_nonce)
            if not deleted:
                logger.warning("ai-invoke %s: probe scratch retained (%s)", run_id, why)


def _copilot_last_message(stdout_text: str) -> Optional[str]:
    """Last assistant text from copilot's `--output-format=json` event stream.

    The stream is NDJSON — one event object per line, no blank lines anywhere — so the
    blank-line block splitter below returns the WHOLE dump as a single "message" and the
    operator sees MCP server status logs where the answer should be (the discussion, 0295
    ). The answer lives in the last `assistant.message` event's `data.content`;
    `assistant.message_delta` carries the same text in fragments and `result` carries no
    text at all, so neither is a usable substitute.

    Returns None when nothing parses, leaving the caller on its block-splitting fallback —
    a copilot run that failed before emitting any event still has stderr/plain output worth
    showing.
    """
    message: Optional[str] = None
    for line in stdout_text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except Exception:
            continue
        if not isinstance(event, dict) or event.get("type") != "assistant.message":
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        content = data.get("content")
        if isinstance(content, str) and content.strip():
            message = content.strip()
    return message


def _recover_cli_last_message(run: dict, kind: str, stdout_text: str, last_message_file: Path,
                              mask=no_mask) -> None:
    """A run keeps the tail of its last message (front truncated to LAST_MESSAGE_MAX_BYTES).

    ``mask`` is applied to the recovered message too: codex's last_message.txt is read
    here, apart from the already-masked stdout."""
    message = _cli_last_message(kind, stdout_text, last_message_file)
    if message:
        message = mask(message)
    run["last_message"] = oracle._truncate_front(message)
    run["last_message_received"] = bool(message)


def _cli_last_message(kind: str, stdout_text: str, last_message_file: Path) -> Optional[str]:
    """Per-kind last-message recovery (hive providers.py rule table, rules only):
    claude = full stdout trimmed / codex = --output-last-message file /
    copilot = last `assistant.message` event / custom = last non-blank block of the tail.
    Untruncated; storing it is the caller's concern."""
    message: Optional[str] = None
    if kind == "claude":
        message = stdout_text.strip() or None
    elif kind == "codex":
        try:
            if last_message_file.is_file():
                message = last_message_file.read_text(encoding="utf-8", errors="replace").strip() or None
        except Exception:
            message = None
    elif kind == "copilot":
        message = _copilot_last_message(stdout_text)
    elif kind == "gemini":
        message, _ = _agy_result(stdout_text)
    if message is None and kind not in ("claude", "codex", "gemini"):
        tail = stdout_text[-OUTPUT_TAIL_BYTES:]
        blocks = [b.strip() for b in re.split(r"\n\s*\n", tail) if b.strip()]
        message = blocks[-1] if blocks else None
    return message
