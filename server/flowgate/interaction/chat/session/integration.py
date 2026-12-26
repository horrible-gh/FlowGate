"""Chat run hook handlers: how the AI invoke engine reaches this package.

``flowgate.ai.invoke.chat_run_hooks`` defines the ports; the composition root
(``startup.py``) calls :func:`register` once at startup. Each handler is chat-only, and a
handler failure never fails the AI run (the hook port logs it and moves on).

    on_chat_run_start               admission: command capability, run start seq
    on_chat_run_prepare             worker, before any provider: start snapshot (0152)
    provide_chat_tools              API worker: the ``run_command`` tool (and the attachment
                                    upload request, the earlier change the discussion; the card question
                                    list / answer)
    on_chat_run_finalize            finalize: close open commands, record the run change, then
                                    the chat commit point
    on_chat_run_cancel              cancel: close the run's commands before it is announced
    on_conversation_reply_appended  reply append: move the run's activity anchors
    accept_chat_call                API worker: accept a received tool call (card document
                                    call ledger, the earlier change L#3 W1)
    on_chat_run_cancel_recovered    post-process recovery of a cancelled run: give its edit-once
                                    back before the lease goes
    chat_start_stop_requested       admission: whether the press it admits was stopped

L#3 W4: cancel and finalize first close the run's card document edit
gate (``card_document_edit.chat_gate``) and only then do what they did before.
"""
from __future__ import annotations

import logging

from flowgate.ai.invoke import chat_run_hooks as hooks

from flowgate.interaction.chat.session import activity
from flowgate.interaction.chat.session import commands
from flowgate.interaction.chat.session import contracts as c
from flowgate.interaction.chat.session import run_changes

logger = logging.getLogger(__name__)


def on_chat_run_start(run: dict) -> None:
    # The capability that lets this run ask for commands (capability_required):
    # only a run whose issued token carries command access -- edit (read_write: edit, or an
    # edit_once that won its claim) or execute (commands only). A
    # reading chat is never offered the tool; the gate itself stays commands._authorize_run,
    # which re-judges the token (and an execute token's command scope) at creation,
    # approval and spawn.
    access = commands.command_access(run)
    run["chat_command_capability"] = access is not None
    run["chat_command_access"] = access
    run["chat_start_seq"] = activity.run_start_seq(run.get("doc_ref"))


def on_chat_run_prepare(run: dict) -> None:
    """On the worker thread before any provider starts: begin recording the run's own
    source writes (``run_changes`` / ``run_source_ledger``). Nothing can change files for
    the run before its provider starts. No worktree-wide snapshot is taken any more."""
    run_changes.start_snapshot(run)


def provide_chat_tools(run) -> list[dict]:
    """``run_command`` for a run admitted through :func:`on_chat_run_start` with the command
    capability (or, with ``run=None``, the description for the CLI mention built before the
    run exists; the mention adds it only for a token with command access -- edit or execute)."""
    from flowgate.flow.card.document_edit.chat import tools as chat_tools
    from flowgate.flow.card.document_edit.chat import adapter as chat_adapter
    from flowgate.flow.card.document_edit.chat import documents as chat_documents
    from flowgate.flow.card.document_edit.chat import questions as chat_questions

    from flowgate.flow.graph.read import tools as graph_read_tools

    from flowgate.interaction.chat.control import tools as chat_control_tools
    from flowgate.interaction.chat.runtime import evidence_delete_tools

    from flowgate.workspace.document.attachments.requests import tools as attachment_request_tools

    tools = graph_read_tools.descriptors()
    # (CH): control tower stage 1 -- place work cards and start the
    # Flow's run. Offered in every mode; reading mode is refused by the tool (chat_edit_mode_required).
    tools.extend(chat_control_tools.descriptors())
    if run is not None and not run.get("chat_command_access"):
        # a reading-mode chat is never offered the card discard (the tool refuses it too:
        # 403 chat_read_mode_forbidden); it points the user to the card menu instead.
        # nor the start card kind conversion (refused there too, same code).
        from flowgate.interaction.chat.control import discard_tools, kind_tools
        hidden = {discard_tools.DISCARD_TOOL, discard_tools.CANCEL_TOOL, kind_tools.TOOL}
        tools = [tool for tool in tools if tool.get("name") not in hidden]
    if run is None or run.get("chat_command_capability"):
        tools.append(commands.tool_descriptor(
            execute_mode=bool(run) and run.get("chat_command_access") == "execute"))
    # offered in reading mode too -- a request registers nothing
    # until a person approves it, and it never waits for that decision.
    tools.append(attachment_request_tools.chat_descriptor())
    tools.append(evidence_delete_tools.chat_descriptor())
    # the Flow's card questions (Q) — list and answer. Offered in every mode: an answer is
    # judged by the user's document create permission alone (Q#600), never by the chat's edit mode.
    tools.extend(chat_questions.descriptors())
    tools = tools + chat_tools.descriptors({
        chat_tools.READ_TOOL: chat_adapter.read_card_document_call_handler,
        chat_tools.REVISE_TOOL: chat_adapter.revise_card_document_call_handler,
        # doc_id read / existing-body edit / new-document create.
        chat_tools.READ_DOC_TOOL: chat_documents.read_document_call_handler,
        chat_tools.REVISE_DOC_TOOL: chat_documents.revise_document_call_handler,
        chat_tools.CREATE_DOC_TOOL: chat_documents.create_document_call_handler,
    })
    # a chat called from the mobile screen works in the chat alone -- its run is offered no card tool
    # (the tool does not exist for it; nothing is refused or explained). client_device owns the judgement.
    from flowgate.account.identity.tokens import client_device
    if client_device.run_hides_cards(run):
        tools = [tool for tool in tools if tool.get("name") in client_device.CARDLESS_TOOLS]
    return tools


