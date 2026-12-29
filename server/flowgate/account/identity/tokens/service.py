"""Token service — issue / verify / consume / revoke.

All hash comparisons use hmac.compare_digest() to prevent timing attacks.
Pepper is managed via environment variables FLOWGATE_TOKEN_PEPPER_<id> / FLOWGATE_TOKEN_PEPPER_ACTIVE_ID.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

from fastapi import HTTPException

from flowgate.workspace.project.repository import projects as db_projects
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.flow.workflow.repository import workflow_events as db_events
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.account.identity.tokens import chat_mode, scratch as token_scratch
from flowgate.shared import ai_run_ports
from flowgate.infra.storage.paths import (
    get_storage_root,
    to_storage_relative,
    resolve_storage_dir,
)

_log = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────────────────────

TOKEN_TTL_HOURS = 24

# ── Internal helpers ─────────────────────────────────────────────────────────────────

def _pepper_env(name: str) -> str:
    """Resolve a pepper env var, preferring the real environment.

    Real OS env vars (and tests that set os.environ directly) take priority.
    Falls back to the pydantic `settings` object, because pydantic-settings loads
    .env into `settings` only — it does NOT export those values to os.environ, so
    pepper values supplied via .env are invisible to os.environ.get() alone.
    """
    value = os.environ.get(name)
    if not value:
        try:
            from config import settings
            value = getattr(settings, name, None)
            if value is None:
                # pydantic matches .env vars case-insensitively and stores them on
                # uppercase fields; the pepper id (e.g. ACTIVE_ID="v1") may differ
                # in case from the field suffix ("V1"). Mirror that tolerance here.
                lname = name.lower()
                for fname in getattr(settings, "model_fields", {}):
                    if fname.lower() == lname:
                        value = getattr(settings, fname, None)
                        break
        except Exception:
            value = None
    return (value or "").strip()


def _active_pepper() -> tuple[str, str]:
    """Return (pepper_id, pepper_value).

    Reads the active pepper id from FLOWGATE_TOKEN_PEPPER_ACTIVE_ID,
    and the actual value from FLOWGATE_TOKEN_PEPPER_<id>.
    """
    active_id = _pepper_env("FLOWGATE_TOKEN_PEPPER_ACTIVE_ID")
    if not active_id:
        raise RuntimeError(
            "FLOWGATE_TOKEN_PEPPER_ACTIVE_ID environment variable is not set."
        )
    value = _pepper_env(f"FLOWGATE_TOKEN_PEPPER_{active_id}")
    if not value:
        raise RuntimeError(
            f"FLOWGATE_TOKEN_PEPPER_{active_id} environment variable is not set."
        )
    return active_id, value


def _pepper_by_id(pepper_id: str) -> str:
    """Return the pepper value for pepper_id. For supporting old peppers during verification."""
    value = _pepper_env(f"FLOWGATE_TOKEN_PEPPER_{pepper_id}")
    if not value:
        raise RuntimeError(
            f"FLOWGATE_TOKEN_PEPPER_{pepper_id} environment variable is not set."
        )
    return value


def _hash_token(raw: str, pepper: str) -> str:
    """Return SHA256(raw + pepper) (64-character hex string)."""
    return hashlib.sha256((raw + pepper).encode("utf-8")).hexdigest()


def _verify_hash(stored_hash: str, candidate_hash: str) -> bool:
    """Constant-time comparison to prevent timing attacks."""
    return hmac.compare_digest(stored_hash.encode(), candidate_hash.encode())


def _next_token_id() -> str:
    """Independent 128-bit ids across processes; legacy numbered ids stay readable."""
    date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"tok_{date_str}_{secrets.token_hex(16)}"


def _sanitize_project_name(name: str) -> str:
    """Normalize project_name to a filesystem-safe form (allows only alphanumerics, underscores, and hyphens)."""
    return re.sub(r"[^A-Za-z0-9_\-]", "_", name) or "_"


def _scratch_dir(project_id: str, token_id: str) -> Path:
    """Return the per-token scratch directory path.

    Uses project_name instead of project_id in the path for readability.
    Falls back to project_id if the project lookup fails.
    """
    project = db_projects.get_by_id(project_id)
    project_name = project["project_name"] if project else project_id
    safe_name = _sanitize_project_name(project_name)
    return (get_storage_root() / "work" / safe_name / token_id).resolve()


def scratch_dir_path(project_id: str, token_id: str) -> str:
    """Return the per-token scratch directory path as a string (single source of truth)."""
    return str(_scratch_dir(project_id, token_id))


# the execute capability of a chat token (tokens.command_access).
CHAT_EXECUTE = "execute"

# The mode the screen showed on a chat call (client_source_access_mode). It only narrows: the call is taken
# with the narrower of it and the stored mode, which stays the cap. edit_once and edit are equally wide.
CLIENT_SOURCE_ACCESS_FIELD = "client_source_access_mode"
_MODE_WIDTH = {"read_only": 0, "execute": 1, "edit_once": 2, "edit": 2}
CLIENT_SOURCE_ACCESS_VALUES = frozenset(_MODE_WIDTH)


def chat_mode_width(mode: str) -> int:
    """How much a chat mode allows; edit_once and edit are equally wide."""
    return _MODE_WIDTH.get(mode, 0)


def narrow_chat_mode(stored: str, shown: Optional[str]) -> str:
    """The stored mode, or the shown mode where it is narrower (None or an unknown value: the stored mode)."""
    if shown in _MODE_WIDTH and _MODE_WIDTH[shown] < _MODE_WIDTH.get(stored, 0):
        return shown
    return stored


def _shown_mode_may_claim(shown: Optional[str]) -> bool:
    """Whether a call with this shown mode could still take an edit-once claim (None or an unknown value: it could)."""
    return shown not in _MODE_WIDTH or _MODE_WIDTH[shown] >= _MODE_WIDTH["edit_once"]


def _modes_of(user_id: str, project: str, group_id: str, chat_doc_id: Optional[str]) -> tuple[str, str]:
    """``(saved, chosen)``: the chat mode this user saved for the Flow (read_only when none was) and the one their
    conversation ``chat_doc_id`` works in: the saved one, or edit_once while the cards its edit-once call started are
    not done (None: no conversation, the saved one)."""
    from flowgate.interaction.chat.repository import user_chat_source_access as db_source_access
    saved = db_source_access.resolve_source_access_mode(user_id, project, group_id)
    return saved, db_source_access.chosen_source_access_mode(user_id, project, group_id, saved, chat_doc_id)


def next_chat_mode(user_id: str, project: str, group_id: str, chat_doc_id: Optional[str] = None) -> str:
    """The mode a chat call this user makes now in the conversation ``chat_doc_id`` (None: a new one) gets: read_only
    while a card holds the Flow, else the chosen one. The screen shows it, and :func:`resolve_chat_call_access` grants
    it."""
    return _call_mode(_modes_of(user_id, project, group_id, chat_doc_id)[1], group_id)


def _call_mode(chosen: str, group_id: str) -> str:
    return chat_mode.READ_ONLY if chosen in _WIDER_THAN_READ and card_holds_flow(group_id) else chosen


# How a chat call that asks for more than reading is taken while a card holds its Flow (card_holds_flow):
# CARD_RUN_DOWNGRADE -- the call becomes a read call (the in-app call and the copied mention alike);
# CARD_RUN_REFUSE -- refused with 409 graph_run_locked (the wake-up call of interaction.chat.runtime.card_followup,
# which retries until it may edit), and every edit / execute call a run admitted without downgrading;
# CARD_RUN_READ -- admission already took the call as a read call: it stays one, even if the card ends meanwhile.
CARD_RUN_DOWNGRADE = "downgrade"
CARD_RUN_REFUSE = "refuse"
CARD_RUN_READ = "read"
# The saved modes that ask for more than reading (user_chat_source_access).
_WIDER_THAN_READ = ("edit", "edit_once", "execute")


def card_holds_flow(group_id: Optional[str]) -> bool:
    """A card holds the Flow: its Graph run is running, paused or stopping, or the group AI lease is held by a run
    that is not a chat (a card's AI run). Another conversation's edit chat holding the lease is not a card: a call
    behind it keeps waiting for it (409 run_in_progress)."""
    if not group_id:
        return False
    from flowgate.flow.graph.ports import graph_execution_hooks
    if graph_execution_hooks.call("chat_run_locked", group_id):
        return True
    from flowgate.ai.invoke.repository import group_ai_leases
    active = group_ai_leases.get_active(group_id)
    return bool(active) and active.get("action_scope") != "chat"


def resolve_chat_call_access(
    issued_to: str, project: str, group_id: Optional[str], while_card_runs: str = CARD_RUN_DOWNGRADE,
    locale: Optional[str] = None, client_mode: Optional[str] = None, chat_doc_id: Optional[str] = None,
) -> tuple[Optional[str], bool, bool]:
    """The capability of one chat call in the conversation ``chat_doc_id``: ``(source_access, claim_deferred,
    card_read)``.

    ``source_access`` is ``"read"``, ``"read_write"`` or ``"execute"`` (the execute mode -- the caller stores it as
    ``source_access="read"`` + ``command_access="execute"``, never as write access). ``claim_deferred`` is True only
    for a saved edit_once (``source_access`` None): the claim has to run inside the transaction of the token INSERT,
    so the caller performs it there. An edit-once that goes on after its cards was claimed by its first call and goes
    on in the conversation of that call only.

    ``card_read`` is True when the call was taken as a read call because a card holds the Flow (``while_card_runs``)
    while the user's mode is wider, also when the screen showed read for that reason: it then gets
    ``("read", False, True)`` -- no write access, no command access, no edit-once claim. The user's saved mode is
    never changed here, so the next call after the card works in the chosen mode again. The token issue (every path)
    and the AI run admission share this one judgement, and the screen shows the same one (:func:`next_chat_mode`).

    The caller never supplies capability: ``client_mode`` (the mode the screen showed) can only narrow the user's own
    mode (:func:`narrow_chat_mode`), and a narrowed edit_once takes no claim.
    """
    if not group_id:
        return "read", False, False
    # run stale-claim recovery before judging eligibility so a
    # crashed/abandoned edit_once claim never blocks a fresh one. A call whose shown mode is narrower than edit_once
    # can take no claim, so it skips the sweep: it leaves the stored mode and the claim marker as they were.
    if _shown_mode_may_claim(client_mode):
        from flowgate.interaction.chat.runtime import settings as chat_settings_service
        chat_settings_service.recover_stale_claim(issued_to, project, group_id)
    saved, chosen = _modes_of(issued_to, project, group_id, chat_doc_id)
    if while_card_runs == CARD_RUN_REFUSE:
        mode = narrow_chat_mode(chosen, client_mode)
        if mode in _WIDER_THAN_READ:
            _refuse_during_graph_run(group_id, locale)
    else:
        now = chat_mode.READ_ONLY if while_card_runs == CARD_RUN_READ else _call_mode(chosen, group_id)
        if now != chosen:
            return "read", False, True
        mode = narrow_chat_mode(now, client_mode)
    if mode == "execute":
        return CHAT_EXECUTE, False, False
    if mode == saved == chat_mode.EDIT_ONCE:
        return None, True, False
    return ("read_write" if mode in ("edit", chat_mode.EDIT_ONCE) else "read"), False, False


def _refuse_during_graph_run(group_id: Optional[str], locale: Optional[str]) -> None:
    from flowgate.flow.graph.ports import graph_execution_hooks
    graph_execution_hooks.call("chat_source_refusal", group_id, locale)


def refuse_while_card_runs(group_id: Optional[str], locale: Optional[str] = None) -> None:
    """A chat call started with an allowance is never taken as a read call: while a card holds the Flow it is refused
    (409 graph_run_locked), whatever its mode, and the allowance stays ready."""
    _refuse_during_graph_run(group_id, locale)
    if card_holds_flow(group_id):
        raise HTTPException(status_code=409, detail={
            "code": "graph_run_locked", "message": "A card's AI is working in this Flow; try again once it is done.",
            "flow_id": group_id})


def chat_card_read(user_id: Optional[str], project: str, group_id: Optional[str],
                   source_access: Optional[str], command_access: Optional[str] = None,
                   client_mode: Optional[str] = None, chat_doc_id: Optional[str] = None) -> bool:
    """A chat token taken as a read call while a card held its Flow: a read grant with no command access although
    the user's own mode asks for more (edit, edit-once, execute) -- that call never changes the saved mode.
    A call the screen showed as read (``client_mode``) is one only while a card holds the Flow: the screen shows read
    for that reason then. Without a card the user's screen simply showed read."""
    if source_access != "read" or command_access or not (user_id and group_id):
        return False
    chosen = _modes_of(user_id, project, group_id, chat_doc_id)[1]
    return chosen in _WIDER_THAN_READ and (
        narrow_chat_mode(chosen, client_mode) in _WIDER_THAN_READ or card_holds_flow(group_id))


def _copied_call_mode(user_id: str, project: str, group_id: str, chat_doc_id: str,
                      client_mode: Optional[str]) -> Optional[str]:
    """The mode a mention copied now is capped to: the one its screen sent, and while a call of the user answers in
    the conversation no more than that call may do, which is what the screen shows."""
    from flowgate.interaction.chat.runtime import shown_mode
    answering = shown_mode.answering_mode(user_id, project, group_id, chat_doc_id)
    if answering is None:
        return client_mode
    return narrow_chat_mode(client_mode, answering) if client_mode in _MODE_WIDTH else answering


def _settle_copied_mentions(token: dict, wide: bool, edit_once_goes_on: bool) -> None:
    """``token`` was just stored: a copied mention does no more than the screen of its conversation shows. A call of an
    AI run that starts there caps the mentions copied before, and one that goes on with an edit-once takes it over from
    them; a mention copied (``wide``: for more than reading) just as a card took the Flow did not see it."""
    if token["ai_run_id"]:
        mode = chat_mode.READ_ONLY if edit_once_goes_on else chat_mode.mode_of(
            db_tokens.get_by_id(token["token_id"]) or {})
        db_tokens.narrow_copied_chats(token["issued_to"], token["project"], token["group_id"], token["doc_ref"], mode)
    elif wide:
        hold_copied_mentions(token["group_id"])


def hold_copied_mentions(group_id: Optional[str]) -> None:
    """While a card holds the Flow its copied chat mentions only read, as every screen there shows; their users'
    screens are told."""
    if card_holds_flow(group_id):
        for owner in db_tokens.hold_copied_chats(group_id):
            chat_mode.announce(owner["issued_to"], owner["project"], group_id)


def issue(
    project: str,
    group_id: Optional[str],
    action_scope: str,
    doc_ref: Optional[str],
    issued_to: str,
    continuation_target_seq: Optional[int] = None,
    continuation_review_mode: bool = False,
    continuation_locale: Optional[str] = None,
    merge_id: Optional[int] = None,
    continuation_instruction_mode: Optional[str] = None,
    provider_id: Optional[str] = None,
    ai_run_id: Optional[str] = None,
    # per-item_seq N/T auto-approve selection for an ai_direct continuation
    # chain. NULL/[] for every non-continuous or selection-less token (db/tokens.py
    # normalizes and JSON-round-trips this — see _dump_auto_approve_item_seqs).
    continuation_auto_approve_item_seqs: Optional[list] = None,
    failure_origin_target_run_id: Optional[str] = None,
    failure_origin_before_marker: Optional[str] = None,
    # the screen a chat AI call was made from ("mobile" / "desktop"; None = not told). Stored on a chat token
    # only and never changed afterwards (flowgate.account.identity.tokens.client_device).
    client_device: Optional[str] = None,
    # a chat call while a card holds its Flow (CARD_RUN_DOWNGRADE / CARD_RUN_REFUSE / CARD_RUN_READ); chat only.
    chat_while_card_runs: str = CARD_RUN_DOWNGRADE,
    # The mode the screen showed on this chat call; it only narrows the stored mode. Chat only.
    client_source_access_mode: Optional[str] = None,
    # The [allow this time] the user started this chat call with; the token takes it or is not made. Chat only.
    edge_allowance_id: Optional[str] = None,
    # FlowGate calls the chat again on its own (a card run stopped). Chat only.
    chat_followup: bool = False,
) -> dict:
    """Issue a token → return dict containing (raw_token, token_id, expires_at, scratch_dir).

    1. Generate raw_token
    2. Compute hash
    3. (chat only) resolve capability / run the edit_once claim CAS
    4. INSERT into tokens
    5. Create scratch directory
    6. Record workflow_events.token_issued

    Continuous work (option B): when continuation_target_seq is
    given, the token carries the unmanned-chain stop point (target item_seq) and the
    AI-review-mode flag. Both persist on the token so the inbox self-chain
    (inbox_routes._handle_new) can read them off the just-consumed token and mint the
    next step's token without a human re-issuing it. NULL/False ⇒ ordinary token.

    for ``action_scope == "chat"`` the token's ``source_access``
    capability (``read``/``read_write``) is decided here from the issuing user's own
    stored setting — never accepted from a caller. When that setting is ``edit_once``,
    the claim CAS + the token INSERT + the ``token_issued`` event are one atomic
    ``store.transaction()``: a claim that "won" must never be visible unless
    its token row also landed, and vice versa.
    """
    if action_scope == "chat" and group_id:
        from flowgate.workspace.document.repository import documents as db_documents
        chat = db_documents.get_by_id(doc_ref) if doc_ref else None
        if (not chat or str(chat.get("type_code") or chat.get("type") or "").upper() != "CH"
                or chat.get("project_id") != project or chat.get("group_id") != group_id):
            raise HTTPException(status_code=403, detail="Chat token scope does not match its document.")
        # Only the server-read CH affiliation selects the capability/claim row.
        project, group_id = chat["project_id"], chat["group_id"]
        if not ai_run_id:
            client_source_access_mode = _copied_call_mode(
                issued_to, project, group_id, doc_ref, client_source_access_mode)

    raw_token = secrets.token_urlsafe(32)
    pepper_id, pepper = _active_pepper()
    token_hash = _hash_token(raw_token, pepper)
    token_id = _next_token_id()

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=TOKEN_TTL_HOURS)
    created_at_str = now.isoformat(timespec="seconds")
    expires_at_str = expires_at.isoformat(timespec="seconds")

    for attempt in range(5):
        scratch_path = _scratch_dir(project, token_id)
        stored_scratch = to_storage_relative(scratch_path, project)
        try:
            token_scratch.create(project, token_id, scratch_path)
            break
        except FileExistsError:
            _log.warning("token scratch collision id=%s attempt=%s", token_id, attempt + 1, exc_info=True)
            token_id = _next_token_id()
    else:
        raise HTTPException(503, "Task folder could not be allocated; please retry.")

    source_access: Optional[str] = None
    command_access: Optional[str] = None
    one_shot_claimed = False
    claim_deferred = False
    card_read = False

    data = {
        "token_id": token_id,
        "hash": token_hash,
        "pepper_id": pepper_id,
        "project": project,
        "group_id": group_id,
        "doc_ref": doc_ref,
        "action_scope": action_scope,
        "issued_to": issued_to,
        "created_at": created_at_str,
        "expires_at": expires_at_str,
        # Persist relative: scratch_dir lives under storage_root/work,
        # so it stays host/OS-invariant. verify() resolves it back to absolute.
        "scratch_dir": stored_scratch,
        "continuation_target_seq": continuation_target_seq,
        "continuation_review_mode": continuation_review_mode,
        # Chosen locale persisted so the unmanned self-chain honors it on every hop
        # without depending on a per-request x-locale header.
        "continuation_locale": continuation_locale,
        "merge_id": merge_id,
        "continuation_instruction_mode": continuation_instruction_mode,
        "provider_id": provider_id,
        "ai_run_id": ai_run_id,
        "continuation_auto_approve_item_seqs": continuation_auto_approve_item_seqs,
        "failure_origin_target_run_id": failure_origin_target_run_id,
        "failure_origin_before_marker": failure_origin_before_marker,
        # : what the call was issued with; a later narrowing is kept apart (tokens.chat_mode).
        "source_access": source_access,
        # "execute" for a chat token issued in execute mode, else NULL.
        # Kept as issued, like source_access.
        "command_access": None,
        "client_device": client_device if action_scope == "chat" else None,
    }

    # The edge level of a chat is fixed with its token; it is read before the transaction opens.
    edge_level, edge_fallback = (ai_run_ports.chat_edge_level(issued_to) if action_scope == "chat"
                                 else (ai_run_ports.CHAT_EDGE_BASE, False))

    # An allowed call goes on with the edit-once of the blocked one, whatever mode is saved or shown by now.
    edge_allowance_id = edge_allowance_id if action_scope == "chat" else None
    edit_once_carried = ai_run_ports.chat_edge_allowance_carries(edge_allowance_id)
    # An edit-once whose cards are done goes on in this call (resolve_chat_call_access); nothing is claimed again.
    edit_once_goes_on = False

    def _create_and_log() -> None:
        db_tokens.create(data)
        if edge_level != ai_run_ports.CHAT_EDGE_BASE or edge_allowance_id:
            ai_run_ports.chat_edge_issued(data, edge_level, edge_fallback, followup=chat_followup,
                                          allowance_id=edge_allowance_id,
                                          carried=edit_once_carried or edit_once_goes_on)
        if edge_allowance_id:
            ai_run_ports.chat_edge_allowance_hold(edge_allowance_id, data, edit_once_carried)
        if edit_once_carried or edit_once_goes_on:
            db_tokens.set_source_access(token_id, "read_write", chat_mode.EDIT_ONCE)
        db_events.create({
            "event_type": "token_issued",
            "project_id": project,
            "group_id": group_id,
            "document_id": None,
            "actor_user_id": issued_to,
            "from_state": None,
            "to_state": None,
            "metadata": (
                f'{{"token_id":"{token_id}",'
                f'"action_scope":"{action_scope}",'
                f'"doc_ref":"{doc_ref}"}}'
            ),
        })

    try:
        if action_scope == "chat":
            # a card holding the Flow turns an edit / edit-once / execute call into a read call (no claim taken,
            # the saved mode untouched); card_followup's wake-up is refused instead (resolve_chat_call_access).
            if edge_allowance_id:
                refuse_while_card_runs(group_id, continuation_locale)
            if edit_once_carried:
                source_access = "read_write"
            else:
                source_access, claim_deferred, card_read = resolve_chat_call_access(
                    issued_to, project, group_id, chat_while_card_runs, continuation_locale,
                    client_mode=client_source_access_mode, chat_doc_id=doc_ref,
                )
                # Written access without a saved edit is the edit-once that goes on; a deferred claim has none yet.
                edit_once_goes_on = (source_access == "read_write"
                                     and _modes_of(issued_to, project, group_id, doc_ref)[0] != "edit")
            if ai_run_id:
                from flowgate.ai.invoke.repository import chat_ai_leases
                if chat_ai_leases.get_by_run_id(ai_run_id) and (source_access != "read" or claim_deferred):
                    raise HTTPException(status_code=409, detail={
                        "code": "chat_mode_changed",
                        "message": "A read-chat run cannot gain write or execute capability; start a new run.",
                    })
            if source_access == CHAT_EXECUTE:
                # execute is its own capability, never write access.
                # Source/document tools keep judging source_access ("read"); only the
                # command gate reads command_access.
                source_access, command_access = "read", CHAT_EXECUTE
                data["command_access"] = command_access
            data["source_access"] = source_access
        # The ordinary token also needs an atomic INSERT + event boundary: if
        # event writing fails, leaving a live row after removing its directory
        # would make the failed issue externally observable.
        with get_store().transaction():
            if action_scope == "chat" and claim_deferred:
                from flowgate.interaction.chat.repository import user_chat_source_access as db_source_access
                # The claim FK requires the row first. Both writes are inside
                # this same transaction, as before.
                data["source_access"] = "read"
                _create_and_log()
                claim_result = db_source_access.claim(
                    issued_to, project, group_id, token_id, created_at_str, created_at_str
                )
                source_access = claim_result["source_access"]
                one_shot_claimed = claim_result["one_shot_claimed"]
                if one_shot_claimed:
                    db_tokens.set_source_access(token_id, source_access, chat_mode.EDIT_ONCE)
            else:
                _create_and_log()
    except Exception:
        if not token_scratch.delete_owned(project, token_id, scratch_path, rollback=True):
            _log.warning("token issue scratch rollback failed for %s", token_id)
        raise

    if edge_fallback and not edge_allowance_id:
        ai_run_ports.chat_edge_issued(data, edge_level, True)
    # A carried edit-once has a read mode saved by now: the blocked call took it. A mode picked since closed the carry.
    if (source_access == "read_write" or command_access) and not edit_once_carried:
        _narrow_to_the_chosen_mode(issued_to, project, group_id, doc_ref, one_shot_claimed)
    if action_scope == "chat" and group_id:
        _settle_copied_mentions(data, source_access == "read_write" or bool(command_access), edit_once_goes_on)
    if action_scope == "chat" and group_id and (edit_once_carried or ai_run_id):
        chat_mode.announce(issued_to, project, group_id)       # the screen shows what the call that starts now may do
    token_scratch.sweep_on_issue(project)
    _record_self_check_anchor(data)

    return {
        "raw_token": raw_token,
        "project": project,
        "token_id": token_id,
        "expires_at": expires_at_str,
        "scratch_dir": str(scratch_path),
        "group_id": group_id,
        "continuation_target_seq": continuation_target_seq,
        "continuation_review_mode": continuation_review_mode,
        "continuation_locale": continuation_locale,
        "merge_id": merge_id,
        "continuation_instruction_mode": continuation_instruction_mode,
        "provider_id": provider_id,
        "ai_run_id": ai_run_id,
        "continuation_auto_approve_item_seqs": continuation_auto_approve_item_seqs,
        "failure_origin_target_run_id": failure_origin_target_run_id,
        "failure_origin_before_marker": failure_origin_before_marker,
        # None for every non-chat token (unchanged wire shape otherwise).
        "source_access": source_access,
        "command_access": command_access,
        "one_shot_claimed": one_shot_claimed,
        # True for a chat call that goes on with an edit-once claimed before: the one of the blocked call its
        # allowance names, or the one whose cards are done.
        "edit_once_carried": edit_once_carried or edit_once_goes_on,
        # True for a chat call taken as a read call because a card holds its Flow.
        "card_read": card_read,
        # The shown mode this chat call was capped to (a copied mention: also by the call answering there).
        "client_source_access_mode": client_source_access_mode,
    }


