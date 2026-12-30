"""Chat run hook handlers: how the AI invoke engine reaches this package.

``flowgate.ai.invoke.chat_run_hooks`` defines the ports; the composition root
(``startup.py``) calls :func:`register` once at startup. Each handler is chat-only, and a
handler failure never fails the AI run (the hook port logs it and moves on).

    on_chat_run_start               admission: command capability, run start seq
    on_chat_run_prepare             worker, before any provider: start snapshot (0152), then
                                    where the Flow branch stands
    provide_chat_tools              API worker: the ``run_command`` tool (and the attachment
                                    upload request, the earlier change the discussion; the card question
                                    list / answer)
    on_chat_run_finalize            finalize: close open commands, record the run change, then
                                    the chat commit point and the cards of what was committed
    on_chat_run_cancel              cancel: close the run's commands before it is announced
    on_conversation_reply_appended  reply append: move the run's activity anchors
    accept_chat_call                API worker: accept a received tool call (card document
                                    call ledger, the earlier change L#3 W1)
    chat_start_stop_requested       admission: whether the press it admits was stopped

L#3 W4: cancel and finalize first close the run's card document edit
gate (``card_document_edit.chat_gate``) and only then do what they did before. Both end the
run's edit right: an edit-once is over with its call, however the call ended.
"""
from __future__ import annotations

import logging

from flowgate.ai.invoke import chat_run_hooks as hooks