def _run_was_cancelled(run: dict) -> bool:
    cancel_event = run.get("cancel_event")
    return bool(
        (cancel_event is not None and cancel_event.is_set())
        or run.get("status") == "cancelling"
        or run.get("end_reason") == "cancelled"
    )


def _restore_edit_once(run: dict) -> None:
    """a cancelled call gives its edit-once back. Here, before finalize releases the lease, so the next call
    of the conversation (held back with ``start_pending`` until then) is admitted with ``edit_once``. A run the
    post-process recovery ended was handled there, before its lease went (worker_launch). Never raises."""
    if not run.get("chat_edit_once_commit") or run.get("post_process_recovered") or not _run_was_cancelled(run):
        return
    try:
        from flowgate.infra.db.connection import now_iso
        from flowgate.interaction.chat.repository import user_chat_source_access
        user_chat_source_access.restore_once_for_run(run, now_iso())
    except Exception:
        logger.warning("chat edit_once restore failed for %s", run.get("run_id"), exc_info=True)


def on_chat_run_cancel_recovered(run: dict) -> None:
    """the post-process recovery ends a cancelled chat call; it gives its edit-once back before the recovery
    releases the lease (worker_launch), like finalize does. Never raises."""
    if not run.get("chat_edit_once_commit"):
        return
    try:
        from flowgate.infra.db.connection import now_iso
        from flowgate.interaction.chat.repository import user_chat_source_access
        user_chat_source_access.restore_once_for_run(run, now_iso())
    except Exception:
        logger.warning("ai-invoke %s: edit_once restore failed in recovery", run.get("run_id"), exc_info=True)


def chat_start_stop_requested() -> bool:
    """the chat press the calling admission thread admits was stopped (False outside an admission)."""
    from flowgate.interaction.chat.runtime import start_requests

    return start_requests.stop_requested()


def _end_self_checks(run: dict) -> None:
    """The call's test case self-check requests end with it. After the run is closed for new requests. Never raises."""
    from flowgate.interaction.chat.runtime import case_self_check

    try:
        case_self_check.end_for_run(run["run_id"])
    except Exception:
        logger.warning("case self-check cleanup failed for %s", run.get("run_id"), exc_info=True)