def _narrow_to_the_chosen_mode(user_id: str, project: str, group_id: str, chat_doc_id: Optional[str],
                               one_shot_claimed: bool) -> None:
    """A narrower mode the user saved while this token was being stored did not see the token; it applies all the
    same. An edit-once claim turned the saved mode to read only itself: its own commit answers for a later save."""
    if not one_shot_claimed:
        db_tokens.narrow_chat_grants(user_id, project, group_id,
                                     _modes_of(user_id, project, group_id, chat_doc_id)[1])


def _tell_call_over(token_rec: dict) -> None:
    """A chat call of an AI run, or one that took an edit-once, may no longer work with this token: the user's screens
    show again what their next call gets."""
    if token_rec.get("action_scope") == "chat" and token_rec.get("group_id") and (
            token_rec.get("ai_run_id") or token_rec.get("chat_mode") == chat_mode.EDIT_ONCE):
        chat_mode.announce(token_rec["issued_to"], token_rec["project"], token_rec["group_id"])


def end_chat_run(run: dict) -> None:
    """The run was cancelled or ended (``run``: its record or its lease row): a chat call's tokens only read from now
    on, and an edit-once it held is over. A run of any other kind is left as it is."""
    # What is left of the run (its commit, its lease) is no call whose grant a screen shows.
    run["chat_call_over"] = True
    for token_id in dict.fromkeys(str(run.get(key) or "") for key in ("token_id", "current_token_id")):
        if token_id:
            ended = db_tokens.end_chat_grant(token_id) or db_tokens.get_by_id(token_id)
            if ended:
                _tell_call_over(ended)