from flowgate.interaction.chat.session import activity
from flowgate.interaction.chat.session import commands
from flowgate.interaction.chat.session import contracts as c
from flowgate.interaction.chat.session import run_changes
from flowgate.shared import ai_run_ports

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
    the run before its provider starts. No worktree-wide snapshot is taken any more. The
    commits after where the branch stands now are the run's (``runtime.source_card``). An
    edit-once call of the edge level high also gets the mark its blocked answer is judged by
    (``edge.calls.mark_start``)."""
    from flowgate.interaction.chat.edge import calls as edge_calls
    from flowgate.interaction.chat.runtime import source_card

    run_changes.start_snapshot(run)
    source_card.note_start(run)
    edge_calls.mark_start(run.get("token_id"))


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


def _end_grant(run: dict, *, cancelled: bool) -> None:
    """The call is over or cancelled: its tokens only read from now on, and a cancelled call's edit-once does not go on
    after the cards it ran. A failure is logged and never holds the stop."""
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.interaction.chat.runtime import card_followup
    try:
        token_service.end_chat_run(run)
        if cancelled:
            card_followup.end_edit_once(run["group_id"], ai_run_id=run["run_id"])
    except Exception:
        logger.error("ai-invoke %s: the run's edit right could not be ended", run.get("run_id"), exc_info=True)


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
    from flowgate.interaction.chat.edge import allowance as edge_allowance
    from flowgate.interaction.chat.edge import calls as edge_calls
    from flowgate.interaction.chat.runtime import source_card

    chat_gate.close_on_finalize(run)
    _end_grant(run, cancelled=_run_was_cancelled(run))
    edge_allowance.run_ended(run)
    if run.get("post_process_recovered"):
        _end_self_checks(run)
        source_card.make_cards(run)
        return
    reason = c.REASON_RUN_CANCELLED if _run_was_cancelled(run) else c.REASON_RUN_FINISHED
    try:
        commands.cancel_for_run(run["run_id"], reason)
    except Exception:
        logger.warning("chat command cleanup failed for %s", run.get("run_id"), exc_info=True)
    _end_self_checks(run)
    edge_calls.mark_end(run.get("token_id"))      # nothing of the run writes any more, and nothing is committed yet
    run_changes.finalize_run(run)
    # the chat commit point -- after the run change was stored. Never raises.
    from flowgate.interaction.chat.runtime import commit as chat_commit_service
    chat_commit_service.commit_on_finalize(run)
    # an edit-mode spill the commit did not measure (no Git, nothing to commit on).
    from flowgate.ai.invoke.engine import finalize_steps
    finalize_steps.record_deferred_source(run)
    # every commit since the run started, the AI's own ones included. Never raises.
    source_card.make_cards(run)


def on_chat_run_cancel(run: dict, announce) -> None:
    """L#3 (W4): the run's edit right ends first, then ① close the card document edit gate (``cancelled``; waits
    at most CANCEL_DRAIN_SEC for edits already past it, a failure never blocks the cancel) ②
    the existing command stop, which announces the cancel under its launch gate."""
    from flowgate.flow.card.document_edit.chat import gate as chat_gate

    _end_grant(run, cancelled=True)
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
    hooks.CHAT_START_STOP_REQUESTED: chat_start_stop_requested,
}


def _edge_handlers() -> dict:
    """The edge level of a chat call, for token issue, the prompts and the conversation turns, and the commit message
    style of a project."""
    from flowgate.interaction.chat.edge import allowance, calls, guard, marker, section, turn_view
    from flowgate.interaction.chat.runtime import settings
    from flowgate.workspace.project.settings import commit_message
    return {
        ai_run_ports.CHAT_EDGE_LEVEL: settings.edge_level_for_call,
        ai_run_ports.CHAT_EDGE_ISSUED: calls.issued,
        ai_run_ports.CHAT_EDGE_PROMPT: section.with_section,
        ai_run_ports.CHAT_EDGE_ANSWERED: calls.answered,
        ai_run_ports.CHAT_EDGE_TURNS: turn_view.for_screen,
        ai_run_ports.CHAT_EDGE_AI_BODY: marker.without_marker,
        ai_run_ports.CHAT_EDGE_SOURCE_REFUSAL: guard.source_refusal,
        ai_run_ports.CHAT_EDGE_SOURCE_CHANGED: guard.source_changed,
        ai_run_ports.CHAT_EDGE_EDIT_ONCE_COMMITTED: calls.edit_once_committed,
        ai_run_ports.CHAT_EDGE_HANDED_OVER: calls.mark_start,
        ai_run_ports.CHAT_EDGE_ALLOWANCE_CHECK: allowance.check_start,
        ai_run_ports.CHAT_EDGE_ALLOWANCE_CARRIES: allowance.carries,
        ai_run_ports.CHAT_EDGE_ALLOWANCE_HOLD: allowance.hold,
        ai_run_ports.CHAT_EDGE_ALLOWANCE_START_FAILED: allowance.start_failed,
        ai_run_ports.PROJECT_COMMIT_STYLE: commit_message.style_for_commit,
    }


def _shown_mode_handlers() -> dict:
    """The mode the chat screens show, for the Graph runs and leases (a card took or left the Flow) and token issue."""
    from flowgate.interaction.chat.runtime import shown_mode
    return {
        ai_run_ports.CHAT_CARDS_CHANGED: shown_mode.cards_changed,
        ai_run_ports.CHAT_ANSWERING_MODE: shown_mode.answering_mode,
    }


def _settings_handlers() -> dict:
    """What the System settings screens show about the chat."""
    from flowgate.interaction.chat.session import command_policy
    return {ai_run_ports.CHAT_EXECUTE_MODE_VIEW: command_policy.execute_mode_view}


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
    for name, handler in (_edge_handlers() | _shown_mode_handlers() | _settings_handlers()).items():
        ai_run_ports.register(name, handler)


def unregister() -> None:
    from flowgate.flow.graph.ports import first_names_hooks
    first_names_hooks.register(None)
    first_names_hooks.register_completion(None)
    first_names_hooks.register_title(None, None)
    from flowgate.interaction.chat.runtime import card_followup
    card_followup.unregister()
    for name in HANDLERS:
        hooks.unregister(name)
    for name in _edge_handlers() | _shown_mode_handlers() | _settings_handlers():
        ai_run_ports.unregister(name)


def recover_on_startup() -> dict:
    """Startup recovery: open commands of a dead process are cancelled (never resumed), its self-check requests end,
    activity anchors left behind are repaired, allowances its calls held are settled, and an edit-once whose chat it was
    waking is over."""
    from flowgate.interaction.chat.edge import allowance as edge_allowance
    from flowgate.interaction.chat.runtime import card_followup, case_self_check

    closed = commands.recover()
    case_self_check.end_for_run()
    moved = activity.reconcile()
    try:
        edge_allowance.recover_all()
    except Exception:
        logger.warning("chat edge allowances were not recovered", exc_info=True)
    try:
        card_followup.recover()
    except Exception:
        logger.warning("the edit-once of chats being woken were not ended", exc_info=True)
    return {"commands_closed": closed, "anchors_moved": moved}
