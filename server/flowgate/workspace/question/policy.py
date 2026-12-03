"""Resolve the policy owner without substituting a card assignee or AI provider.

flowgate.v02test.0057 F57-4: the user's policies are kept per section (``user_policy_sections``: qa, report, test).
``text`` stays the question (qa) policy; ``section_text`` reads any section and ``prompt_block`` renders the
sections a work AI receives verbatim in its instruction (card work AI and chat AI), instead of a help link.
"""
from flowgate.workspace.question.repository import user_question_policies as repo
from flowgate.workspace.question.repository import user_policy_sections as sections_repo
from flowgate.infra.db.connection import get_store

SECTIONS = sections_repo.SECTIONS
# Document types a card work AI writes for which the section applies (None = every card). A report section is for
# result reports (graph_model.REPORT_DOC_TYPES); the test section for the report that runs self-checks and the test
# cards. Chat AIs receive every section (R 3.3: the chat AI also gets the report policy).
CARD_DOC_TYPES = {
    "qa": None,
    "report": frozenset({"NR", "TR", "TR2", "TSR"}),
    "test": frozenset({"TR", "TS", "TSR"}),
}


def owner(issued_to=None, group_id=None, *, card=False):
    if card and group_id and get_store().table_exists("graph_runs"):
        from flowgate.flow.graph.store import run_store
        run = run_store.active_run(group_id)
        if run:
            return run.get("started_by")
    return issued_to


def text(issued_to=None, group_id=None, *, card=False):
    return repo.get(owner(issued_to, group_id, card=card))["body"]


def section_text(section, issued_to=None, group_id=None, *, card=False):
    """The saved text of one section for the same owner as ``text``; the qa section is ``text`` itself."""
    if section == "qa":
        return text(issued_to, group_id, card=card)
    return sections_repo.get(owner(issued_to, group_id, card=card), section)["body"]


def section_settings(section, issued_to=None, group_id=None, *, card=False):
    """``{enabled, provider_id}`` of one section's policy-AI check for the same owner as ``text``.

    ``enabled`` is the section's on/off (its default when never saved); ``provider_id`` None means the check runs on
    the AI the review setting picks, as the question responder does. A lookup failure reads as the defaults.
    """
    try:
        row = sections_repo.get(owner(issued_to, group_id, card=card), section)
    except Exception:  # noqa: BLE001 -- settings are optional; the defaults keep today's behaviour
        row = {"enabled": sections_repo.DEFAULTS.get(section, False), "provider_id": None}
    return {"enabled": bool(row["enabled"]), "provider_id": row.get("provider_id") or None}


def block(body):
    if not body or not body.strip():
        return ""
    return ("[사용자 질의 방침]\n" + body + "\n[사용자 질의 방침 끝]\n"
            "질의 여부는 위 방침을 우선 적용하십시오. 방침상 AI가 정할 일이면 Q를 남기지 말고 정해서 진행하십시오. "
            "현재 사용자의 명시적 지시와 접근 권한은 그대로 지키십시오.")