def _record_self_check_anchor(data: dict) -> None:
    """The Self-check work unit's pre-change basis, written once
    when the unit's first token is issued, before the token is handed back.

    This is the one point every issue path passes (manual issue, AI run admission, the
    continuation chain), so no caller carries any of it. It runs after the token row
    committed and outside that transaction: a failure is logged, and the issue's result,
    shape and rollback stay exactly as they were.
    """
    if data.get("action_scope") not in ("new", "edit") or not data.get("group_id"):
        return
    try:
        from flowgate.delivery.report.self_check import anchor as tr_self_check_anchor  # lazy -- import cycle

        tr_self_check_anchor.record_on_issue(data)
    except Exception:
        _log.warning("self-check anchor not recorded for token %s", data.get("token_id"), exc_info=True)


def verify(raw_token: str) -> dict:
    """Verify a token → return token record. Raises HTTPException on failure.

    State check priority:
      1. revoked_at IS NOT NULL → 401
      2. consumed_at IS NOT NULL → 401
      3. expires_at < now() → 401
      4. valid
    """
    # Compute hash with all active/inactive peppers, then DB lookup
    # Try active pepper first; on failure, remap from DB pepper_id and retry
    token_rec = _find_token_by_raw(raw_token)
    if token_rec is None:
        raise HTTPException(
            status_code=401,
            detail="Token is invalid",
        )

    if token_rec.get("revoked_at"):
        raise HTTPException(
            status_code=401,
            detail="Token has been revoked",
        )
    if token_rec.get("consumed_at"):
        raise HTTPException(
            status_code=401,
            detail="Token has already been used",
        )

    expires_at = datetime.fromisoformat(token_rec["expires_at"])
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        raise HTTPException(
            status_code=401,
            detail="Token has expired. Please inform the user of the copied message result.",
        )

    # scratch_dir is persisted relative. Every consumer of the verified
    # record (the inbox doc_path security jail, worker scratch staging, mention
    # bodies) needs a usable absolute OS path, so resolve it here at the single
    # gateway. Legacy absolute values pass through unchanged.
    stored_scratch = token_rec.get("scratch_dir")
    if stored_scratch:
        resolved_scratch = resolve_storage_dir(stored_scratch, token_rec.get("project"))
        if resolved_scratch is not None:
            token_rec["scratch_dir"] = str(resolved_scratch)

    return token_rec


