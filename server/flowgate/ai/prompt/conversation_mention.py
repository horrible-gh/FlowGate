"""The chat (conversation) mention: ``build_conversation_mention`` and the sections it assembles.

``invoke_mention`` re-exports every name defined here.
"""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt

import json
from typing import Optional

from flowgate.workspace.conversation.repository import conversation_turns
from flowgate.interaction.chat.runtime import doc_settings as chat_doc_settings_service
from flowgate.interaction.chat.runtime import settings as chat_settings_service
from flowgate.ai.prompt import display_names
from flowgate.shared import ai_run_ports, commit_style


def _locale(locale: Optional[str]) -> str:
    return locale if locale in ("ko", "en", "ja") else "ko"


def _chat_lookup_sections(
    *, base: str, raw_token: str, project: str, group_name: str,
    source_access: Optional[str] = None,
) -> list[str]:
    """Legacy source and document lookup, gated by the token capability."""
    # Lazy: mention_service pulls in the full mention stack, and this module is
    # imported by the invoke path at request time.
    from flowgate.ai.prompt.mention import service as mention_service

    sections: list[str] = []
    source_included = mention_service._include_remote_source_crud(project)
    if source_included:
        # Preserve the legacy locale and use the issued token capability.
        section = mention_service._remote_source_crud_section(
            base, raw_token, "CH", "en", action_scope="chat",
            kind=source_access if source_access in ("read", "read_write") else None,
        )
        if section:
            sections.append(section)

    search_lines = [
        f"List flows with names: GET {base}/list/projects/{project}/groups (flow_label F77, flow_name F77(name))",
        f"Read flow basic information: GET {base}/list/groups/<group_id> (also takes F77 / F77-12; answers flow_ref, flow_name)",
        "Flow/document lookup is allowed in projects the requesting user can read; other flow canvases remain restricted.",
        f"Search documents by title/doc id: GET {base}/search/documents?q=<keyword>&project={project}",
        f"List documents in this group: GET {base}/list/groups/{group_name}/documents?limit=5",
        "",
        *mention_service._document_lookup_lines(
            base, raw_token, project=project
        ),
    ]
    if source_included:
        search_lines += [
            "",
            "Source paths are relative to the project source root, which the server resolves",
            "on its own (this group's worktree, otherwise the project branch checkout). Do not",
            "guess local absolute paths or search your own filesystem — use the APIs above.",
        ]
    search_lines += [
        "",
        "Submitting your turn consumes this token, so finish all reading and searching first.",
    ]
    sections.append("## Document search and lookup rules\n---\n" + "\n".join(search_lines))
    return sections


def _command_section(*, base: str, raw_token: str) -> str:
    """how a CLI chat worker runs tests/builds/git through FlowGate.

    Only an in-app AI invocation has a live run for a command to belong to, so the
    copy-mention path (no run) never shows this. API providers get the same contract
    as the in-process ``run_command`` tool.
    """
    lines = [
        "## Command execution",
        "---",
        "Run tests, builds, linters and git commands for this conversation through FlowGate so",
        "they execute in this group's worktree under the user's command policy (run at once,",
        "wait for the user's approval, or refuse). API tool-calling runs use the `run_command`",
        "tool instead of this endpoint.",
        "",
        f"POST {base}/chat-commands",
        f"Authorization: Bearer {raw_token}",
        "",
        '{"program": "pytest", "args": ["-q", "server/tests/test_x.py"], "cwd": ".",',
        ' "timeout_seconds": 300, "wait_seconds": 60}',
        "",
        "program is the executable name only and args are separate strings: no shell, no",
        "pipes/redirection/&&, no inline `python -c` / `node -e`. cwd is relative to the worktree.",
        "When the response has terminal=false (waiting for approval, or still running), keep",
        f"calling GET {base}/chat-commands/<request_id>?wait=60 with the same Authorization until",
        "terminal=true. result carries status, exit_code, stdout, stderr, timed_out, rejected and",
        "rejected_by. A rejected command was not run: do not resend it unchanged; continue with",
        "what you have and say so in your reply. Running commands does not consume this token,",
        "so finish the commands you need before you submit your turn.",
    ]
    return "\n".join(lines)