def on_chat_run_finalize(run: dict) -> None:
    """Commands first -- nothing of a finished run stays open and the end snapshot must
    not race a command still writing files -- then the run change.

    Before both, the card document edit gate closes with ``finished`` (0127 L#3 §2.7, W4);
    a gate already closed by a cancel keeps ``cancelled``. That step never raises."""
    from flowgate.flow.card.document_edit.chat import gate as chat_gate

    chat_gate.close_on_finalize(run)
    _restore_edit_once(run)
    if run.get("post_process_recovered"):
        _end_self_checks(run)
        return
    reason = c.REASON_RUN_CANCELLED if _run_was_cancelled(run) else c.REASON_RUN_FINISHED
    try:
        commands.cancel_for_run(run["run_id"], reason)
    except Exception:
        logger.warning("chat command cleanup failed for %s", run.get("run_id"), exc_info=True)
    _end_self_checks(run)
    run_changes.finalize_run(run)
    # the chat commit point -- after the run change was stored. Never raises.
    from flowgate.interaction.chat.runtime import commit as chat_commit_service
    chat_commit_service.commit_on_finalize(run)
    # an edit-mode spill the commit did not measure (no Git, nothing to commit on).
    from flowgate.ai.invoke.engine import finalize_steps
    finalize_steps.record_deferred_source(run)


def on_chat_run_cancel(run: dict, announce) -> None:
    """L#3 (W4): ① close the card document edit gate (``cancelled``; waits at most
    CANCEL_DRAIN_SEC for edits already past it, a failure never blocks the cancel) ②
    the existing command stop, which announces the cancel under its launch gate."""
    from flowgate.flow.card.document_edit.chat import gate as chat_gate

    chat_gate.close_on_cancel(run)
    commands.stop_run(run["run_id"], on_closed=announce)
    _end_self_checks(run)


def on_conversation_reply_appended(doc_id: str, turn: dict) -> None:
    activity.on_turn_appended(doc_id, turn)
    if turn.get("_naming_handled"):
        return
    # A reply can arrive after its composer/tab was closed. Use the same durable claim.
    try:
        from flowgate.interaction.chat.session.first_names_triggers import schedule_reply
        schedule_reply(doc_id, turn)
    except Exception as exc:
        logger.warning("flow naming reply exception_type=%s", type(exc).__name__)


def accept_chat_call(run: dict, call: dict):
    """L#3 W1: the server call context of a received tool call (or None)."""
    from flowgate.flow.card.document_edit.write import call_ledger

    return call_ledger.accept_call(run, call)


HANDLERS = {
    hooks.ON_CHAT_RUN_START: on_chat_run_start,
    hooks.ON_CHAT_RUN_PREPARE: on_chat_run_prepare,
    hooks.PROVIDE_CHAT_TOOLS: provide_chat_tools,
    hooks.ON_CHAT_RUN_FINALIZE: on_chat_run_finalize,
    hooks.ON_CHAT_RUN_CANCEL: on_chat_run_cancel,
    hooks.ON_CONVERSATION_REPLY_APPENDED: on_conversation_reply_appended,
    hooks.ACCEPT_CHAT_CALL: accept_chat_call,
    hooks.ON_CHAT_RUN_CANCEL_RECOVERED: on_chat_run_cancel_recovered,
    hooks.CHAT_START_STOP_REQUESTED: chat_start_stop_requested,
}


def register() -> None:
    """Connect every Conversation handler to its port (idempotent)."""
    from flowgate.flow.graph.ports import first_names_hooks
    from flowgate.interaction.chat.session.first_names_triggers import schedule_run, schedule_completed
    first_names_hooks.register(schedule_run)
    first_names_hooks.register_completion(schedule_completed)
    from flowgate.interaction.chat.session.first_names_triggers import submitted_title, title_request
    first_names_hooks.register_title(submitted_title, title_request)
    from flowgate.interaction.chat.runtime import card_followup
    card_followup.register()                                   # a card run's stop calls its chat again
    for name, handler in HANDLERS.items():
        hooks.register(name, handler)


def unregister() -> None:
    from flowgate.flow.graph.ports import first_names_hooks
    first_names_hooks.register(None)
    first_names_hooks.register_completion(None)
    first_names_hooks.register_title(None, None)
    from flowgate.interaction.chat.runtime import card_followup
    card_followup.unregister()
    for name in HANDLERS:
        hooks.unregister(name)


def recover_on_startup() -> dict:
    """Startup recovery: open commands of a dead process are cancelled (never resumed), its self-check requests end,
    and activity anchors left behind are repaired."""
    from flowgate.interaction.chat.runtime import case_self_check

    closed = commands.recover()
    case_self_check.end_for_run()
    moved = activity.reconcile()
    return {"commands_closed": closed, "anchors_moved": moved}