def inspect_for_replay(raw_token: str) -> dict:
    """Authenticate a raw worker token while allowing a consumed-row replay.

    Revocation, expiry, and hash checks remain identical to verify(); only the
    consumed_at rejection is deferred to the conversation adapter, which first
    checks whether the exact idempotent turn already exists.
    """
    token_rec = _find_token_by_raw(raw_token)
    if token_rec is None:
        raise HTTPException(status_code=401, detail="Token is invalid")
    if token_rec.get("revoked_at"):
        raise HTTPException(status_code=401, detail="Token has been revoked")
    expires_at = datetime.fromisoformat(token_rec["expires_at"])
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        raise HTTPException(
            status_code=401,
            detail="Token has expired. Please inform the user of the copied message result.",
        )
    stored_scratch = token_rec.get("scratch_dir")
    if stored_scratch:
        resolved_scratch = resolve_storage_dir(stored_scratch, token_rec.get("project"))
        if resolved_scratch is not None:
            token_rec["scratch_dir"] = str(resolved_scratch)
    return token_rec


def _find_token_by_raw(raw_token: str) -> Optional[dict]:
    """Search the tokens table by raw_token.

    1) Compute hash with the active pepper → DB lookup
    2) If not found, cannot try other known peppers from raw_token alone → return None
       (pepper_id is only known from a record whose hash matches)
    Note: Pepper rotation policy — old pepper tokens expire naturally within TTL. This
    implementation searches only with the active pepper, so old tokens issued just after a
    pepper rotation cannot be verified.
    Recommended: exhaust TTL of pre-rotation tokens before rotating pepper (operational procedure).
    """
    try:
        pepper_id, pepper = _active_pepper()
    except RuntimeError:
        return None

    candidate_hash = _hash_token(raw_token, pepper)
    row = db_tokens.get_by_hash(candidate_hash)
    if row and _verify_hash(row["hash"], candidate_hash):
        return row
    return None