_LABELS = {
    "ko": {"qa": "사용자 질의 방침", "report": "사용자 레포트 방침", "test": "사용자 테스트 방침"},
    "ja": {"qa": "ユーザー質問方針", "report": "ユーザーレポート方針", "test": "ユーザーテスト方針"},
    "en": {"qa": "User question policy", "report": "User report policy", "test": "User test policy"},
}
_END = {"ko": " 끝", "ja": " 終わり", "en": " end"}
_HEADING = {"ko": "사용자 방침", "ja": "ユーザー方針", "en": "User policy"}
_USE = {
    "ko": {
        "qa": "질의 여부는 이 방침을 먼저 적용하십시오. 방침상 AI가 정할 일이면 Q를 남기지 말고 정해서 진행하십시오.",
        "report": "레포트를 쓸 때 이 방침을 따르십시오.",
        "test": "테스트를 작성·실행할 때 이 방침을 따르십시오.",
    },
    "ja": {
        "qa": "質問するかどうかはこの方針を先に適用してください。方針上AIが決めることなら、Qを残さず決めて進めてください。",
        "report": "レポートを書くときはこの方針に従ってください。",
        "test": "テストを作成・実行するときはこの方針に従ってください。",
    },
    "en": {
        "qa": "Apply this policy first to decide whether to ask. If it says the AI decides, do not leave a Q: decide and go on.",
        "report": "Follow this policy when you write a report.",
        "test": "Follow this policy when you write or run tests.",
    },
}
_LEAD = {
    "ko": "작업을 지시한 사용자가 적은 방침 원문입니다.",
    "ja": "作業を指示したユーザーが書いた方針の原文です。",
    "en": "The policies below are the user's own words.",
}
_PRIORITY = {
    "card": {
        "ko": "카드의 명시적 지시(지시서·요구사항)가 이 방침과 부딪히면 지시를 따르십시오. 접근 권한은 그대로 지키십시오.",
        "ja": "カードの明示的な指示(指示書・要件)がこの方針と食い違う場合は指示に従ってください。アクセス権限はそのまま守ってください。",
        "en": "When the card's explicit instruction (instruction or requirement document) conflicts with these policies, "
              "follow the instruction. Keep your access permissions as they are.",
    },
    "chat": {
        "ko": "사용자가 이 대화에서 명시적으로 지시한 것이 이 방침과 부딪히면 지시를 따르십시오. 접근 권한은 그대로 지키십시오.",
        "ja": "ユーザーがこの会話で明示的に指示したことがこの方針と食い違う場合は指示に従ってください。アクセス権限はそのまま守ってください。",
        "en": "When what the user explicitly asks in this conversation conflicts with these policies, follow the request. "
              "Keep your access permissions as they are.",
    },
}


def _locale(locale):
    return locale if locale in _LABELS else "ko"


def card_sections(doc_type):
    """Sections a card work AI writing ``doc_type`` receives, in display order."""
    kind = str(doc_type or "").upper()
    return tuple(s for s in SECTIONS if CARD_DOC_TYPES[s] is None or kind in CARD_DOC_TYPES[s])


def heading(locale="ko"):
    return _HEADING[_locale(locale)]


def prompt_parts(issued_to=None, group_id=None, *, card=False, doc_type=None, locale="ko"):
    """``(block, sections)``: the block ``prompt_block`` returns and the sections that are actually in it.

    A section is in the block only when its saved text has something besides whitespace; that test is all the
    whitespace is used for. The text itself goes in exactly as saved (leading indentation, blank lines and the
    trailing newline included), because the work AI is to read the user's own words.
    """
    loc = _locale(locale)
    wanted = card_sections(doc_type) if card else SECTIONS
    parts, included = [], []
    for section in wanted:
        try:
            body = section_text(section, issued_to, group_id, card=card)
        except Exception:  # noqa: BLE001 -- the policy is guidance; never abort the prompt it rides in
            body = ""
        if not isinstance(body, str) or not body.strip():
            continue
        label = _LABELS[loc][section]
        parts.append(f"[{label}]\n{body}\n[{label}{_END[loc]}]\n{_USE[loc][section]}")
        included.append(section)
    if not parts:
        return "", ()
    return "\n\n".join([_LEAD[loc], *parts, _PRIORITY["card" if card else "chat"][loc]]), tuple(included)


def prompt_block(issued_to=None, group_id=None, *, card=False, doc_type=None, locale="ko"):
    """The sections' original text for a work AI instruction, or "" when the owner wrote none of them.

    ``card=True`` is a card work AI (owner = the run starter; sections by ``card_sections(doc_type)``); otherwise a
    chat AI (owner = the chat user; every section). A lookup failure never breaks the instruction it rides in.
    """
    return prompt_parts(issued_to, group_id, card=card, doc_type=doc_type, locale=locale)[0]
