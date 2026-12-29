"""Run-less remote CLI prompt (AI evaluation, execution check) on the title-only Agent Job path."""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from flowgate.ai.invoke.engine import runtime as rt


def complete_prompt(provider: dict, prompt: str, *, owner_user_id: Optional[str], timeout: float,
                    handle: Optional[rt.ProbeHandle] = None, title_output: bool = False) -> rt.ProbeOutcome:
    """One prompt on a remote CLI connection's Agent. Returns a ProbeOutcome whose text is the
    whole last message (never the front-truncated run copy), or with ``title_output`` what
    ``_cli_title_output`` reads."""
    from flowgate.ai.invoke.engine.providers import remote as provider_remote
    handle = handle or rt.ProbeHandle()
    run_id = "probe_" + uuid.uuid4().hex
    cancel_event = threading.Event()
    run = dict(run_id=run_id, project_id=None, group_id=None, doc_ref=None,
               mode="single", status="running", provider=provider, issued_to=owner_user_id,
               title_only=True, title_output=title_output, cancel_event=cancel_event,
               started_mono=time.monotonic(),
               started_at=datetime.now(timezone.utc).isoformat(),
               timeout_sec=timeout, chat_timeout_policy=True, chat_timeout_sec=timeout)
    handle.bind(cancel_event.set)
    with rt._runs_lock:
        rt._runs[run_id] = run
    try:
        status, _ = provider_remote.execute(provider, prompt, run)
        if handle.cancelled or cancel_event.is_set():
            return rt.ProbeOutcome(rt.PROBE_CANCELLED)
        if run.get("timed_out"):
            return rt.ProbeOutcome(rt.PROBE_TIMEOUT, agent_job=agent_job_times(run.get("remote_job")))
        failure = run.get("remote_final_failure") or {}
        if status == "fast_fail" or failure.get("code") == provider_remote.FAST_FAIL:
            # the CLI started on the Agent and exited abnormally
            return rt.ProbeOutcome(rt.PROBE_EXECUTION_FAILED, detail=provider_remote.FAST_FAIL)
        if status == "started_ok" and run.get("exit_code") == 0:
            if run.get("stdout_truncated"):
                # the Job kept only part of stdout: the whole answer is lost
                return rt.ProbeOutcome(rt.PROBE_EXECUTION_FAILED, detail="stdout_truncated")
            return rt.ProbeOutcome(rt.PROBE_OK, run.get("last_message_full") or "")
        if failure:
            return rt.ProbeOutcome(rt.PROBE_LAUNCH_FAILED, detail=failure.get("code") or "")
        return rt.ProbeOutcome(rt.PROBE_EXECUTION_FAILED)
    finally:
        # The supervisor retains ownership after a watch error until terminal/fenced.
        if not run.get("remote_job_active"):
            with rt._runs_lock:
                rt._runs.pop(run_id, None)


def agent_job_times(job: Optional[dict]) -> Optional[dict]:
    """claimed_at / started_at of the Agent Job a remote probe created; None when unknown."""
    if not job or not job.get("job_id") or not job.get("attempt_id"):
        return None
    from flowgate.ai.agents import jobs as agent_jobs
    try:
        row = agent_jobs.AgentJobService().get_ai_job(job["job_id"], job["attempt_id"])
    except Exception:
        return None
    return {"claimed_at": row.get("claimed_at"), "started_at": row.get("started_at")}