def consume(
    token_id: str, project_id: str, doc_id: Optional[str] = None,
    *, require_claim: bool = False,
) -> bool:
    """consumed_at = now() + workflow_events.token_consumed.

    Returns True when the token is consumed by this call. With ``require_claim=True``
    the consume is a compare-and-swap: a token some other request already consumed
    returns False and writes NO token_consumed event, so the caller can abort instead
    of adding a second artifact for one token. The default stays the
    historical unconditional behaviour for every other inbox action, which returns
    True and is still safe to call twice.

    Both the UPDATE and the event are ordinary store writes, so a caller that wraps
    this in ``FlowGateStore.transaction()`` gets claim + event + its own row in one
    durable commit boundary; on rollback the token goes back to unconsumed with no
    event behind it.
    """
    if require_claim:
        if not db_tokens.consume_claim(token_id):
            return False
    else:
        db_tokens.consume(token_id)
    token_rec = db_tokens.get_by_id(token_id)
    if token_rec is None:
        # The row is gone between the UPDATE and this read: there is nothing left to
        # describe in an event, but a claim that landed is still a claim.
        return require_claim

    db_events.create({
        "event_type": "token_consumed",
        "project_id": project_id,
        "group_id": token_rec.get("group_id"),
        "document_id": None,
        "actor_user_id": token_rec["issued_to"],
        "from_state": None,
        "to_state": None,
        "metadata": (
            f'{{"token_id":"{token_id}"'
            + (f',"doc_id":"{doc_id}"' if doc_id else "")
            + "}"
        ),
    })
    _link_self_check_drafts(token_rec, doc_id)
    _tell_call_over(token_rec)
    return True


