"""flowgate.v02test.0057 F57-4 (policy layer ①, R 3.2-3.4 and 4.2 item 1; done criteria 1-4).

* the question policy is kept per section now (qa, report, test) and migration 220 moves the saved question policy
  into the qa section unchanged; the question policy API and repository keep working on top of it;
* the section API saves text, on/off and the checking AI per section;
* the card work AI and the chat AI instructions carry the section policies verbatim (no help link), with the line that
  an explicit instruction wins over the policy;
* the QA policy check before registration honours the qa section's on/off and checking AI.

Real SQLite (every migration) through the shared ``store`` fixture; AI calls are stand-ins.
"""
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from flowgate.workspace.question import policy as question_policy
from flowgate.workspace.question import policy_precheck as pp
from flowgate.workspace.question.repository import user_policy_sections as sections
from flowgate.workspace.question.repository import user_question_policies as policies
from tests.flowgate.test_question_policy_0021 import store  # noqa: F401
from tests.modules.flow_gate.services.test_prompt_selection_0049 import hooks, mention_context  # noqa: F401
from tests.modules.flow_gate.test_qa_container import DOC

MIGRATIONS = Path(__file__).resolve().parents[2] / "sql" / "migrations"
MIGRATION = "220_user_policy_sections.sql"
QA = "## AI가 스스로 결정하는 것\n- 구현 세부사항은 AI가 정한다 𠮷\n\n## AI가 사용자에게 묻는 것\n- 운영 데이터 삭제"
REPORT = "- 표 위주로 짧게\n- 코드는 넣지 않는다"
TEST = "- 바꾼 부분과 관련된 테스트를 직접 돌린다"


# ── storage and migration ─────────────────────────────────────────────────────

def test_migration_moves_the_question_policy_into_the_qa_section_unchanged():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    for path in sorted((MIGRATIONS / "sqlite").glob("*.sql")):
        if path.name == MIGRATION:
            conn.execute("PRAGMA foreign_keys = OFF")   # a bare legacy row; no users table rows here
            conn.execute("INSERT INTO user_question_policies (user_id, body, updated_at) VALUES (?, ?, ?)",
                         ["u1", QA, "2026-11-30T09:00:00+09:00"])
            conn.executescript(path.read_text(encoding="utf-8"))   # must apply cleanly
            continue
        try:  # the same tolerance as the shared store fixture for files that need a full server database
            conn.executescript(path.read_text(encoding="utf-8"))
        except sqlite3.Error:
            pass
    rows = [dict(r) for r in conn.execute("SELECT * FROM user_policy_sections")]
    assert rows == [{"user_id": "u1", "section": "qa", "body": QA, "enabled": None, "provider_id": None,
                     "updated_at": "2026-11-30T09:00:00+09:00"}]
    # the old table is left as it was
    assert conn.execute("SELECT body FROM user_question_policies WHERE user_id = 'u1'").fetchone()[0] == QA


def test_migration_exists_in_every_dialect_and_copies_into_qa():
    texts = {d: (MIGRATIONS / d / MIGRATION).read_text(encoding="utf-8") for d in ("sqlite", "postgres", "mysql")}
    for dialect, text in texts.items():
        assert "CREATE TABLE IF NOT EXISTS user_policy_sections" in text, dialect
        assert "PRIMARY KEY (user_id, section)" in text, dialect
        assert "SELECT q.user_id, 'qa', q.body, NULL, NULL, q.updated_at FROM user_question_policies q" in text, dialect


