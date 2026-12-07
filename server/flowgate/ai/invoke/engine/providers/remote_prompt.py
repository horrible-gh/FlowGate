"""Run-less remote CLI prompt (AI evaluation, 실행 확인) on the title-only Agent Job path."""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from flowgate.ai.invoke.engine import runtime as rt


def complete_prompt(provider: dict, prompt: str, *, owner_user_id: Optional[str], timeout: float,
                    handle: Optional[rt.ProbeHandle] = None) -> rt.ProbeOutcome:
    """One prompt on a remote CLI connection's Agent. Returns a ProbeOutcome whose text is the
    whole last message (never the front-truncated run copy)."""
    from flowgate.ai.invoke.engine.providers import remote as provider_remote
    handle = handle or rt.ProbeHandle()
    run_id = "probe_" + uuid.uuid4().hex
    cancel_event = threading.Event()
    run = dict(run_id=run_id, project_id=None, group_id=None, doc_ref=None,
               mode="single", status="running", provider=provider, issued_to=owner_user_id,
               title_only=True, cancel_event=cancel_event, started_mono=time.monotonic(),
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
            return rt.ProbeOutcome(rt.PROBE_TIMEOUT)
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
