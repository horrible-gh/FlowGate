"""Reference documents of a card mention carry the card holding them (F95-6 / 0012-T).

``_card_reference_lines`` names each reference ``F112-26(title) 레포트 · doc_id`` in the template locale; a
document no numbered card holds keeps its bare doc_id. The card lookup itself is stubbed here.
"""
from flowgate.ai.prompt.mention import service
from flowgate.flow.card.identity import document_cards

FLOW = "flowgate.v02test.0112"
REPORT = "flowgate.v02test.0112.0057-TR"
ROOT = "flowgate.v02test.0112.0001-R"
LOOSE = "flowgate.v02test.0112.0060-CH"
OTHER = "flowgate.v02test.0200.0003-T"


def _cards(calls):
    table = {
        FLOW: {
            REPORT: {"card_ref": {"short": "F112-26"}, "card_name": "F112-26(제목)", "slot": "report", "node_key": "n26"},
            ROOT: {"card_ref": {"short": "F112-1"}, "card_name": "F112-1(요구)", "slot": "requirement", "node_key": "n1"},
        },
        "flowgate.v02test.0200": {
            OTHER: {"card_ref": None, "card_name": None, "slot": "instruction", "node_key": "n3"},
        },
    }

    def lookup(flow_id, doc_ids=None):
        calls.append((flow_id, list(doc_ids)))
        return {d: table.get(flow_id, {})[d] for d in doc_ids if d in table.get(flow_id, {})}
    return lookup


def test_card_name_and_slot_per_locale_keep_doc_id(monkeypatch):
    calls = []
    monkeypatch.setattr(document_cards, "group_document_cards", _cards(calls))
    out = service._card_reference_lines(FLOW, [REPORT, ROOT, LOOSE, OTHER], ("ko", "en", "ja"))
    assert out["ko"] == (f"F112-26(제목) 레포트 · {REPORT}, F112-1(요구) 요구사항 · {ROOT}, {LOOSE}, {OTHER}")
    assert out["en"].startswith(f"F112-26(제목) Report · {REPORT}, F112-1(요구) Requirement · {ROOT}")
    assert out["ja"].startswith(f"F112-26(제목) レポート · {REPORT}, F112-1(요구) 要件 · {ROOT}")
    # The bound Flow is asked once for all references; only the other group's document is asked again.
    assert calls == [(FLOW, [REPORT, ROOT, LOOSE, OTHER]), ("flowgate.v02test.0200", [OTHER])]


def test_no_card_or_failed_lookup_keeps_bare_ids(monkeypatch):
    monkeypatch.setattr(document_cards, "group_document_cards", lambda *a, **k: {})
    assert service._card_reference_lines(FLOW, [REPORT, LOOSE], ("ko",)) == {"ko": f"{REPORT}, {LOOSE}"}

    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(document_cards, "group_document_cards", boom)
    assert service._card_reference_lines(FLOW, [REPORT], ("ko", "en")) == {"ko": REPORT, "en": REPORT}
    assert service._card_reference_lines(FLOW, [], ("ko",)) == {"ko": ""}


# ── Legacy worker prompt (card runs while the card.read/card.edit templates are off) ──

BASE = "http://testserver/flowgate/api/v1"
_TOKEN_REC = {"project": "flowgate", "group_id": FLOW, "scratch_dir": "/tmp/scratch"}


def _no_ch(monkeypatch):
    monkeypatch.setattr(service.document_service, "get_document", lambda doc_id: None)


def test_reference_doc_line_puts_card_before_doc_id(monkeypatch):
    _no_ch(monkeypatch)
    url = f"{BASE}/document/{REPORT}"
    assert service._reference_doc_lines(REPORT, BASE, "ko", "F112-26(제목) 레포트") == [
        f"F112-26(제목) 레포트 · {REPORT}: GET {url}"]
    assert service._reference_doc_lines(REPORT, BASE, "ko") == [f"{REPORT}: GET {url}"]


def test_legacy_card_labels_follow_locale_and_never_raise(monkeypatch):
    calls = []
    monkeypatch.setattr(document_cards, "group_document_cards", _cards(calls))
    assert service._legacy_card_labels(FLOW, [REPORT, LOOSE, ""], "en") == {REPORT: "F112-26(제목) Report"}

    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(document_cards, "group_document_cards", boom)
    assert service._legacy_card_labels(FLOW, [REPORT], "ko") == {}


def test_review_mention_names_cards_in_document_information_and_references(monkeypatch):
    _no_ch(monkeypatch)
    monkeypatch.setattr(document_cards, "group_document_cards", _cards([]))
    text = service.build_review_mention(
        token_rec=_TOKEN_REC, api_base_url=BASE, raw_token="RAW", ref_doc_ids=[ROOT, LOOSE],
        target_doc={"doc_id": REPORT, "type_code": "TR", "seq": 57, "title": "레포트", "module": "v02test"},
    )
    assert "doc_number: TR0057\ncard: F112-26(제목) 레포트\ntitle: 레포트" in text
    assert f"F112-26(제목) 레포트 · {REPORT}: GET {BASE}/document/{REPORT}" in text
    assert f"F112-1(요구) 요구사항 · {ROOT}: GET {BASE}/document/{ROOT}" in text
    assert f"\n{LOOSE}: GET {BASE}/document/{LOOSE}" in text


def test_review_mention_without_cards_is_unchanged(monkeypatch):
    _no_ch(monkeypatch)
    monkeypatch.setattr(document_cards, "group_document_cards", lambda *a, **k: {})
    text = service.build_review_mention(
        token_rec=_TOKEN_REC, api_base_url=BASE, raw_token="RAW", ref_doc_ids=None,
        target_doc={"doc_id": REPORT, "type_code": "TR", "seq": 57, "title": "레포트", "module": "v02test"},
    )
    assert "doc_number: TR0057\ntitle: 레포트" in text
    assert "card:" not in text
    assert f"\n{REPORT}: GET {BASE}/document/{REPORT}" in text


def test_card_prompt_help_block_carries_the_instruction_report_rule():
    from flowgate.ai.prompt.blocks.blocks import cards

    text = service._help_index_section(BASE, "RAW", "ko")
    assert cards.DISPLAY_IDS in text
    from flowgate.ai.prompt import display_names
    # The one rule sentence (also in the chat guidance): reports and review comments, an example per language.
    assert display_names.DOCUMENT_RULE in cards.DISPLAY_IDS
    assert "0061-TR" in cards.DISPLAY_IDS and "review comments" in cards.DISPLAY_IDS
    assert "F12-3(작업 B)의 지시서" in cards.DISPLAY_IDS and "F12-3(Task B)'s report" in cards.DISPLAY_IDS
