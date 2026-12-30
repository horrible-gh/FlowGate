"""One attempt's launch: handoff gate, chat start tree, post-process recovery, provider prompt
and the provider chain walk (moved out of `worker.py`).
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Optional

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.prompt import blocks as prompt_blocks, terminal_prompt
from flowgate.ai.invoke import chat_run_hooks
from flowgate.flow.card.identity import node_title_hooks
from flowgate.ai.prompt.blocks.blocks import submit as _submit_block
from flowgate.ai.source.tools import api_server as api_server_tools
from flowgate.ai.invoke.engine import admission, oracle as oracle_module, review
from flowgate.delivery.report.self_check import progress as selfcheck_progress
from flowgate.shared import ai_run_ports
from flowgate.ai.invoke.engine.providers import remote as provider_remote, terminal
from flowgate.ai.invoke.engine.provenance import effective_action_scope
from flowgate.ai.invoke.engine.runtime import (
    POST_PROCESS_RECOVERY_SEC, ABORT as _GATE_ABORT, OPEN as _GATE_OPEN, PENDING as _GATE_PENDING,
    SEALED as _GATE_SEALED, _svc, logger,
)
from flowgate.ai.roles import invocations as role_invocations
from flowgate.ai.invoke.engine.worker_attempt import _reset_attempt_state


def _await_handoff_gate(run: dict) -> bool:
    """Block until this run's handoff gate is OPEN.

    Returns False for every terminal outcome that is NOT "OPEN" -- ABORT (whether this
    call or admission's own commit-failure path is the one that actually won the CAS),
    or a timeout this call itself turns into an ABORT it wins. In every False case the
    caller (``_worker``) must return immediately without running any real work: nothing
    below this gate may touch ``run``'s token/prompt (the earlier implementation "workers must not use the token/prompt
    before OPEN").

    A run with no gate at all (defensive: only reachable if some future caller starts a
    worker thread outside admission.start_run) is treated as already open, so this can
    never itself become the reason an otherwise-normal run fails to execute.
    """
    gate = run.get("handoff_gate")
    if gate is None:
        return True

    state = gate.wait_pending()
    if state == _GATE_PENDING:
        # (a)/(b): admission never called seal/open_direct in time --
        # possibly because it died before reaching that line. Claim ABORT ourselves; if
        # we win, we are the one that runs cleanup.
        if gate.abort():
            admission._abort_handoff(run, "pending_timeout")
        return False
    if state == _GATE_OPEN:
        return True
    if state == _GATE_ABORT:
        # Admission's own seal()/open_direct() attempt already lost that race and
        # already ran abort_handoff itself -- nothing left for this call to do.
        return False

    # SEALED: admission is mid-commit (a chat edit_once claim). Wait for it to finish.
    state = gate.wait_sealed()
    if state == _GATE_OPEN:
        return True
    if state == _GATE_SEALED:
        # (c), the seal watchdog: 120s elapsed with no open_after_seal.
        if gate.abort():
            admission._abort_handoff(run, "sealed_timeout")
        return False
    return False  # ABORT: admission's own commit-failure path already cleaned up.

def _prepare_chat_start_tree(run: dict) -> None:
    """the chat run's start-tree snapshot, on this worker thread.

    It used to run inside admission, so /ai-invoke/start answered only after the whole
    worktree had been hashed (twice). On a cold file cache that outlasted the browser's
    30s wait: the screen said "could not call the AI" while the server went on to run the
    AI, and pressing again could run it a second time. Here the request has already
    answered and the run is visible to /active and GET /ai-invoke/{run_id}.

    The meaning is unchanged: no provider has started, and the run's token is only handed
    to its provider by ``_execute_provider_chain`` below, so nothing has touched the files
    on the run's behalf yet. A cancel that arrives first skips the snapshot (the provider
    walk also stops on it); a snapshot that fails only drops the run change summary, as
    before. With the conversation port registered it owns the snapshot -- like finalize,
    the in-module 0670 path runs only when nothing is registered.
    """
    if run.get("action_scope") != "chat" or run["cancel_event"].is_set():
        return
    run["chat_start_prepare_started_at"] = datetime.now(timezone.utc).isoformat()
    started = time.monotonic()
    try:
        if chat_run_hooks.registered(chat_run_hooks.ON_CHAT_RUN_PREPARE):
            chat_run_hooks.chat_run_prepare(run)
        else:
            run["source_start_tree"] = admission._chat_start_tree(
                run.get("action_scope"), run.get("source_root"), run.get("project_id"), run.get("group_id"))
    except Exception:
        logger.warning("ai-invoke %s: chat start-tree snapshot failed (run continues)",
                       run.get("run_id"), exc_info=True)
    finally:
        run["chat_start_prepare_ms"] = int((time.monotonic() - started) * 1000)
        logger.info("ai-invoke %s: chat start-tree snapshot took %dms",
                    run.get("run_id"), run["chat_start_prepare_ms"])


_post_process_recovery_lock = threading.Lock()


def _start_post_process_recovery(run: dict) -> tuple[threading.Event, threading.Timer]:
    """Bound every post-provider tail, including cancel and absent exit_code."""
    lifecycle_terminalized = threading.Event()
    run["post_process_phase"] = "classify"
    run["post_process_started_at"] = datetime.now(timezone.utc).isoformat()

    def recover() -> None:
        if lifecycle_terminalized.is_set():
            return
        with _post_process_recovery_lock:
            if lifecycle_terminalized.is_set() or not terminal.provider_stopped(run):
                return
            if not terminal.claim_abandon(run):
                return
            run["post_process_recovered"] = True
            run["post_process_phase"] = "reconciled_timeout"
            cancelled = run.get("cancel_event") is not None and run["cancel_event"].is_set()
            code = "cancelled" if cancelled else "post_process_timeout"
            run.update(outcome="none", end_reason=code, stop_code=code,
                       stop_reason=("Cancelled; post-process cleanup exceeded its deadline."
                                    if cancelled else
                                    "Provider exited, but post-process terminalization exceeded its deadline."),
                       resumable=False)
            logger.error("ai-invoke %s: recovered post-process lifecycle timeout", run.get("run_id"))
        # No recovery lock across external I/O. A stuck diagnostic must not block
        # a different run's cleanup or a retry's provider-return boundary.
        try:
            terminal.abandon_handoff(run, stop_code=code)
        except Exception:
            logger.exception("ai-invoke %s: recovery handoff cleanup failed", run.get("run_id"))
        finally:
            # The abandoned run will never checkpoint its loop again; close the row before
            # the lease is released so it does not stay "active" with nothing to reach it.
            review.force_stop_loop_after_abandon(run, stop_code=code)
            try:
                # A chat call ended here has no finalize to end its edit right: before the lease goes, as there.
                token_service.end_chat_run(run)
            except Exception:
                logger.exception("ai-invoke %s: the run's edit right could not be ended", run.get("run_id"))
            terminal.cleanup(run, reason=code)

    timer = threading.Timer(POST_PROCESS_RECOVERY_SEC, recover)
    timer.name = f"ai-invoke-post-process-{run.get('run_id')}"
    timer.daemon = True
    timer.start()
    return lifecycle_terminalized, timer


def _stop_post_process_recovery(completed: Optional[threading.Event],
                                timer: Optional[threading.Timer]) -> None:
    if completed is not None:
        completed.set()
    if timer is not None:
        timer.cancel()


def _apply_post_process_result(run: dict, action, fields: tuple, *args) -> bool:
    """Discard a late classify/judge result after recovery claimed terminalization."""
    result = dict(run)
    action(result, *args)
    with _post_process_recovery_lock:
        if run.get("post_process_recovered"):
            return False
        for field in fields:
            if field in result:
                run[field] = result[field]
        return True


_CLI_REVIEW_FILE_FIRST: dict[str, str] = {
    "ko": (
        "## CLI review 제출 필수 계약\n---\n"
        "이 review는 CLI provider가 수행합니다. verdict, findings, comment를 담은 JSON을 "
        "FLOWGATE_SCRATCH (`{SCRATCH}`) 안의 파일에 실제 비ASCII 문자를 보존하는 UTF-8로 "
        "작성하십시오. 그 파일의 절대 경로만 POST /inbox envelope의 doc_path로 보내야 합니다. "
        "envelope에 content 또는 inline verdict/findings/comment를 넣지 마십시오. 긴 한국어·"
        "일본어·emoji 본문을 command argument, shell literal, curl -d 또는 동등한 inline "
        "command-line JSON에 절대 넣지 마십시오. dry-run과 real submit 모두 같은 doc_path를 "
        "사용하십시오."
    ),
    "ja": (
        "## CLI review submission mandatory contract\n---\n"
        "This review is performed by a CLI provider. Write a JSON file containing verdict, "
        "findings, and comment under FLOWGATE_SCRATCH (`{SCRATCH}`), encoded as UTF-8 with "
        "the actual non-ASCII characters preserved. The POST /inbox envelope MUST contain "
        "only that file's absolute path as doc_path; it MUST NOT contain content or inline "
        "verdict/findings/comment. NEVER place long Japanese, Korean, or emoji text in a "
        "command argument, shell literal, curl -d, or equivalent inline command-line JSON. "
        "Use the same doc_path for dry-run and real submit."
    ),
    "en": (
        "## CLI review submission mandatory contract\n---\n"
        "This review is performed by a CLI provider. Write a JSON file containing verdict, "
        "findings, and comment under FLOWGATE_SCRATCH (`{SCRATCH}`), encoded as UTF-8 with "
        "the actual non-ASCII characters preserved. The POST /inbox envelope MUST contain "
        "only that file's absolute path as doc_path; it MUST NOT contain content or inline "
        "verdict/findings/comment. NEVER place long Korean, Japanese, or emoji text in a "
        "command argument, shell literal, curl -d, or equivalent inline command-line JSON. "
        "Use the same doc_path for dry-run and real submit."
    ),
}


# The remote CLI contracts live in the prompt block registry.
_REMOTE_CLI_TRANSPORT = _submit_block.REMOTE_CLI_TRANSPORT
_REMOTE_CLI_CHAT_TRANSPORT = _submit_block.REMOTE_CLI_CHAT_TRANSPORT


def _provider_prompt(run: dict, provider: dict, prompt: str) -> str:
    """The prompt as this provider gets it. The lines of a chat's edge level come after everything else, so nothing
    settles the text again; an API provider gets them behind its first conversation (``prepare_loop``)."""
    settled = _settled_prompt(run, provider, prompt)
    if provider.get("exec_type") == "api" or run.get("action_scope") != "chat":
        return settled
    _, task = terminal_prompt.split(prompt)
    return ai_run_ports.chat_edge_prompt(settled, run, (task or {}).get("locale") or run.get("locale"))


def _commit_style(run: dict) -> str:
    return ai_run_ports.project_commit_style(run.get("project_id"))


def _settled_prompt(run: dict, provider: dict, prompt: str) -> str:
    """Add transport rules that apply only at a concrete provider boundary."""
    # A claiming Graph AI start receives a card title request worded for this provider;
    # any other token's prompt is returned unchanged.
    from flowgate.workspace.conversation.media import image_delivery as message_image_delivery
    from flowgate.ai.prompt.blocks.mention import provider_prompt as template_provider_prompt
    if provider_remote.is_remote_cli(provider):
        workspace = {"ko": "현재 작업 디렉터리", "en": "Current working directory", "ja": "現在の作業ディレクトリ"}
        _, task = terminal_prompt.split(prompt)
        workspace = workspace.get((task or {}).get("locale"), workspace["ko"])
    else:
        workspace = None if provider.get("exec_type") == "api" else run.get("token_scratch_dir")
    prepared = template_provider_prompt(prompt, workspace)
    if prepared is not None:
        # New builders collect localized title/image material before composition.
        if provider.get("exec_type") == "api":
            return prepared
        return message_image_delivery.with_reread_notice(terminal_prompt.finalize(prepared), provider, run)
    prompt = message_image_delivery.provider_prompt(prompt, provider, run)
    prompt = node_title_hooks.provider_prompt(prompt, run.get("raw_token"), provider.get("exec_type"))
    locale = str(run.get("continuation_locale") or run.get("locale") or "ko").lower()
    if locale not in _REMOTE_CLI_TRANSPORT:
        locale = "ko"
    if provider_remote.is_remote_cli(provider):
        if terminal_prompt.task_kind(prompt) == "q_answer":
            transport = terminal_prompt.q_transport(locale)
        else:
            transport = (_REMOTE_CLI_CHAT_TRANSPORT[locale] if run.get("action_scope") == "chat"
                         else prompt_blocks.brief("submit.remote_cli", locale, style=_commit_style(run)))
        prompt = prompt.rstrip() + "\n\n" + transport
    elif provider.get("exec_type") != "api" and effective_action_scope(run) == "review":
        prompt = prompt.rstrip() + "\n\n" + _CLI_REVIEW_FILE_FIRST[locale]
    elif provider.get("exec_type") != "api" and _commit_style(run) and api_server_tools.writes_tr(run):
        prompt = prompt.rstrip() + "\n\n" + _submit_block.tr_commit_style(_commit_style(run), locale)
    # API finalization waits for context and tool hints in the last user message.
    if provider.get("exec_type") != "api":
        prompt = terminal_prompt.finalize(prompt, locale=locale,
                                          fallback_kind=effective_action_scope(run))
    return prompt



def _execute_provider_chain(run: dict, chain: list[dict], prompt: str) -> bool:
    """One attempt: walk the provider chain until one actually STARTS.

    Unchanged in substance — startup/transport failures (spawn_failed / fast_fail / api_error)
    fall through to the next provider, and the first provider that runs at all ends the walk.
    Whether its work was any good is the judge's question, never this loop's.
    """
    started_ok = False
    last_reason = None
    policy = run.get("responder_startup_policy")
    run.pop("remote_final_failure", None)
    for index, provider in enumerate(chain):
        # T-A3: one run keeps its item claim and group lease across startup
        # candidates. An answer, hand-off, lost claim, pause/cancel or deadline ends
        # the walk; it never schedules a second Graph stage or responder run.
        if policy and (run.get("timed_out") or run.get("pause_requested") or not policy["may_fallback"]()):
            break
        # Count the initial launch as attempt 1 as well as later fallback launches.
        run["attempt_no"] = len(run["fallback_history"]) + 1
        if run["cancel_event"].is_set():
            break
        if index > 0:
            prev = chain[index - 1]
            run["provider"] = oracle_module._provider_brief(provider)
            run["provider_id"] = provider.get("id")
            run["attempt_no"] = len(run["fallback_history"]) + 1
            _svc()._broadcast(run, "ai_invoke_provider_switched", {
                "run_id": run["run_id"],
                "group_id": run["group_id"],
                "from_provider_id": prev.get("id"),
                "from_provider_name": prev.get("name"),
                "to_provider_id": provider.get("id"),
                "to_provider_name": provider.get("name"),
                "reason": last_reason,
                "attempt_no": run["attempt_no"],
                # name the KIND of switch, now that there is more than one kind.
                "retry_kind": "spawn_failure",
                "hop_item_seq": run.get("hop_item_seq"),
            })

        if policy and index > 0:
            _reset_attempt_state(run)
        provider_prompt = _provider_prompt(run, provider, prompt)
        # Close the previous provider attempt before any retry can create a child.
        if run.get("self_check_scope"):
            selfcheck_progress.end_owned(run, reason="provider_replaced")
        selfcheck_progress.open_attempt(run, durable=True)
        attempt_owner = run.get("self_check_scope")
        classification = "provider_exception"
        if policy and policy.get("role_sources"):
            run["invocation_origin"] = {**(run.get("invocation_origin") or {}),
                                        "role_source": policy["role_sources"][index],
                                        "requested_ai_id": provider.get("id")}
        role_invocations.begin(run, provider)
        try:
            if provider.get("exec_type") == "api":
                from flowgate.flow.graph.ports import graph_execution_hooks
                if graph_execution_hooks.call("launch", run) is False:
                    role_invocations.finish(run, "spawn_failed", "launch_refused")
                    return False
                classification, detail = _svc()._api_execute(provider, provider_prompt, run)
            else:
                classification, detail = _svc()._cli_execute(provider, provider_prompt, run)
        except BaseException:
            role_invocations.finish(run, "launch_outcome_missing")
            raise
        finally:
            failed = (classification != "started_ok" or run.get("timed_out")
                      or run["cancel_event"].is_set() or run.get("exit_code") not in (None, 0))
            selfcheck_progress.end_owned(
                run, owner=attempt_owner, cancel=bool(failed),
                reason=(("parent_" + (run.get("watchdog_kill") or {}).get("kind", "timeout"))
                        if run.get("timed_out") else
                        "parent_cancelled" if run["cancel_event"].is_set() else
                        "provider_failed" if failed else "provider_return"))

        if classification == "started_ok" and policy:
            # Output zero is a startup failure only while this run still owns an
            # unanswered item. Real text without an answer is a content failure and
            # retains the existing no_answer_registered policy.
            if (not run.get("cancel_event").is_set() and not run.get("timed_out")
                    and not run.get("pause_requested") and policy["may_fallback"]()
                    and (policy.get("retry_without_answer") or (
                        not run.get("last_message_received") and not run.get("last_message")
                        and not run.get("stdout_tail")))):
                classification, detail = "zero_output", "Responder exited without registering an answer."
        if (classification != "started_ok" and provider_remote.is_remote_cli(provider)
                and not run.get("remote_final_failure")):
            # whatever ended a remote CLI attempt, the
            # same request is never handed to the next connection, another Agent or here.
            run["remote_final_failure"] = {"code": "remote_" + str(classification),
                                           "reason": str(classification),
                                           "provider_id": provider.get("id")}
        role_invocations.finish(run, classification, detail)
        if classification == "started_ok":
            started_ok = True
            break
        last_reason = classification
        run["fallback_history"].append({
            "provider_id": provider.get("id"),
            "provider_name": provider.get("name"),
            "reason": classification,
            "detail": detail,
            "attempt_no": run.get("attempt_no"),
            "token_id": run.get("token_id"),
        })
        remote_failure = run.get("remote_final_failure")
        if remote_failure:
            # Kept on the per-connection history (persisted with the run record): the
            # target Agent, the Agent that actually claimed (if any) and the Job identity.
            # plus the cause, the Agent's own words and the Job's
            # working directory, so the GUI shows what actually failed.
            run["fallback_history"][-1]["remote_final"] = {
                key: remote_failure.get(key) for key in (
                    "code", "target_agent_id", "claimed_agent_id", "job_id", "attempt_id",
                    "cause", "message", "workdir")}
            run["last_message"] = detail
            # Only the explicit two-role Q chain may retry a settled remote failure.
            # An Agent whose termination is uncertain still owns its work and blocks retry.
            if not (policy and policy.get("retry_without_answer") and not run.get("remote_job_active")
                    and not run.get("timed_out") and not run.get("pause_requested")
                    and policy["may_fallback"]()):
                break
            run.pop("remote_final_failure", None)
        if run["cancel_event"].is_set():
            break

    if not started_ok:
        run["provider_id"] = None
        run["provider"] = None
    return started_ok


def _classify_end_reason(run: dict, started_ok: bool) -> None:
    """end_reason classification — order unchanged, default "exited".

    "user_paused": the inbox self-chain hit the user's pause flag at a step
    boundary and withheld the next token; the worker then exits normally, so the flag — not the
    exit itself — is what distinguishes a boundary stop.

    Producing nothing is deliberately NOT an end_reason. It is a JUDGMENT (outcome == "none"),
    and it is the combination of a clean "exited" with that judgment that opens a retry.
    """
    if not started_ok and not run["cancel_event"].is_set():
        run["end_reason"] = "all_providers_failed"
    elif run["cancel_event"].is_set():
        run["end_reason"] = "cancelled"
    elif run["timed_out"]:
        run["end_reason"] = "timeout"
    elif run.get("user_paused"):
        run["end_reason"] = "user_paused"
    else:
        run["end_reason"] = "exited"