def test_sections_default_save_partially_and_keep_the_question_policy_api(store):
    assert [s["section"] for s in sections.get_all("u1")] == ["qa", "report", "test"]
    assert [(s["body"], s["enabled"], s["provider_id"]) for s in sections.get_all("u1")] == [
        ("", True, None), ("", True, None), ("", False, None)]
    # the question policy repository writes and reads the qa section
    assert policies.save("u1", QA)["body"] == QA
    assert sections.get("u1", "qa")["body"] == QA
    sections.save("u1", "report", body=REPORT)
    sections.save("u1", "report", enabled=False, provider_id="aip_light")
    row = sections.get("u1", "report")
    assert (row["body"], row["enabled"], row["provider_id"]) == (REPORT, False, "aip_light")
    sections.save("u1", "report", enabled=None, provider_id=None)          # back to the defaults
    row = sections.get("u1", "report")
    assert (row["body"], row["enabled"], row["provider_id"]) == (REPORT, True, None)
    sections.save("u1", "qa", enabled=False)
    assert policies.get("u1")["body"] == QA and sections.get("u1", "qa")["enabled"] is False
    assert policies.save("u1", "바뀐 방침")["body"] == "바뀐 방침"
    assert sections.get("u1", "qa")["enabled"] is False                    # a text save keeps the settings
    assert sections.get("someone_else", "report")["body"] == ""
    with pytest.raises(ValueError, match="policy_too_long"):
        sections.save("u1", "test", body="a" * 4001)
    with pytest.raises(ValueError, match="question_policy_too_long"):
        policies.save("u1", "a" * 4001)
    with pytest.raises(ValueError, match="policy_section_unknown"):
        sections.get("u1", "work")


def _race(monkeypatch, other):
    """The next section write runs ``other`` (a whole second save) after this save started and before it writes:
    the order two requests of the same user take when they arrive at the same time."""
    from flowgate.infra.db.connection import get_store
    db = get_store()
    write = db._execute
    fired = []

    def execute(sql, params=None):
        if not fired and "INSERT INTO user_policy_sections" in sql:
            fired.append(sql)
            other()
        return write(sql, params)

    monkeypatch.setattr(db, "_execute", execute)
    return fired


def test_a_text_save_and_a_settings_auto_save_at_the_same_time_keep_both(store, monkeypatch):
    policies.save("u1", QA)
    # the question policy API saves the text while the panel auto-saves the qa check settings
    fired = _race(monkeypatch, lambda: sections.save("u1", "qa", enabled=False, provider_id="aip_light"))
    policies.save("u1", "바뀐 방침")
    assert fired
    row = sections.get("u1", "qa")
    assert (row["body"], row["enabled"], row["provider_id"]) == ("바뀐 방침", False, "aip_light")
    # the other way round: a settings save while the text save lands
    fired = _race(monkeypatch, lambda: policies.save("u1", QA))
    sections.save("u1", "qa", enabled=True)
    assert fired
    row = sections.get("u1", "qa")
    assert (row["body"], row["enabled"], row["provider_id"]) == (QA, True, "aip_light")
    # a section saved for the first time by both at once
    fired = _race(monkeypatch, lambda: sections.save("u1", "report", body=REPORT))
    sections.save("u1", "report", provider_id="aip_ok")
    assert fired
    row = sections.get("u1", "report")
    assert (row["body"], row["enabled"], row["provider_id"]) == (REPORT, True, "aip_ok")


# ── API ───────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(store, monkeypatch):
    from flowgate.account.identity.auth.middleware import get_current_user
    from flowgate.account.settings.ai import routes
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "u1"}
    monkeypatch.setattr(routes._svc, "selectable_provider",
                        lambda project, provider_id, user: {"id": provider_id} if provider_id == "aip_ok" else None)
    return TestClient(app)