def _link_self_check_drafts(token_rec: dict, doc_id: Optional[str]) -> None:
    """a TR(new) token's pre-registration Self-check runs join the TR it registered.

    Consumption is the one point every registration path passes with the created doc id.
    Linking is evidence bookkeeping and never fails the registration it follows.
    """
    if not doc_id or token_rec.get("action_scope") != "new":
        return
    try:
        from flowgate.delivery.report.self_check import service as tr_self_check_service  # lazy -- import cycle

        tr_self_check_service.link_draft_runs(token_rec, doc_id)
    except Exception:
        _log.warning("self-check draft link failed for token %s -> %s",
                     token_rec.get("token_id"), doc_id, exc_info=True)
    # The draft's pre-change anchor joins the TR at the same point.
    try:
        from flowgate.delivery.report.self_check import anchor as tr_self_check_anchor  # lazy -- import cycle

        tr_self_check_anchor.link_registration(token_rec, doc_id)
    except Exception:
        _log.warning("self-check anchor link failed for token %s -> %s",
                     token_rec.get("token_id"), doc_id, exc_info=True)


def increment_dry_run(token_id: str) -> None:
    """Bump the per-token dry-run attempt counter (dry-run).

    Thin wrapper that preserves inbox_routes' dependency boundary: the endpoint goes
    through token_service (like verify/consume) and never imports db.tokens directly
. The actual UPDATE lives in db_tokens.increment_dry_run.
    """
    db_tokens.increment_dry_run(token_id)


