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