def test_section_api_saves_each_section_and_the_question_policy_route_still_works(client):
    assert client.put("/api/v1/me/question-policy", json={"body": QA}).json()["body"] == QA
    data = client.get("/api/v1/me/policy-sections").json()
    assert data["max_chars"] == 4000
    assert [(s["section"], s["body"]) for s in data["sections"]] == [("qa", QA), ("report", ""), ("test", "")]
    saved = client.put("/api/v1/me/policy-sections/report", json={"body": REPORT, "provider_id": "aip_ok"}).json()
    assert (saved["body"], saved["enabled"], saved["provider_id"]) == (REPORT, True, "aip_ok")
    # an omitted field keeps its value; null goes back to the default
    saved = client.put("/api/v1/me/policy-sections/report", json={"enabled": False}).json()
    assert (saved["body"], saved["enabled"], saved["provider_id"]) == (REPORT, False, "aip_ok")
    saved = client.put("/api/v1/me/policy-sections/report", json={"provider_id": None}).json()
    assert saved["provider_id"] is None and saved["body"] == REPORT
    assert client.put("/api/v1/me/policy-sections/test", json={"body": TEST}).json()["body"] == TEST
    assert client.get("/api/v1/me/question-policy").json()["body"] == QA
    refused = client.put("/api/v1/me/policy-sections/report", json={"provider_id": "aip_nope"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "provider_unavailable"
    assert client.put("/api/v1/me/policy-sections/work", json={"body": "x"}).status_code == 422
    assert client.put("/api/v1/me/policy-sections/qa", json={"body": "a" * 4001}).status_code == 422
    assert client.put("/api/v1/me/question-policy", json={"body": "a" * 4001}).json()["detail"]["code"] == \
        "question_policy_too_long"


def test_section_routes_are_classified_in_the_access_inventory():
    inventory = json.loads((Path(__file__).resolve().parents[2] / "flowgate" / "account" / "identity" / "auth"
                            / "access_inventory.json").read_text(encoding="utf-8"))
    assert inventory["GET /api/v1/me/policy-sections"] == "authenticated"
    assert inventory["PUT /api/v1/me/policy-sections/{section}"] == "authenticated"


# ── the instruction block ───────────────────────────────────────────────────

def _save_all():
    policies.save("u1", QA)
    sections.save("u1", "report", body=REPORT)
    sections.save("u1", "test", body=TEST)


def test_card_block_carries_the_sections_of_its_document_type_and_the_instruction_rule(store):
    _save_all()
    tr = question_policy.prompt_block("u1", "p.m.0001", card=True, doc_type="TR")
    for text in (QA, REPORT, TEST, "[사용자 질의 방침]", "[사용자 레포트 방침 끝]", "[사용자 테스트 방침]"):
        assert text in tr
    assert "카드의 명시적 지시(지시서·요구사항)가 이 방침과 부딪히면 지시를 따르십시오" in tr
    design = question_policy.prompt_block("u1", "p.m.0001", card=True, doc_type="D")
    assert QA in design and REPORT not in design and TEST not in design
    ts = question_policy.prompt_block("u1", "p.m.0001", card=True, doc_type="TS")
    assert QA in ts and TEST in ts and REPORT not in ts
    chat = question_policy.prompt_block("u1", locale="en")
    assert QA in chat and REPORT in chat and TEST in chat and "[User report policy]" in chat
    assert "explicitly asks in this conversation conflicts with these policies, follow the request" in chat
    assert question_policy.prompt_block("someone_else", card=True, doc_type="TR") == ""


def test_card_block_uses_the_run_starter_policy(store, monkeypatch):
    from flowgate.flow.graph.store import run_store
    _save_all()
    monkeypatch.setattr(run_store, "active_run", lambda group: {"started_by": "u1"})
    assert REPORT in question_policy.prompt_block("card-recipient", "p.m.0001", card=True, doc_type="TR")
    assert question_policy.prompt_block("card-recipient", "p.m.0001", doc_type="TR") == ""   # chat: the token's person


def test_test_section_text_reaches_the_work_ai_although_nothing_checks_it(store):
    sections.save("u1", "test", body=TEST)
    assert sections.get("u1", "test")["enabled"] is False
    block = question_policy.prompt_block("u1", "p.m.0001", card=True, doc_type="TR")
    assert TEST in block and "[사용자 질의 방침]" not in block


def test_card_work_instruction_has_the_policy_text_not_only_a_help_link(store, mention_context):
    from flowgate.ai.prompt.mention import service as mention_service
    params = dict(mention_context, parent_type="TR", group_id="p.m.0001")
    assert "## 사용자 방침" not in mention_service.build_mention(**params, card_token_rec={"issued_to": "u1"})
    _save_all()
    text = mention_service.build_mention(**params, card_token_rec={"issued_to": "u1"})
    section = text.split("## 사용자 방침")[1].split("## Help")[0]
    for expected in (QA, REPORT, TEST, "카드의 명시적 지시"):
        assert expected in section
    # it follows the clarification guide that tells the worker to apply it
    assert text.index("## Clarification guide") < text.index("## 사용자 방침") < text.index("## Help")
    assert "이 지시문 '사용자 방침' 절의 [사용자 질의 방침]" in text
    design = mention_service.build_mention(**dict(params, parent_type="D"), card_token_rec={"issued_to": "u1"})
    assert QA in design and REPORT not in design


def test_chat_instruction_has_the_chat_users_policy_text(store, hooks, monkeypatch):
    from flowgate.ai.prompt import invoke_mention as chat
    from flowgate.ai.prompt import prompt_selection as selection
    _save_all()
    monkeypatch.setattr(chat, "_compact_chat_mention", lambda **kw: None)
    monkeypatch.setattr(selection, "chat_situation", lambda *a, **kw: selection.ChatSituation(False, False, False))
    monkeypatch.setattr(chat.chat_settings_service, "resolve_chat_settings_safe", lambda user: {})
    monkeypatch.setattr(chat.chat_doc_settings_service, "context_window",
                        lambda *a, **kw: {"after_seq": 0, "folded": 0})
    text = chat.build_conversation_mention(
        doc_id="p.m.0001.0003-CH", project="p", module="m", group_name="p.m.0001", raw_token="test-token",
        token_id="test-id", api_base_url="http://h/flowgate/api/v1", user_id="u1", locale="ko",
        command_execution=True)
    section = text.split("## 사용자 방침")[1]
    for expected in (QA, REPORT, TEST, "[사용자 레포트 방침]", "명시적으로 지시한 것이 이 방침과 부딪히면"):
        assert expected in section
    assert "Before taking action or asking the user, read and follow their decision policy" not in text


def test_the_q_guide_points_at_the_inline_qa_policy_only_when_it_is_in_the_section(store, mention_context):
    from flowgate.ai.prompt.mention import service as mention_service
    params = dict(mention_context, parent_type="TR", group_id="p.m.0001")
    inline = "이 지시문 '사용자 방침' 절의 [사용자 질의 방침]"
    help_item = "도움말 notices 항목의 [사용자 질의 방침]"
    sections.save("u1", "report", body=REPORT)
    sections.save("u1", "test", body=TEST)
    for qa_text in ("", "  \n\t\n"):              # no QA policy, or whitespace only: no [사용자 질의 방침] block
        policies.save("u1", qa_text)
        assert question_policy.prompt_parts("u1", "p.m.0001", card=True, doc_type="TR")[1] == ("report", "test")
        text = mention_service.build_mention(**params, card_token_rec={"issued_to": "u1"})
        section = text.split("## 사용자 방침")[1].split("## Help")[0]
        assert REPORT in section and TEST in section and "[사용자 질의 방침]" not in section
        assert inline not in text and help_item in text
    sections.save("u1", "report", body="")
    policies.save("u1", "")
    text = mention_service.build_mention(**params, card_token_rec={"issued_to": "u1"})   # test policy only
    assert TEST in text and inline not in text and help_item in text
    policies.save("u1", QA)
    text = mention_service.build_mention(**params, card_token_rec={"issued_to": "u1"})
    assert question_policy.prompt_parts("u1", "p.m.0001", card=True, doc_type="TR")[1] == ("qa", "test")
    assert inline in text and help_item not in text


# Leading indentation (a Markdown code block), a leading blank line, inner blank lines and trailing newlines/tabs.
QA_RAW = "    들여쓴 첫 줄은 코드 블록\n- 항목\n\n- 빈 줄 뒤 항목\n\n"
REPORT_RAW = "\n  - 앞 빈 줄과 들여쓰기\t"


def _raw_block(label, body):
    return f"[{label}]\n{body}\n[{label} 끝]"


@pytest.fixture
def chat_template(hooks, monkeypatch):
    """The chat instruction through the template path (``_compact_chat_mention``) with the shipped
    ``mention_rollout`` (chat.* enabled and verified) and the real ko/en/ja templates. Only the token lookup and the
    surroundings a chat run reads from other services are stand-ins."""
    from types import SimpleNamespace
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.ai.prompt import invoke_mention as chat
    from flowgate.ai.prompt import prompt_selection as selection
    from flowgate.ai.prompt.blocks import mention
    from flowgate.ai.prompt.blocks.matrix import select_mention
    from flowgate.ai.source import encoding_probe
    from flowgate.flow.graph.ports import first_names_hooks
    from flowgate.interaction.help import loader, visibility
    from flowgate.workspace.conversation.media import image_delivery

    assert all(loader.read_json("mention_rollout")[m]["enabled"] for m in ("chat.read", "chat.execute"))
    monkeypatch.setattr(visibility, "resolve_context", lambda token, loc, base: {"group_id": "p.m.0001"})
    monkeypatch.setattr(visibility, "decide_visibility", lambda *a, **kw: SimpleNamespace(visible=False))
    monkeypatch.setattr(mention, "help_selection", lambda facts, context, locale: (*select_mention(facts), locale))
    monkeypatch.setattr(selection, "chat_situation", lambda *a, **kw: selection.ChatSituation(False, False, False))
    monkeypatch.setattr(first_names_hooks, "title_request", lambda *a, **kw: "")
    monkeypatch.setattr(image_delivery, "image_count", lambda *a, **kw: 0)
    monkeypatch.setattr(encoding_probe, "probe_for", lambda token_id: "probe")
    monkeypatch.setattr(chat, "_group_title", lambda group_id: "Flow")
    monkeypatch.setattr(chat.chat_settings_service, "resolve_chat_settings_safe", lambda user: {})
    monkeypatch.setattr(chat.chat_doc_settings_service, "context_window",
                        lambda *a, **kw: {"after_seq": 0, "folded": 0})

    def build(issued_to="u1", source_access="read", command_access=None, locale="ko"):
        monkeypatch.setattr(token_service, "verify", lambda raw: {
            "token_id": "test-id", "issued_to": issued_to, "group_id": "p.m.0001", "action_scope": "chat"})
        compact = chat._compact_chat_mention(
            doc_id="p.m.0001.0003-CH", group_id="p.m.0001", token_id="test-id", raw_token="test-token",
            api_base="http://h/flowgate/api/v1", locale=locale, source_access=source_access,
            command_access=command_access, one_shot_claimed=False, provider="Claude", in_app=False,
            window={"after_seq": 0, "through_seq": None})
        text = chat.build_conversation_mention(
            doc_id="p.m.0001.0003-CH", project="p", module="m", group_name="p.m.0001", raw_token="test-token",
            token_id="test-id", api_base_url="http://h/flowgate/api/v1", provider="Claude", user_id=issued_to,
            source_access=source_access, command_access=command_access, locale=locale)
        assert compact is not None, "the template path fell back to the legacy builder"
        assert text == compact            # what the chat AI receives is the template rendering
        return text

    return build


@pytest.mark.parametrize("source_access,command_access,mode_line", [
    ("read", None, "## 모드: 읽기"), ("read", "execute", "## 모드: 실행")])
def test_chat_template_path_carries_the_token_users_policy_text(store, chat_template, source_access, command_access,
                                                                  mode_line):
    from flowgate.account.identity.repository import users
    users.create({"user_id": "u2", "username": "u2", "email": "u2@e", "password": "x"})
    _save_all()
    policies.save("u2", "- 다른 사용자의 방침")
    text = chat_template("u1", source_access, command_access)
    assert mode_line in text and "Bound flow_id" not in text          # the template, not the legacy text
    section = text.split("## 사용자 방침")[1]
    for expected in (_raw_block("사용자 질의 방침", QA), _raw_block("사용자 레포트 방침", REPORT),
                     _raw_block("사용자 테스트 방침", TEST), "명시적으로 지시한 것이 이 방침과 부딪히면 지시를 따르십시오"):
        assert expected in section
    assert "다른 사용자의 방침" not in text
    assert "Before taking action or asking the user, read and follow their decision policy" not in text
    other = chat_template("u2", source_access, command_access)        # the token's own chat user decides
    assert "- 다른 사용자의 방침" in other and QA not in other and REPORT not in other
    english = chat_template("u1", source_access, command_access, locale="en")
    assert "## User policy" in english
    assert f"[User report policy]\n{REPORT}\n[User report policy end]" in english


def test_the_saved_text_reaches_the_card_and_the_chat_exactly_as_saved(store, mention_context, chat_template,
                                                                         monkeypatch):
    from flowgate.ai.prompt import invoke_mention as chat
    from flowgate.ai.prompt.mention import service as mention_service
    policies.save("u1", QA_RAW)
    sections.save("u1", "report", body=REPORT_RAW)
    assert policies.get("u1")["body"] == QA_RAW and sections.get("u1", "report")["body"] == REPORT_RAW
    expected = (_raw_block("사용자 질의 방침", QA_RAW), _raw_block("사용자 레포트 방침", REPORT_RAW))
    card = mention_service.build_mention(**dict(mention_context, parent_type="TR", group_id="p.m.0001"),
                                         card_token_rec={"issued_to": "u1"})
    template = chat_template("u1")
    monkeypatch.setattr(chat, "_compact_chat_mention", lambda **kw: None)
    legacy = chat.build_conversation_mention(
        doc_id="p.m.0001.0003-CH", project="p", module="m", group_name="p.m.0001", raw_token="test-token",
        token_id="test-id", api_base_url="http://h/flowgate/api/v1", user_id="u1", locale="ko",
        command_execution=True)
    for text in (card, template, legacy):
        for block in expected:
            assert block in text


# ── the qa section settings reach the QA policy check ──────────────────────────

@pytest.fixture
def judge(monkeypatch):
    calls = []

    def complete(project_id, provider_id, text, user_id, timeout):
        calls.append(provider_id)
        return json.dumps({"decision": "ai", "reason": "구현 세부사항", "answer": "lru_cache로 진행"}), None

    monkeypatch.setattr(pp, "complete", complete)
    monkeypatch.setattr(pp, "responder", lambda project, flow, run, asker: ("B", "card_review_ai"))
    return calls


def test_qa_section_switch_and_checking_ai_drive_the_precheck(store, judge):
    def decide(n):
        question = [{"body": f"검색 결과 캐시 {n}번을 dict로 둘지 lru_cache로 둘지 정해 주세요"}]
        return pp.decide(DOC, question, issued_to="u1", provenance={"actual_provider_id": "A"})
    policies.save("u1", QA)
    assert decide(1)[0]["provider_id"] == "B"
    sections.save("u1", "qa", provider_id="C")
    answer = decide(2)[0]
    assert (answer["provider_id"], answer["provider_source"]) == ("C", "qa_policy_setting")
    sections.save("u1", "qa", provider_id="A")    # never the asker's own provider: the responder pick instead
    assert decide(3)[0]["provider_id"] == "B"
    sections.save("u1", "qa", enabled=False)
    assert decide(4) == {}
    assert judge == ["B", "C", "B"]
