"""Document numbers in text an AI writes for the user: found by the server, answered with the card to name.

A report or a review comment is read by the user, who knows cards (``F12-3(Task B)``), not document numbers
(``0004-T``, a TR prefix followed by four digits, or ``qa.0012.0004-T``). The prompt asks the AI to name a document by its card
(``display_names.DOCUMENT_RULE``); a sentence in a prompt is not always followed, so the submission paths call
``find`` on the submitted text and reject it with ``message`` -- which names the card to write instead.

* Only a number that is a document a numbered card holds is reported: the Flow's own documents in any of their
  three spellings (the full doc_id, its ``0004-T`` tail, or the type-prefix header form) and a full doc_id of another
  Flow. A number no card answers for (a conversation, a v0.1 document, an unrelated ``P0007``) is left alone, so
  nothing is rejected that the server cannot also correct.
* Text that is not said to the user is not read: the YAML header, fenced and inline code, URLs and API paths,
  Markdown link targets, and a number inside a longer path or file name.
* ``find`` never raises: a failed card lookup reports nothing (the submission is then judged as before).

``prose``, ``aliases``, ``scan``, ``document_phrase`` and ``message`` are pure; only ``find`` reads the database.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from flowgate.flow.card.documents import slots as card_slots

ERROR_REASON = "document_number_in_text"
MAX_REPORTED = 8
_MAX_OTHER_FLOWS = 5

_FRONT = re.compile(r"\A﻿?---[ \t]*\n.*?\n---[ \t]*(?:\n|\Z)", re.S)
_FENCE = re.compile(r"(?ms)^[ \t]*(```|~~~).*?(?:^[ \t]*\1[ \t]*$|\Z)")
_INLINE = re.compile(r"`[^`\n]*`")
_LINK_TARGET = re.compile(r"\]\([^)\n]*\)")
_URL = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]*://|/(?:flowgate/)?api/v\d)[^\s)>\]]*")
_TAIL = re.compile(r"^(\d+)-([A-Z][A-Z0-9]*)$")
# A full document id of any Flow: <project>.<module>.<group number>.<number>-<TYPE>.
_FULL_ID = re.compile(r"(?<![0-9A-Za-z_./-])([0-9A-Za-z_]+(?:\.[0-9A-Za-z_]+)+\.\d+-[A-Z][A-Z0-9]*)"
                      r"(?![0-9A-Za-z_-])(?!\.[0-9A-Za-z])")
_BEFORE = r"(?<![0-9A-Za-z_./-])"
_AFTER = r"(?![0-9A-Za-z_-])(?!\.[0-9A-Za-z])"

_PHRASE = {"ko": "{card}의 {line}", "ja": "{card}の{line}", "en": "{card}'s {line}"}
_COPY = {
    "ko": ("{field}에 문서 번호가 그대로 적혀 있습니다. 사용자는 문서 번호를 모르므로 카드 번호와 이름으로 "
           "고쳐서 다시 제출하십시오: {pairs}. 코드(백틱)나 API 주소 안의 문서 id는 그대로 두어도 됩니다."),
    "ja": ("{field}に文書番号がそのまま書かれています。ユーザーは文書番号を知らないので、カード番号と名前に"
           "直して再提出してください: {pairs}。コード(バッククォート)や API アドレス内の文書 id はそのままで"
           "構いません。"),
    "en": ("{field} names documents by their document numbers. The user does not know document numbers: rewrite "
           "them with the card number and name, then submit again: {pairs}. A document id inside code "
           "(backticks) or an API address may stay."),
}
_FIELDS = {
    "ko": {"body": "본문", "comment": "검수 의견", "finding": "검수 지적 사항"},
    "ja": {"body": "本文", "comment": "レビューコメント", "finding": "レビュー指摘"},
    "en": {"body": "The body", "comment": "The review comment", "finding": "A review finding"},
}


def _locale(locale: Optional[str]) -> str:
    return locale if locale in _COPY else card_slots.DEFAULT_LOCALE


def _blank(match: "re.Match") -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def prose(text: Optional[str]) -> str:
    """``text`` with everything that is not said to the user blanked out (same length, same lines)."""
    out = str(text or "")
    for pattern in (_FRONT, _FENCE, _INLINE, _LINK_TARGET, _URL):
        out = pattern.sub(_blank, out)
    return out


def aliases(doc_id: str) -> list[str]:
    """The spellings of one document: the full id, its numeric type-suffix tail, and its type-prefix header."""
    out = [doc_id]
    tail = doc_id.rsplit(".", 1)[-1]
    found = _TAIL.match(tail)
    if found:
        if tail != doc_id:
            out.append(tail)
        out.append(found.group(2) + found.group(1))
    return out


def document_phrase(card: Optional[dict], doc_id: str, locale: Optional[str]) -> Optional[str]:
    """``F12-3(Task B)'s instruction`` (in ``locale``): how to name a card's document to the user; None without a numbered card."""
    name = (card or {}).get("card_name")
    if not name:
        return None
    language = _locale(locale)
    try:
        line = card_slots.slot_title(card.get("slot"), language, doc_id.rsplit("-", 1)[-1])
    except (KeyError, TypeError):
        return name
    return _PHRASE[language].format(card=name, line=line.lower() if language == "en" else line)


def scan(text: Optional[str], cards: dict, locale: Optional[str] = None) -> list[dict]:
    """``[{"written", "doc_id", "use"}]``: each document number ``text`` says to the user, in order of first
    appearance, with the wording to use instead. ``cards`` is ``doc_id -> card block`` (``document_cards``)."""
    spoken = prose(text)
    if not spoken.strip():
        return []
    table: dict[str, tuple] = {}
    for doc_id, card in (cards or {}).items():
        use = document_phrase(card, doc_id, locale)
        if use:
            for alias in aliases(doc_id):
                table.setdefault(alias, (doc_id, use))
    if not table:
        return []
    # Longest first, so a full id is one finding and never also its own tail.
    pattern = re.compile(_BEFORE + "(" + "|".join(
        re.escape(alias) for alias in sorted(table, key=len, reverse=True)) + ")" + _AFTER)
    found, seen = [], set()
    for match in pattern.finditer(spoken):
        written = match.group(1)
        if written not in seen:
            seen.add(written)
            doc_id, use = table[written]
            found.append({"written": written, "doc_id": doc_id, "use": use})
    return found


def other_flow_ids(text: Optional[str], flow_id: Optional[str]) -> dict[str, list[str]]:
    """``group_id -> [doc_id]`` of the full document ids of other Flows ``text`` says to the user."""
    out: dict[str, list[str]] = {}
    for match in _FULL_ID.finditer(prose(text)):
        doc_id = match.group(1)
        group_id = doc_id.rsplit(".", 1)[0]
        if group_id != flow_id and doc_id not in out.setdefault(group_id, []):
            out[group_id].append(doc_id)
    return out


def find(flow_id: Optional[str], texts: Iterable[Optional[str]], locale: Optional[str] = None, *,
         report_doc_id: Optional[str] = None) -> list[dict]:
    """The document numbers ``texts`` (one submission) say to the user; empty when there are none, when the Flow
    has no cards, or when the card lookup fails. With ``report_doc_id`` (the document being written) the texts
    are read only when that document is the report line of a card."""
    texts = [t for t in texts if isinstance(t, str) and t.strip()]
    if not flow_id or not texts:
        return []
    try:
        from flowgate.flow.card.identity import document_cards
        cards = dict(document_cards.group_document_cards(flow_id))
        if report_doc_id is not None and (cards.get(report_doc_id) or {}).get("slot") != card_slots.REPORT:
            return []
        others: dict[str, list[str]] = {}
        for text in texts:
            for group_id, doc_ids in other_flow_ids(text, flow_id).items():
                others.setdefault(group_id, []).extend(doc_ids)
        for group_id in sorted(others)[:_MAX_OTHER_FLOWS]:
            cards.update(document_cards.group_document_cards(group_id, others[group_id]))
        found, seen = [], set()
        for text in texts:
            for item in scan(text, cards, locale):
                if item["written"] not in seen:
                    seen.add(item["written"])
                    found.append(item)
        return found
    except Exception:
        import logging
        logging.getLogger(__name__).warning("document number check unavailable", exc_info=True)
        return []


def message(found: list[dict], locale: Optional[str] = None, field: str = "body") -> str:
    """The rejection the AI reads: what it wrote and what to write instead."""
    language = _locale(locale)
    pairs = "; ".join(f"{item['written']} → {item['use']}" for item in found[:MAX_REPORTED])
    if len(found) > MAX_REPORTED:
        pairs += f"; … (+{len(found) - MAX_REPORTED})"
    return _COPY[language].format(field=_FIELDS[language].get(field, _FIELDS[language]["body"]), pairs=pairs)


def details(found: list[dict]) -> dict:
    """The machine-readable part of the rejection."""
    return {"reason": ERROR_REASON,
            "documents": [{"written": i["written"], "doc_id": i["doc_id"], "use": i["use"]} for i in found]}