def revoke(token_id: str, reason: str = "user_cancel") -> None:
    """revoked_at = now() + workflow_events.token_revoked.

    Idempotent and race-safe across process boundaries (the earlier implementation
    review rev1): revoking a token that is already revoked is a successful
    no-op -- it does not raise and does not write a second token_revoked event,
    even when the caller racing to revoke it runs in a different OS process
    (e.g. the startup orphan sweep and a concurrent human cancel, or two
    sibling workers both reclaiming the same dead lease).

    An in-process threading.Lock alone cannot make that guarantee: two
    processes that both read this token_id as not-yet-revoked before either
    writes would both proceed to call db_tokens.revoke() and both append a
    token_revoked event. The winner is instead decided inside
    db_tokens.revoke()'s own guarded UPDATE, which stamps a fresh per-call
    claim marker into ``revoke_claim`` atomically alongside ``revoked_at`` in
    the same statement -- a single UPDATE is atomic against every other writer
    regardless of process boundary -- so at most one caller's claim can ever
    land. Only the caller whose claim actually landed writes the event; a
    caller that raced and lost (whether against a concurrent call or a token
    that was already revoked beforehand) sees its own claim absent from the
    re-read row and returns silently. A missing token_id still raises 404,
    inside or outside a race.

    review: the same race can land between this function's own
    query (the ``db_tokens.get_by_id`` read above) and the guarded UPDATE if a
    concurrent caller *consumes* the token in that window instead of revoking
    it. The query alone cannot see that consume -- only the UPDATE's own WHERE
    clause runs at the instant of the write, so db_tokens.revoke() guards on
    ``consumed_at IS NULL`` too. A token consumed in that window loses the
    race the same way an already-revoked token does: the claim doesn't land,
    this function returns silently, and no token_revoked event is written for
    what is actually a consumed token.

    once this call's claim actually wins the revoke CAS, an
    edit_once rollback is attempted for ``token_id`` regardless of the
    ``token_revoked`` event's own outcome (``try`` the event, ``finally``
    attempt the rollback) -- and regardless of token kind: for a non-chat
    token the rollback CAS's ``WHERE`` simply matches 0 rows. A
    caller that raced and lost this revoke never reaches the rollback attempt.
    """
    token_rec = db_tokens.get_by_id(token_id)
    if token_rec is None:
        raise HTTPException(status_code=404, detail=f"Token not found: {token_id}")

    claim = secrets.token_hex(16)
    updated = db_tokens.revoke(token_id, claim)
    if updated is None or updated.get("revoke_claim") != claim:
        return

    try:
        db_events.create({
            "event_type": "token_revoked",
            "project_id": token_rec["project"],
            "group_id": token_rec.get("group_id"),
            "document_id": None,
            "actor_user_id": token_rec["issued_to"],
            "from_state": None,
            "to_state": None,
            "metadata": f'{{"token_id":"{token_id}","reason":"{reason}"}}',
        })
    finally:
        try:
            from flowgate.interaction.chat.repository import user_chat_source_access as db_source_access
            if not db_source_access.rollback(token_id, now_iso()):
                _tell_call_over(token_rec)
        except Exception:
            # a rollback failure must not mask the token_revoked outcome
            # above (which has already happened, or whose own exception is already
            # propagating past this finally block) -- log and move on.
            _log.warning(
                "edit_once rollback failed after revoke for token %s", token_id, exc_info=True
            )