def _conversation_reread_lines(locale: Optional[str]) -> list[str]:
    if _locale(locale) == "ko":
        return [
            "제출 직전에 같은 대화 읽기 주소를 마지막으로 읽은 seq 이후(after_seq)로 다시 조회하되, 최초 범위의 through_seq·limit은 빼고 next_after_seq가 null일 때까지 읽으십시오. 새 사용자 메시지를 답에 반영하고 그때 받은 head_seq를 based_on_seq로 보내십시오.",
            "작업이 길면 큰 단계를 마칠 때마다 같은 방법으로 새 메시지를 확인하고, 방향이 바뀌면 이후 작업에 반영하십시오.",
        ]
    return [
        "Immediately before submitting, reread the same conversation endpoint after your last read seq (after_seq), without the initial through_seq or limit, following next_after_seq until null. Incorporate new user messages and send the head_seq from that read as based_on_seq.",
        "For long tasks, check for new messages the same way after each major stage; if they change direction, follow that direction in subsequent work.",
    ]


def _image_only_line(locale: Optional[str]) -> str:
    """A message that arrives while the AI answers has no delivered image files; its page entry is all the AI sees."""
    return {
        "ko": "`body`가 비고 `images`가 있으면 이미지만 보낸 메시지입니다. 이미지를 열어 보고 답하십시오. 파일 경로 안내가 없으면 `images`의 `url`을 같은 Authorization으로 내려받아 여십시오.",
        "en": "An empty `body` with `images` is a message sent as images only. Open the images before answering; without a file path for them, download each `url` in `images` with the same Authorization.",
        "ja": "`body` が空で `images` があれば、画像だけのメッセージです。画像を開いて確認してから答えてください。ファイルパスの案内がなければ、`images` の `url` を同じ Authorization でダウンロードして開きます。",
    }[_locale(locale)]


def _text_files_line(locale: Optional[str], api_base: str, doc_id: str) -> str:
    """A long pasted text is delivered as its name, size and head; this says how to search and read the rest."""
    base = f"{api_base}/conversation/{doc_id}/texts/<text_id>"
    search, read = f"GET {base}/search?q=<text>", f"GET {base}/content?start_line=1&end_line=200"
    return {
        "ko": f"메시지의 `texts`는 사용자가 붙여넣은 긴 글을 담은 파일이며, 메시지에는 첫머리(`head`)만 보입니다. 필요한 곳을 찾아 읽고 답하십시오. 같은 Authorization으로 검색은 `{search}`, 읽기는 `{read}`(글자 위치로 읽으려면 `?offset=0`)입니다. 검색의 `next_cursor`는 `cursor`로, 읽기의 `next_offset`은 `offset`으로 넘겨 null이 될 때까지 이어 부르면 전부 볼 수 있습니다.",
        "en": f"`texts` of a message are files holding long texts the user pasted; the message shows only their `head`. Find and read what you need before answering. With the same Authorization, search with `{search}` and read with `{read}` (or `?offset=0` to read by character position). Pass a search's `next_cursor` as `cursor`, and a read's `next_offset` as `offset`, until it is null to see everything.",
        "ja": f"メッセージの `texts` は、ユーザーが貼り付けた長い文章を収めたファイルで、メッセージには冒頭(`head`)だけが出ます。必要な箇所を探して読んでから答えてください。同じ Authorization で、検索は `{search}`、読み取りは `{read}`(文字位置で読むなら `?offset=0`)です。検索の `next_cursor` は `cursor`、読み取りの `next_offset` は `offset` に渡し、null になるまで続けるとすべて読めます。",
    }[_locale(locale)]


def _start_paragraph(folded: int) -> list[str]:
    """Explain the invocation-local meaning of ``after_seq``."""
    del folded
    return [
        "after_seq starts this invocation's window, not persisted model memory; overlap is intentional.",
        "Read messages in `turns` (head is metadata). Follow next_after_seq until null; reads do not consume the token.",
    ]



