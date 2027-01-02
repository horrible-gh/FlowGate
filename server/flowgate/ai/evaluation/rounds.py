"""Model calls of an evaluation and the rounds of a text-answer target.

``service`` re-exports every name defined here.
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

from flowgate.ai.evaluation.artifacts import _write_answer_files
from flowgate.ai.evaluation.commands import _answer_directives, _run_target_command
from flowgate.ai.evaluation.limits import MODEL_MAX_TOKENS, TARGET_MAX_ROUNDS, TARGET_RUNS_PER_ROUND, _StageFailed
from flowgate.ai.evaluation.prompts import _round_prompt
from flowgate.ai.evaluation.repository import ai_evaluations as repo
from flowgate.ai.providers import connection_test as connection
from flowgate.ai.invoke.engine import runtime as probe

logger = logging.getLogger("flowgate.ai.evaluation.service")


def _call(subject, prompt: str, handle, timeout: float, scratch: Path, run_id: str, execution_nonce: str) -> str:
    if handle.cancelled:
        raise probe.ProbeCancelled()
    if not connection.still_effective(subject):
        raise _StageFailed("provider_became_unavailable")
    outcome = connection.execute_prompt(subject, prompt, handle, timeout, max_tokens=MODEL_MAX_TOKENS,
                                        scratch=scratch, run_id=run_id, execution_nonce=execution_nonce)
    if outcome.kind == probe.PROBE_CANCELLED:
        raise probe.ProbeCancelled()
    if outcome.kind != probe.PROBE_OK:
        raise _StageFailed(_failure_reason(outcome), agent_job=getattr(outcome, "agent_job", None))
    if not outcome.text.strip():
        # The cause the API wire read off the response (output limit reached, reasoning only).
        # The diagnostic is its finish reason and token counts only: the screen words the cause.
        raise _StageFailed(outcome.empty_reason or "empty_response", outcome.diagnostic or None)
    if outcome.truncated:
        # Text came back but generation stopped at the output limit: half an answer is not
        # reviewed as if it were the whole work.
        raise _StageFailed("output_truncated", outcome.diagnostic or None)
    return outcome.text


_REASON_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")


def _failure_reason(outcome) -> str:
    """An Agent-side failure keeps its own code (remote_agent_offline, ...; a remote API leg
    reports "code: reason")."""
    code = (outcome.detail or "").partition(":")[0].strip()
    if _REASON_CODE.fullmatch(code):
        return code
    return connection.FAILURE_REASON.get(outcome.kind, "internal_error")


def _target_timing(subject, limit_sec: int, started: float, agent_job: dict | None) -> dict:
    """Timing of a target stage that ran out of time; the Agent Job times only for a remote target."""
    job = (agent_job or {}) if getattr(subject, "exec_location", None) == "remote" else {}

    def stamp(key: str) -> str | None:
        value = job.get(key)
        return None if value is None else str(value)

    return {"limit_sec": limit_sec, "elapsed_sec": int(max(0.0, time.monotonic() - started)),
            "agent_received_at": stamp("claimed_at"), "agent_started_at": stamp("started_at")}


def _text_rounds(evaluation_id: str, target, task: dict, handle, scratch: Path, workspace: Path, root: str,
                 limit_sec: int, started: float, run_id: str, execution_nonce: str,
                 locale: str | None = None) -> tuple[str, dict]:
    """A text-answer target works in rounds on one clock (the target's calls and the server's
    command runs both count): write the reply's files, run its RUN lines, give the results to the
    next round. Returns (the last reply, target_rounds). target_rounds is saved after every round
    and when the rounds end, a failure or a cancel included; a round a cancel interrupts keeps the
    time it had taken by then."""
    rounds: list[dict] = []
    record = {"count": 0, "ended_by": None, "rounds": rounds}
    replies: list[str] = []
    report, previous, skipped, current = "", None, 0, None
    deadline = started + limit_sec

    def remaining() -> float:
        return deadline - time.monotonic()

    def save() -> None:
        record["count"] = len(rounds)
        try:
            repo.save_target_rounds(evaluation_id, record)
        except Exception:
            logger.warning("AI evaluation %s: saving the target rounds failed", evaluation_id, exc_info=True)

    def out_of_time() -> None:
        record["ended_by"] = "time"
        if not rounds:
            # No reply at all: the stage fails with timeout, as a single call would.
            failure = _StageFailed("timeout")
            failure.target_timing = _target_timing(target, limit_sec, started, None)
            raise failure

    try:
        while True:
            if remaining() <= 0:
                out_of_time()
                break
            round_no = len(rounds) + 1
            prompt = _round_prompt(task, root, workspace, round_no=round_no, limit_sec=limit_sec,
                                   remaining_sec=remaining(), previous=previous, skipped=skipped)
            # Measured again after the prompt is built: the call gets exactly what is left.
            left = remaining()
            if left <= 0:
                out_of_time()
                break
            try:
                answer = _call(target, prompt, handle, left, scratch, run_id, execution_nonce)
            except _StageFailed as exc:
                if not rounds:
                    # No reply at all: the stage fails as a single call would.
                    if exc.reason_code == "timeout":
                        exc.target_timing = _target_timing(target, limit_sec, started, exc.agent_job)
                        record["ended_by"] = "time"
                    raise
                # A later round that fails is dropped; the files so far are graded.
                logger.info("AI evaluation %s: round %d dropped (%s)", evaluation_id, round_no, exc.reason_code)
                record["ended_by"] = "time" if exc.reason_code == "timeout" else "done"
                break
            if handle.cancelled:
                # Cancelled while the reply came back: nothing of it is written or run.
                raise probe.ProbeCancelled()
            report = answer
            replies.append(f"## Round {round_no}\n\n{answer.rstrip()}\n")
            _write_answer_files(workspace, root, answer, "\n".join(replies))
            runs, done = _answer_directives(answer)
            current = {"round": round_no, "elapsed_sec": 0, "commands": []}
            rounds.append(current)
            if not done:
                for command in runs[:TARGET_RUNS_PER_ROUND]:
                    if handle.cancelled:
                        raise probe.ProbeCancelled()
                    if remaining() <= 0:
                        break
                    current["commands"].append(_run_target_command(
                        evaluation_id, scratch, workspace, command, deadline, handle, locale))
            entry, current = current, None
            entry["elapsed_sec"] = int(max(0.0, time.monotonic() - started))
            if done or not runs:
                record["ended_by"] = "done"
                break
            if remaining() <= 0:
                record["ended_by"] = "time"
                break
            if round_no >= TARGET_MAX_ROUNDS:
                record["ended_by"] = "rounds"
                break
            save()
            previous, skipped = entry["commands"], max(0, len(runs) - TARGET_RUNS_PER_ROUND)
    finally:
        if current is not None:
            # A round left by a cancel (or an error) while its commands ran: its time so far.
            current["elapsed_sec"] = int(max(0.0, time.monotonic() - started))
        save()
    return report, record
