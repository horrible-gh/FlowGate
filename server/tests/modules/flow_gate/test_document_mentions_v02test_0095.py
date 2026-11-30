"""A report or review that names a document by its number is found, and answered with the card to name
(F95: ``flowgate.flow.card.identity.document_mentions``).

Pure cases plus ``find`` with the card lookup stubbed. No pytest fixture is used, so the file also runs as a
plain script (``python tests/modules/flow_gate/test_document_mentions_v02test_0095.py``) where pytest is absent.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from flowgate.flow.card.identity import document_mentions as dm  # noqa: E402

FLOW = "qa0102omit.qa.0012"
ROOT, TASK, REPORT = f"{FLOW}.0001-R", f"{FLOW}.0004-T", f"{FLOW}.0005-TR"
OTHER_FLOW = "qa0102omit.qa.0011"
OTHER = f"{OTHER_FLOW}.0003-TR"
CARDS = {
    ROOT: {"card_name": "F12-1(요구사항)", "slot": "requirement", "node_key": "n1"},
    TASK: {"card_name": "F12-3(작업 B)", "slot": "instruction", "node_key": "n3"},
    REPORT: {"card_name": "F12-3(작업 B)", "slot": "report", "node_key": "n3"},
    f"{FLOW}.0009-T": {"card_name": None, "slot": "instruction", "node_key": "n9"},     # card not numbered yet
}


def _written(text, locale="ko"):
    return [(i["written"], i["use"]) for i in dm.scan(text, CARDS, locale)]


def test_each_spelling_of_a_card_document_is_found_with_the_card_to_name():
    text = "지시서(0004-T)와 요구사항(0001-R)을 읽었고 TR0005에 적었습니다. " + TASK + "도 같은 문서입니다."
    assert _written(text) == [
        ("0004-T", "F12-3(작업 B)의 지시서"), ("0001-R", "F12-1(요구사항)의 요구사항"),
        ("TR0005", "F12-3(작업 B)의 레포트"), (TASK, "F12-3(작업 B)의 지시서")]
    # A full id is one finding, never also its own tail; a repeated number is reported once.
    assert _written(f"{REPORT} 그리고 {REPORT}") == [(REPORT, "F12-3(작업 B)의 레포트")]
    assert _written("0005-TR의 결과, 0005-TR.") == [("0005-TR", "F12-3(작업 B)의 레포트")]


def test_the_wording_follows_the_locale():
    assert _written("see 0004-T", "en") == [("0004-T", "F12-3(작업 B)'s instruction")]
    assert _written("0004-T を参照", "ja") == [("0004-T", "F12-3(작업 B)の指示書")]
    assert _written("0004-T", "fr") == [("0004-T", "F12-3(작업 B)의 지시서")]          # unknown locale: ko


def test_text_not_said_to_the_user_is_not_read():
    body = "\n".join([
        "---", "doc_number: TR0005", f"doc_id: {REPORT}", f"target_id: {TASK}", "---",
        "# 레포트", "",
        f"GET https://flowgate.stg/flowgate/api/v1/document/{TASK}/meta 로 읽었습니다.",
        f"[지시서](https://x.test/document/{TASK}) 와 [요구](/flowgate/api/v1/document/{ROOT}) 참고.",
        "문서 id는 `" + TASK + "` 이고 머리말은 `doc_number: TR0005` 입니다.",
        f"파일 docs/{TASK}.md 와 revisions/{REPORT}.r1.md 를 고쳤습니다.",
        "```", f"curl .../document/{TASK}", "0004-T TR0005", "```",
        "~~~text", "0001-R", "~~~",
    ])
    assert dm.scan(body, CARDS, "ko") == []
    # The same numbers outside those places are still found.
    assert [w for w, _ in _written(body + "\n요약: 0004-T 대로 했습니다.")] == ["0004-T"]
    # An unclosed fence hides the rest of the body, like a renderer does.
    assert dm.scan("```\n0004-T", CARDS, "ko") == []


def test_a_number_no_numbered_card_answers_for_is_left_alone():
    for text in ("제안 P0007, 설계 D0020, 0061-T, 0004-TS, X0004-T, T00045, 0004-T2, v0.0004-T, 10004-T",
                 "0009-T 는 아직 번호 없는 카드의 문서입니다.", "", None, "   "):
        assert dm.scan(text, CARDS, "ko") == [], text
    assert dm.scan("0004-T", {}, "ko") == [] and dm.scan("0004-T", None, "ko") == []


def test_aliases_and_other_flow_ids():
    assert dm.aliases(TASK) == [TASK, "0004-T", "T0004"]
    assert dm.aliases("odd") == ["odd"]
    text = f"앞 플로우의 {OTHER} 와 {TASK}, 주소 https://x/{OTHER_FLOW}.0008-T, `{OTHER_FLOW}.0009-T`"
    assert dm.other_flow_ids(text, FLOW) == {OTHER_FLOW: [OTHER]}


def test_message_names_the_card_in_each_locale():
    found = dm.scan("0004-T, TR0005", CARDS, "ko")
    ko = dm.message(found, "ko")
    assert ko.startswith("본문에 문서 번호가 그대로 적혀 있습니다.")
    assert "0004-T → F12-3(작업 B)의 지시서; TR0005 → F12-3(작업 B)의 레포트" in ko
    assert dm.message(found, "ko", field="comment").startswith("검수 의견에 ")
    assert dm.message(dm.scan("0004-T", CARDS, "en"), "en", field="comment").startswith(
        "The review comment names documents by their document numbers.")
    assert "0004-T → F12-3(작업 B)の指示書" in dm.message(dm.scan("0004-T", CARDS, "ja"), "ja")
    many = [{"written": f"000{i}-T", "doc_id": f"x.000{i}-T", "use": f"F1-{i}"} for i in range(dm.MAX_REPORTED + 2)]
    assert dm.message(many, "en").count("→") == dm.MAX_REPORTED and "(+2)" in dm.message(many, "en")
    assert dm.details(found) == {"reason": "document_number_in_text", "documents": [
        {"written": "0004-T", "doc_id": TASK, "use": "F12-3(작업 B)의 지시서"},
        {"written": "TR0005", "doc_id": REPORT, "use": "F12-3(작업 B)의 레포트"}]}


class _Lookup:
    """Stands in for ``document_cards.group_document_cards`` and records how it was asked."""

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __call__(self, flow_id, doc_ids=None):
        self.calls.append((flow_id, None if doc_ids is None else list(doc_ids)))
        if self.fail:
            raise RuntimeError("db down")
        if flow_id == FLOW:
            return dict(CARDS)
        if flow_id == OTHER_FLOW:
            return {OTHER: {"card_name": "F11-2(작업 A)", "slot": "report", "node_key": "n2"}}
        return {}


def _with_lookup(lookup, run):
    from flowgate.flow.card.identity import document_cards
    real = document_cards.group_document_cards
    document_cards.group_document_cards = lookup
    try:
        return run()
    finally:
        document_cards.group_document_cards = real


def test_find_reads_one_submission_against_the_flows_cards():
    lookup = _Lookup()
    found = _with_lookup(lookup, lambda: dm.find(
        FLOW, ["지시서(0004-T) 확인", None, "", f"{OTHER} 참고, 0004-T 재확인"], "ko"))
    assert [(i["written"], i["use"]) for i in found] == [
        ("0004-T", "F12-3(작업 B)의 지시서"), (OTHER, "F11-2(작업 A)의 레포트")]
    # One lookup for the Flow, one for the other Flow named by a full id: never one per document.
    assert lookup.calls == [(FLOW, None), (OTHER_FLOW, [OTHER])]


def test_find_reads_a_document_only_when_it_is_a_report_line():
    text = ["0001-R 을 읽었습니다."]
    assert _with_lookup(_Lookup(), lambda: dm.find(FLOW, text, "ko", report_doc_id=REPORT)) != []
    assert _with_lookup(_Lookup(), lambda: dm.find(FLOW, text, "ko", report_doc_id=TASK)) == []
    assert _with_lookup(_Lookup(), lambda: dm.find(FLOW, text, "ko", report_doc_id="x.y.0001.0002-CH")) == []


def test_find_never_raises_and_asks_nothing_without_text_or_flow():
    failing = _Lookup(fail=True)
    assert _with_lookup(failing, lambda: dm.find(FLOW, ["0004-T"], "ko")) == []
    idle = _Lookup()
    assert _with_lookup(idle, lambda: dm.find(None, ["0004-T"], "ko")) == []
    assert _with_lookup(idle, lambda: dm.find(FLOW, [None, " "], "ko")) == []
    assert idle.calls == []


def test_rule_sentence_is_one_and_shared():
    from flowgate.ai.prompt import display_names
    from flowgate.ai.prompt.blocks.blocks import cards
    rule = display_names.DOCUMENT_RULE
    assert rule in display_names.NAMING_RULE and rule in cards.DISPLAY_IDS
    for part in ("replies", "reports", "review comments", "F12-3(작업 B)의 지시서", "F12-3(Task B)'s report",
                 "0061-T", "T0061", "the server rejects"):
        assert part in rule, part


if __name__ == "__main__":
    try:
        from flowgate.flow.card.identity import document_cards as _document_cards  # noqa: F401
    except ImportError:
        # No server dependencies here (the card lookup needs the database layer): stand the module in. Every
        # case above replaces its one function anyway.
        import types
        _stub = types.ModuleType("flowgate.flow.card.identity.document_cards")
        _stub.group_document_cards = lambda flow_id, doc_ids=None: {}
        sys.modules[_stub.__name__] = _stub
        import flowgate.flow.card.identity as _identity
        _identity.document_cards = _stub
    failed = 0
    for name, case in sorted(globals().items()):
        if name.startswith("test_") and callable(case):
            try:
                case()
                print("PASS", name)
            except Exception as exc:                                    # noqa: BLE001 -- script mode reports all
                failed += 1
                print("FAIL", name, type(exc).__name__, exc)
    print("failed:", failed)
    sys.exit(1 if failed else 0)