def _fold_notice(
    *, api_base: str, doc_id: str, raw_token: str, after_seq: int, through_seq: Optional[int]
) -> list[str]:
    """Say which turns this invocation received and how to read the earlier ones.

    only the range actually delivered is stated. Whatever decided it
    (the latest-N limit or the user's checkpoint) is a user-side way of keeping the context
    small and is not the AI's business; naming it made the notice carry two different
    starting points whenever the limit was narrower than the checkpoint.

    The backward link uses ``before_seq = after_seq + 1`` because the backward page is
    ``seq < before_seq`` (conversation_turns.fetch_turns_before). Passing ``after_seq``
    itself would drop the turn sitting on the boundary without a word about it.

    The line breaks are fixed exactly as written so a check can compare this text as a
    plain string.
    """
    first = after_seq + 1
    if through_seq is not None and through_seq >= first:
        count = through_seq - first + 1
        if count == 1:
            head = f"This invocation's context is the latest turn (seq {first})."
        else:
            head = f"This invocation's context is the latest {count} turns (seq {first} to {through_seq})."
    else:
        head = f"This invocation's context starts at seq {first}."
    return [
        head,
        f"Turns before seq {first} are not included. Read them only when the request depends on them:",
        f"GET {api_base}/conversation/{doc_id}/turns?before_seq={first}",
        f"Authorization: Bearer {raw_token}",
        "If `prev_before_seq` is not null, call again with that value to keep going further back.",
        "Paging back does not consume this token either.",
    ]


def _compact_chat_mention(
    *, doc_id, group_id, token_id, raw_token, api_base, locale, source_access,
    command_access, one_shot_claimed, provider, in_app, window, cards=True,
):
    from flowgate.interaction.help import loader

    can_write = source_access == "read_write"
    if can_write:
        mode = "chat.edit_once" if one_shot_claimed else "chat.edit"
    elif source_access == "read" and command_access == "execute":
        mode = "chat.execute"
    else:
        mode = "chat.read"
    try:
        rollout = loader.read_json("mention_rollout")
    except loader.HelpContentError:
        return None
    if not rollout.get(mode, {}).get("enabled"):
        return None

    from fastapi import HTTPException
    from flowgate.flow.graph.ports import first_names_hooks
    from flowgate.ai.source import encoding_probe
    from flowgate.workspace.conversation.media import image_delivery as message_image_delivery
    from flowgate.workspace.question import policy as question_policy
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.interaction.help.visibility import decide_visibility, resolve_context
    from flowgate.ai.prompt.blocks.compose import compose
    from flowgate.ai.prompt.blocks.matrix import MentionFacts
    from flowgate.ai.prompt.prompt_selection import chat_situation

    try:
        token = token_service.verify(raw_token)
    except HTTPException:
        return None
    loc = _locale(locale)
    help_context = resolve_context(token, loc, api_base)
    through_seq = window.get("through_seq")
    image_context = dict(conversation_id=doc_id, after_seq=window["after_seq"],
                         through_seq=through_seq, waiting_from=window.get("waiting_from"), locale=loc)
    image_count = message_image_delivery.image_count(doc_id, window["after_seq"], through_seq)
    if in_app and image_count:
        # The legacy provider hook delivers actual image inputs for each provider attempt.
        return None

    situation = chat_situation(group_id, can_write=can_write)
    facts = MentionFacts(
        mode=mode, attachment_request=decide_visibility("attachments/upload_request", help_context).visible,
        unanswered=situation.unanswered, current_run=situation.current_run,
        question_policy=bool(question_policy.text(token.get("issued_to"), group_id)),
        live_commands=in_app, cards=cards,
    )
    values = dict(
        token=raw_token, base_url=api_base, flow_id=group_id,
        flow_name=display_names.flow_name(group_id, _group_title(group_id)) or group_id,
        doc_id=doc_id, after_seq=window["after_seq"], through_seq=through_seq,
        idempotency_key=token_id, display_name=provider, probe=encoding_probe.probe_for(token_id),
    )
    material_labels = {
        "ko": ("작업 이름 요청", "이미지 전달 안내", f"이미지 {image_count}장은 복사 경로로 전달되지 않습니다."),
        "en": ("Task name request", "Image delivery", f"The copy path does not deliver {image_count} image(s)."),
        "ja": ("作業名の依頼", "画像の受け渡し", f"コピー経由では画像{image_count}枚は送られません。"),
    }
    from flowgate.ai.prompt.blocks.registry import brief
    # The template carries no chat tool section; the evidence delete request rides here (every mode).
    evidence = brief("cards.evidence_delete_request", api_base, raw_token) if in_app and cards else ""
    # Asked for by a live chat run that may write; reading mode is refused.
    self_check = brief("cards.case_self_check", api_base, raw_token) \
        if in_app and cards and mode != "chat.read" else ""
    # The template names no commit message format of its own.
    style = ai_run_ports.project_commit_style(token.get("project")) if can_write else ""
    localized = {}
    for lang, (title, image_title, image_note) in material_labels.items():
        request = first_names_hooks.title_request(group_id, lang, "chat", doc_id)
        materials = [_image_only_line(lang), _text_files_line(lang, api_base, doc_id)]
        if request:
            materials.append(f"## {title}\n{request}")
        if image_count:
            materials.append(f"## {image_title}\n{image_note}")
        # The chat user's section policies (qa, report, test) in their own words.
        policy_block = question_policy.prompt_block(token.get("issued_to"), group_id, locale=lang)
        if policy_block:
            materials.append(f"## {question_policy.heading(lang)}\n{policy_block}")
        if evidence:
            materials.append(evidence)
        if self_check:
            materials.append(self_check)
        if style:
            materials.append(commit_style.section(style, lang))
        localized[lang] = {"materials": "\n\n".join(materials)}
    text = compose([], kind="chat", locale=loc, unanswered=situation.unanswered,
                   can_write=can_write, mention=dict(facts=facts, values=values,
                                                      context=help_context, localized_values=localized))
    _, spec = terminal_prompt.split(text)
    if not spec or "mention" not in spec:
        return None
    if in_app:
        image_context["locale"] = spec["locale"]
        return message_image_delivery.ConversationMention(text, image_context)
    return terminal_prompt.finalize(text)


def build_conversation_mention(
    *,
    doc_id: str,
    project: str,
    module: Optional[str],
    group_name: str,
    raw_token: str,
    token_id: str,
    api_base_url: str,
    provider: Optional[str] = None,
    provider_id: Optional[str] = None,
    user_id: Optional[str] = None,
    # the just-minted token's own `source_access` ("read"/"read_write"/
    # None) -- both call sites (token_routes, ai_invoke_routes) already hold it on the
    # token they just issued/inspected. Threaded to _chat_lookup_sections so the CRUD
    # section this mention advertises matches the real grant, not a generic chat guess.
    source_access: Optional[str] = None,
    # True only from the in-app AI invoke
    # path, whose token is bound to a live run that a command request can belong to. The
    # sections come from the chat run hook port (or, with none registered, the in-module
    # command section); the copy path (no run) never shows them, and neither does a token
    # whose token carries no command access (reading mode).
    command_execution: bool = False,
    # the token's own `command_access` ("execute" for an execute-mode
    # chat: commands allowed while source_access stays "read"; None otherwise).
    command_access: Optional[str] = None,
    one_shot_claimed: Optional[bool] = None,
    locale: Optional[str] = None,
    # the screen the call was made from, as fixed on the token (``tokens.client_device``). "mobile": the chat
    # works in the chat alone, so nothing here names the card surface (account.identity.tokens.client_device).
    client_device: Optional[str] = None,
    # The mode the screen showed on this call; a call shown as read is not a card read.
    client_source_access_mode: Optional[str] = None,
    # The messages the screen says wait for this answer; the window reaches back to the oldest one still unread.
    pending_message_seqs: Optional[list[int]] = None,
) -> str:
    """Build the single-turn chat mention used by copy and in-app invoke paths.

    Each invocation derives its context window from the saved mode/count and current
    conversation head. A persisted provider participant cursor is delivery history, not
    model memory, and does not choose that window. ``provider`` is display text only;
    identity remains token-bound.

    ``user_id`` selects the saved chat settings. Left None, defaults are used.
    """
    del module, provider_id  # Public signature is retained; neither chooses the window.
    from flowgate.account.identity.tokens import client_device as chat_client_device
    cards = client_device != chat_client_device.MOBILE
    settings = chat_settings_service.resolve_chat_settings_safe(user_id)
    # [all] (and a set checkpoint) adds no head query. With a fixed start the head cannot change
    # the answer, and costing exactly what it cost before is what keeps "put it back on
    # [all] and compare" usable as a way to diagnose anything.
    # the same window helper as the API worker, so [checkpoint] (from / after the
    # chat's checkpoint, or the last 5 turns without one) is sent identically on both paths.
    window = chat_doc_settings_service.context_window(
        user_id, doc_id, settings, head_seq_of=conversation_turns.current_head_seq,
        waiting_from=conversation_turns.oldest_unread_user_seq(doc_id, pending_message_seqs or []),
    )
    api_base = api_base_url.rstrip("/")
    # an edit-mode chat names its commit; FlowGate commits at the run end.
    can_write = source_access == "read_write"
    if one_shot_claimed is None:
        # In-app mentions are built before admission commits/clears the claim. A caller whose token goes on with an
        # edit-once claimed before says so itself.
        # Compare token identity, never the saved mode (already reset to read_only).
        one_shot_claimed = False
        if can_write and user_id:
            from flowgate.interaction.chat.repository import user_chat_source_access
            claim = user_chat_source_access.get(user_id, project, group_name) or {}
            one_shot_claimed = claim.get("one_shot_token_id") == token_id
    # A call taken as a read call because a card holds the Flow gets the full text: its mode block says why it
    # reads only (the compact read template would have the AI name the mode it needs instead).
    from flowgate.account.identity.tokens import service as token_service
    card_read = token_service.chat_card_read(user_id, project, group_name, source_access, command_access,
                                             client_mode=client_source_access_mode, chat_doc_id=doc_id)
    compact = None if card_read else _compact_chat_mention(
        doc_id=doc_id, group_id=group_name, token_id=token_id, raw_token=raw_token,
        api_base=api_base, locale=locale, source_access=source_access, command_access=command_access,
        one_shot_claimed=one_shot_claimed, provider=provider, in_app=command_execution, window=window,
        cards=cards,
    )
    if compact is not None:
        return compact

    after_seq, folded = window["after_seq"], window["folded"]
    window_query = ""
    if window.get("through_seq") is not None:
        window_query += f"&through_seq={window['through_seq']}"
    if window.get("limit") is not None:
        window_query += f"&limit={window['limit']}"
    display_name = provider or "<your model name>"
    payload_lines = [
        "{",
        '  "body": "<your reply>",',
        f'  "idempotency_key": {json.dumps(token_id, ensure_ascii=False)},',
        '  "based_on_seq": <the head_seq you got from your last read>,',
        f'  "display_name": {json.dumps(display_name, ensure_ascii=False)}',
        "}",
    ]
    if can_write:
        payload_lines[-2] += ","
        payload_lines.insert(-1, '  "commit_message": "<required when the flow worktree has uncommitted changes: see below>"')
    lines = [
        "## Conversation",
        "---",
        f"Conversation document: {doc_id}",
        "",
        "Read the conversation context selected for this invocation:",
        f"GET {api_base}/conversation/{doc_id}/turns?after_seq={after_seq}&include_head=1{window_query}",
        f"Search within this conversation: GET {api_base}/search/documents/content?q=<keyword>&doc_id={doc_id}&sort=desc (asc for oldest first; continue with cursor=<next_cursor> using the same query until next_cursor is null).",
        "Search results carry only seq, speaker, display_name, created_at and a short snippet; read the turns you need by seq (turns?after_seq=<seq-1>&through_seq=<seq>&limit=1).",
        f"Authorization: Bearer {raw_token}",
        "",
        *_start_paragraph(folded),
        *_conversation_reread_lines(locale),
        _image_only_line(locale),
        _text_files_line(locale, api_base, doc_id),
        "When paging this selected context, keep through_seq and limit from the initial URL unchanged.",
    ]
    from flowgate.ai.prompt.blocks.registry import brief
    lines += ["", brief("chat.current_mode", source_access=source_access,
                        command_access=command_access, one_shot_claimed=one_shot_claimed,
                        locale=_locale(locale), cards=cards, card_read=card_read)]
    # Keep the selected range and earlier-page access together.
    if folded > 0:
        lines += [""] + _fold_notice(
            api_base=api_base,
            doc_id=doc_id,
            raw_token=raw_token,
            after_seq=after_seq,
            through_seq=window.get("through_seq"),
        )
    from flowgate.ai.prompt.blocks.blocks.conversation import conversation_turn_brief
    lines += conversation_turn_brief(
        api_base=api_base, doc_id=doc_id, raw_token=raw_token, token_id=token_id,
        payload_lines=payload_lines, can_write=can_write, provider=provider,
        commit_style=ai_run_ports.project_commit_style(project), locale=_locale(locale),
    )
    for section in _chat_lookup_sections(
        base=api_base, raw_token=raw_token, project=project, group_name=group_name,
        source_access=source_access,
    ):
        lines += ["", section]
    # A reading-mode chat token can never run a command (commands._authorize_run refuses it),
    # so its mention does not offer the endpoint either: only a token with command access --
    # read_write (edit / edit_once) or execute. The other chat tool
    # sections (graph read, attachment request, card document) stay in reading mode too.
    may_run = can_write or (source_access == "read" and command_access == "execute")
    from flowgate.ai.prompt.prompt_selection import chat_situation
    situation = chat_situation(group_name, can_write=can_write)
    if command_execution:
        from flowgate.ai.invoke import chat_run_hooks

        # Card discard is refused in reading mode too (403 chat_read_mode_forbidden); so is the
        # start card kind conversion.
        omit = () if may_run else ("run_command", "discard_flow_card", "convert_flow_root_kind")
        sections = chat_run_hooks.chat_mention_sections(
            api_base, raw_token, omit=omit,
            situation=situation,
            keep=None if cards else chat_client_device.CARDLESS_TOOLS,
        )
        if not chat_run_hooks.registered(chat_run_hooks.PROVIDE_CHAT_TOOLS):
            sections = [_command_section(base=api_base, raw_token=raw_token)] if may_run else []
        for section in sections:
            lines += ["", section]
        if may_run and cards:
            lines += ["", brief("cards.case_self_check", api_base, raw_token)]
    from flowgate.workspace.question import policy as question_policy
    # The policies themselves, not a help link to them (qa, report and test sections).
    policy = question_policy.prompt_block(user_id, locale=_locale(locale))
    if policy:
        lines += ["", f"## {question_policy.heading(_locale(locale))}", "---", policy]
    from flowgate.workspace.conversation.media import image_delivery as message_image_delivery
    context = {"conversation_id": doc_id, "after_seq": after_seq, "through_seq": window.get("through_seq"),
               "waiting_from": window.get("waiting_from"), "locale": _locale(locale)}
    from flowgate.ai.prompt.blocks.compose import compose
    # Deduplicate only generated credential lines; never rewrite policy or conversation data.
    auth = f"Authorization: Bearer {raw_token}"
    body = "\n".join(lines)
    body = "\n".join(line for line in body.splitlines() if line != auth)
    body = (auth + "\nUse this Authorization for all API calls below; never log the Bearer.\n"
            + display_names.bound_flow_line(group_name, _group_title(group_name))
            + (" Read cards/state help to discover node keys when needed.\n" if cards else "\n")
            + (display_names.NAMING_RULE if cards else display_names.NAMING_RULE_FLOW) + "\n\n"
            + body)
    from flowgate.flow.graph.ports import first_names_hooks
    title_request = first_names_hooks.title_request(group_name, _locale(locale), "chat", doc_id)
    if title_request:
        body += "\n\n## " + {"ko": "작업 이름", "ja": "作業名", "en": "Task names"}[_locale(locale)] + "\n---\n" + title_request
    text = compose([body], kind="chat", locale=_locale(locale),
                                   unanswered=situation.unanswered, can_write=can_write)
    if command_execution:
        return message_image_delivery.ConversationMention(text, context)
    notice = message_image_delivery.copy_notice(context)
    return terminal_prompt.finalize(text + ("\n\n" + notice if notice else ""))

def _group_title(group_id: str) -> Optional[str]:
    """The bound Flow's name for the naming line; None when it cannot be read (the line still names F<n>)."""
    try:
        from flowgate.workspace.project.repository import groups as db_groups
        return (db_groups.get_by_id(group_id) or {}).get("title")
    except Exception:  # a missing table / store must never break the chat mention
        return None
